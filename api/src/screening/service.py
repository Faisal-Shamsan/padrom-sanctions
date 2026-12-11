"""
Screening service: maintains the in-memory name index, runs the matcher, and
persists the screening with its hit evidence (ADR 0004, ADR 0006).
"""

import asyncio
import time
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.ingestion.models import ListSync, SanctionEntry
from src.review.models import HitDecision
from src.review.priors import (
    PriorKey,
    Subject,
    find_prior_decisions,
    prior_key,
    subject_for,
)
from src.review.service import decisions_by_id
from src.screening import matcher
from src.screening.evidence import evidence_for
from src.screening.matcher import Hit, IndexedEntry, MatchOutcome, NameIndex
from src.screening.models import MatchResult, ScreeningHit, ScreeningLog
from src.screening.schemas import (
    EvidenceResponse,
    HistoryItem,
    HistoryResponse,
    HistorySource,
    ListDetails,
    ListVersion,
    MatchedEntry,
    PriorDecision,
    ScreeningRequest,
    ScreeningResponse,
)

# ---------------------------------------------------------------------------
# Name index cache (process-local)
# ---------------------------------------------------------------------------

# (list-version key, index). Rebuilt whenever a sync writes new list_sync rows.
_index_cache: tuple[tuple[object, ...], NameIndex] | None = None


async def _list_versions(session: AsyncSession) -> tuple[int, dict[str, uuid.UUID]]:
    """Total list_sync rows, and the latest list_sync id per list."""
    total = (
        await session.execute(select(func.count()).select_from(ListSync))
    ).scalar_one()
    latest_rows = await session.execute(
        select(ListSync.source_list, ListSync.id)
        .distinct(ListSync.source_list)
        .order_by(ListSync.source_list, ListSync.synced_at.desc(), ListSync.id)
    )
    return total, {row.source_list: row.id for row in latest_rows}


async def current_list_sync_ids(session: AsyncSession) -> list[uuid.UUID]:
    """Latest list_sync id per list (the list versions screening would use now)."""
    _, latest = await _list_versions(session)
    return sorted(latest.values())


async def get_name_index(session: AsyncSession) -> NameIndex:
    """
    Return the name index for the current list versions, rebuilding if stale.

    The key includes the total list_sync count, so every sync changes it. With no
    list_sync rows at all (data loaded before ADR 0006), nothing identifies the
    data version, so the index is rebuilt on every call instead of cached.
    """
    global _index_cache
    total, latest = await _list_versions(session)
    key: tuple[object, ...] = (total, *sorted(latest.items()))
    if total and _index_cache is not None and _index_cache[0] == key:
        return _index_cache[1]

    rows = await session.execute(
        select(
            SanctionEntry.id,
            SanctionEntry.source_list,
            SanctionEntry.external_id,
            SanctionEntry.entity_type,
            SanctionEntry.primary_name,
            SanctionEntry.aliases,
            SanctionEntry.content_sha256,
            SanctionEntry.reference_number,
            SanctionEntry.details,
        )
    )
    triples = [
        (
            IndexedEntry(
                entry_id=r.id,
                source_list=r.source_list,
                external_id=r.external_id,
                entity_type=r.entity_type,
                primary_name=r.primary_name,
                content_sha256=r.content_sha256,
                reference_number=r.reference_number,
                details=r.details,
            ),
            r.primary_name,
            list(r.aliases),
        )
        for r in rows
    ]
    index = await asyncio.to_thread(NameIndex.from_rows, triples, latest)
    if total:
        _index_cache = (key, index)
    return index


# ---------------------------------------------------------------------------
# Persistence (shared by single and batch screening)
# ---------------------------------------------------------------------------


async def lock_live_entries(
    session: AsyncSession, entry_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """
    Return which entry ids still exist, holding FOR KEY SHARE on them.

    The index may be older than the table (a sync can commit after the index was
    built). Missing ids are stored as NULL; the lock makes a concurrent sync's
    DELETE wait for our commit, after which ON DELETE SET NULL applies. The hit
    snapshot columns keep the evidence either way.
    """
    ids = list(set(entry_ids))
    if not ids:
        return set()
    result = await session.execute(
        select(SanctionEntry.id)
        .where(SanctionEntry.id.in_(ids))
        .with_for_update(key_share=True)
    )
    return set(result.scalars().all())


def build_screening_log(
    *,
    external_id: str,
    queried_name: str,
    outcome: MatchOutcome,
    index: NameIndex,
    threshold: float,
    duration_ms: int,
    live_ids: set[uuid.UUID],
    subject: Subject,
    priors: Mapping[PriorKey, uuid.UUID],
) -> tuple[ScreeningLog, list[ScreeningHit]]:
    """Build (not add) the log and hit rows; ids are assigned client-side."""
    top = outcome.hits[0] if outcome.hits else None
    log = ScreeningLog(
        id=uuid.uuid4(),
        external_id=external_id,
        queried_name=queried_name,
        result=MatchResult.POTENTIAL_MATCH if top else MatchResult.NO_MATCH,
        score=top.score if top else 0.0,
        matched_entry_id=(
            top.entry.entry_id if top and top.entry.entry_id in live_ids else None
        ),
        duration_ms=duration_ms,
        best_score=outcome.best_score,
        engine_version=matcher.ENGINE_VERSION,
        threshold_used=threshold,
        list_sync_ids=sorted(index.list_sync_ids.values()) or None,
        subject_key=subject.key,
        subject_hash=subject.hash,
    )
    hits = []
    for rank, hit in enumerate(outcome.hits, start=1):
        key = prior_key(
            subject,
            hit.entry.source_list,
            hit.entry.external_id,
            hit.entry.content_sha256,
        )
        hits.append(
            ScreeningHit(
                id=uuid.uuid4(),
                screening_log_id=log.id,
                rank=rank,
                score=hit.score,
                matched_name=hit.matched_name,
                matched_name_kind=hit.matched_name_kind.value,
                source_list=hit.entry.source_list,
                list_external_id=hit.entry.external_id,
                entity_type=hit.entry.entity_type,
                primary_name=hit.entry.primary_name,
                list_sync_id=index.list_sync_ids.get(hit.entry.source_list),
                sanction_entry_id=(
                    hit.entry.entry_id if hit.entry.entry_id in live_ids else None
                ),
                entry_content_hash=hit.entry.content_sha256,
                list_reference_number=hit.entry.reference_number,
                list_details=dict(hit.entry.details) if hit.entry.details else None,
                prior_decision_id=priors.get(key) if key else None,
            )
        )
    return log, hits


async def record_screening(
    session: AsyncSession,
    *,
    external_id: str,
    queried_name: str,
    outcome: MatchOutcome,
    index: NameIndex,
    threshold: float,
    duration_ms: int,
    subject: Subject,
) -> tuple[ScreeningLog, list[ScreeningHit]]:
    """Add a screening_log row and its screening_hit rows. Does not commit."""
    live_ids = await lock_live_entries(
        session, (h.entry.entry_id for h in outcome.hits)
    )
    priors = await find_prior_decisions(session, [subject]) if outcome.hits else {}
    log, hits = build_screening_log(
        external_id=external_id,
        queried_name=queried_name,
        outcome=outcome,
        index=index,
        threshold=threshold,
        duration_ms=duration_ms,
        live_ids=live_ids,
        subject=subject,
        priors=priors,
    )
    session.add(log)
    await session.flush()  # log before the hits that reference it
    session.add_all(hits)
    return log, hits


# ---------------------------------------------------------------------------
# List versions and freshness (ADR 0006, F8)
# ---------------------------------------------------------------------------


async def list_versions(
    session: AsyncSession, ids: Iterable[uuid.UUID], *, reference: datetime
) -> list[ListVersion]:
    """The given list versions, flagged stale if older than LIST_MAX_AGE_DAYS."""
    wanted = list(ids)
    if not wanted:
        return []
    syncs = (
        await session.execute(
            select(ListSync)
            .where(ListSync.id.in_(wanted))
            .order_by(ListSync.source_list, ListSync.synced_at)
        )
    ).scalars()
    max_age = timedelta(days=settings.list_max_age_days)
    return [
        ListVersion(
            list_sync_id=s.id,
            source_list=s.source_list,
            synced_at=s.synced_at,
            entry_count=s.entry_count,
            stale=reference - s.synced_at > max_age,
        )
        for s in syncs
    ]


def stale_warning(versions: list[ListVersion]) -> str | None:
    if not versions:
        return (
            "No sanctions list version is recorded. Run a data sync so results "
            "state which lists they were screened against."
        )
    stale = sorted({v.source_list for v in versions if v.stale})
    if not stale:
        return None
    return (
        f"The {' and '.join(stale)} list{'s' if len(stale) > 1 else ''} had not been "
        f"synced for more than {settings.list_max_age_days} days. Re-sync and "
        "screen again before relying on these results."
    )


# ---------------------------------------------------------------------------
# Single-entity screening
# ---------------------------------------------------------------------------


def to_prior_decision(decision: HitDecision) -> PriorDecision:
    return PriorDecision(
        decision_id=decision.id,
        decision=decision.decision,
        reason_code=decision.reason_code,
        comment=decision.comment,
        decided_by=decision.decided_by,
        decided_at=decision.decided_at,
    )


def _to_matched_entry(
    hit: Hit,
    row: ScreeningHit,
    prior: HitDecision | None,
    inputs: Mapping[str, str],
) -> MatchedEntry:
    return MatchedEntry(
        hit_id=row.id,
        prior_decision=to_prior_decision(prior) if prior else None,
        entry_id=hit.entry.entry_id,
        primary_name=hit.entry.primary_name,
        source_list=hit.entry.source_list,
        score=hit.score,
        external_id=hit.entry.external_id,
        entity_type=hit.entry.entity_type,
        matched_name=hit.matched_name,
        matched_name_kind=hit.matched_name_kind.value,
        list_details=ListDetails.build(row.list_reference_number, row.list_details),
        evidence=EvidenceResponse.build(
            evidence_for(inputs, row.entity_type, row.list_details)
        ),
    )


async def screen(session: AsyncSession, body: ScreeningRequest) -> ScreeningResponse:
    t0 = time.monotonic()
    threshold = settings.screening_threshold

    index = await get_name_index(session)
    outcome = await asyncio.to_thread(
        index.match, matcher.normalise(body.name), threshold
    )
    duration_ms = int((time.monotonic() - t0) * 1000)

    log, hit_rows = await record_screening(
        session,
        external_id=body.external_id,
        queried_name=body.name,
        outcome=outcome,
        index=index,
        threshold=threshold,
        duration_ms=duration_ms,
        subject=subject_for(
            body.external_id, {"name": body.name, **body.evidence_inputs()}
        ),
    )
    await session.commit()

    priors = await decisions_by_id(
        session, (r.prior_decision_id for r in hit_rows if r.prior_decision_id)
    )
    hits = [
        _to_matched_entry(
            h,
            row,
            priors.get(row.prior_decision_id) if row.prior_decision_id else None,
            body.evidence_inputs(),
        )
        for h, row in zip(outcome.hits, hit_rows, strict=True)
    ]
    versions = await list_versions(
        session, index.list_sync_ids.values(), reference=log.screened_at
    )
    return ScreeningResponse(
        screening_id=log.id,
        external_id=body.external_id,
        result=log.result.value,
        score=log.score,
        best_score=outcome.best_score,
        matched_entry=hits[0] if hits else None,
        hits=hits,
        screened_at=log.screened_at,
        duration_ms=duration_ms,
        list_versions=versions,
        stale_list_warning=stale_warning(versions),
    )


async def get_history(
    session: AsyncSession,
    page: int,
    page_size: int,
    source: HistorySource = HistorySource.SINGLE,
) -> HistoryResponse:
    offset = (page - 1) * page_size
    stmt = select(ScreeningLog)
    if source == HistorySource.SINGLE:
        stmt = stmt.where(ScreeningLog.batch_id.is_(None))
    elif source == HistorySource.BATCH:
        stmt = stmt.where(ScreeningLog.batch_id.is_not(None))

    total = (
        await session.execute(select(func.count()).select_from(stmt.subquery()))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(ScreeningLog.screened_at.desc())
                .offset(offset)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )

    items = [
        HistoryItem(
            screening_id=row.id,
            external_id=row.external_id,
            queried_name=row.queried_name,
            result=row.result,
            score=row.score,
            screened_at=row.screened_at,
            duration_ms=row.duration_ms,
            batch_id=row.batch_id,
        )
        for row in rows
    ]

    return HistoryResponse(items=items, total=total, page=page, page_size=page_size)
