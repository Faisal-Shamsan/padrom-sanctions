"""
Background worker for batch screening (ADR 0005).

A Postgres-backed queue — no Redis/Celery (CLAUDE.md rule 5):
- a batch is claimed with UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED),
  so several API processes can run workers safely;
- rows are processed in chunks with a commit (and heartbeat) per chunk, so
  progress is visible and a restarted worker resumes where it stopped;
- a RUNNING batch whose heartbeat is older than BATCH_STALE_AFTER_S is
  considered abandoned and claimed again.

All DB access is async; only the CPU-bound scoring runs in a thread (rule 4).
"""

import asyncio
import contextlib
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.batch.mapping import SubjectDraft, extract_subjects, subject_key
from src.batch.models import (
    BatchRow,
    BatchStatus,
    BatchSubject,
    RowStatus,
    ScreeningBatch,
)
from src.batch.schemas import BatchMapping
from src.config import settings
from src.review.priors import Subject, canonical, find_prior_decisions, subject_for
from src.screening import matcher
from src.screening.matcher import NameIndex
from src.screening.service import (
    build_screening_log,
    get_name_index,
    lock_live_entries,
)

logger = logging.getLogger(__name__)


async def claim_next_batch(session: AsyncSession) -> uuid.UUID | None:
    stale_before = datetime.now(UTC) - timedelta(seconds=settings.batch_stale_after_s)
    candidate = (
        select(ScreeningBatch.id)
        .where(
            or_(
                ScreeningBatch.status == BatchStatus.QUEUED,
                and_(
                    ScreeningBatch.status == BatchStatus.RUNNING,
                    ScreeningBatch.heartbeat_at < stale_before,
                ),
            )
        )
        .order_by(ScreeningBatch.queued_at)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    claimed = (
        await session.execute(
            update(ScreeningBatch)
            .where(ScreeningBatch.id == candidate)
            .values(
                status=BatchStatus.RUNNING,
                heartbeat_at=func.now(),
                started_at=func.coalesce(ScreeningBatch.started_at, func.now()),
            )
            .returning(ScreeningBatch.id)
        )
    ).scalar_one_or_none()
    await session.commit()
    return claimed


# Mapped fields that identify the counterparty for carrying decisions over
_SUBJECT_FIELDS = ("name", "date_of_birth", "national_id", "country", "entity_type")
# ...and those that make two subjects of one group the same subject
_SAME_SUBJECT_FIELDS = (*_SUBJECT_FIELDS, "record_id")


def _subject(fields: dict[str, Any], mapping: BatchMapping) -> Subject:
    """Key: the record id, else key context + name (ADR 0009); else none, as
    row numbers are not a stable identity."""
    return subject_for(
        subject_key(fields, mapping),
        {f: str(fields[f]) for f in _SUBJECT_FIELDS if fields.get(f)},
    )


def _same_subject_key(draft: SubjectDraft) -> str:
    """Identical subjects of one group are screened once: a company in a merged
    cell is repeated on every row of its block."""
    f = draft.fields
    values = [str(f.get(k) or "") for k in _SAME_SUBJECT_FIELDS]
    values += [f"{k}={v}" for k, v in sorted((f.get("context") or {}).items())]
    return f"{draft.group_index}|" + "|".join(canonical(v) for v in values)


async def _earlier_subjects(
    session: AsyncSession, batch_id: uuid.UUID, keys: set[str]
) -> dict[str, BatchSubject]:
    if not keys:
        return {}
    found = (
        await session.execute(
            select(BatchSubject).where(
                BatchSubject.batch_id == batch_id,
                BatchSubject.parse["same_as_key"].astext.in_(keys),
            )
        )
    ).scalars()
    return {str(s.parse["same_as_key"]): s for s in found}


async def _process_chunk(
    session: AsyncSession,
    batch: ScreeningBatch,
    rows: list[BatchRow],
    mapping: BatchMapping,
    index: NameIndex,
    threshold: float,
) -> None:
    drafts: list[tuple[BatchRow, SubjectDraft]] = []
    for row in rows:
        cells = row.cells if isinstance(row.cells, list) else []
        drafts.extend((row, d) for d in extract_subjects(cells, mapping))
        row.cells = {}  # raw cells are not kept (ADR 0009 §6)

    # Repeats of a subject already seen in this batch are noted, not screened
    keyed = [(row, d, _same_subject_key(d)) for row, d in drafts if not d.skip_reason]
    earlier = await _earlier_subjects(session, batch.id, {k for _, _, k in keyed})
    new_subjects: list[BatchSubject] = []
    to_screen: list[tuple[BatchSubject, str]] = []  # (subject, normalised name)
    for row, draft in drafts:
        if draft.skip_reason:
            new_subjects.append(_record(batch, row, draft, RowStatus.SKIPPED))
            batch.skipped_count += 1
            continue
        key = _same_subject_key(draft)
        if key in earlier:
            first = earlier[key]
            first.fields = {
                **first.fields,
                "also_rows": [*first.fields.get("also_rows", []), row.row_number],
            }
            continue
        subject = _record(batch, row, draft, RowStatus.SCREENED)
        subject.parse = {**subject.parse, "same_as_key": key}
        earlier[key] = subject
        new_subjects.append(subject)
        to_screen.append((subject, matcher.normalise(subject.fields["name"])))

    for row in rows:
        row.status = RowStatus.SCREENED

    if to_screen:
        # Each distinct name is scored once, then fanned out to its subjects
        unique = list(dict.fromkeys(norm for _, norm in to_screen))
        t0 = time.monotonic()
        outcomes = await asyncio.to_thread(index.match_many, unique, threshold)
        per_subject_ms = int((time.monotonic() - t0) * 1000 / len(to_screen))
        by_name = dict(zip(unique, outcomes, strict=True))

        live_ids = await lock_live_entries(
            session, (h.entry.entry_id for o in outcomes for h in o.hits)
        )
        identities = {id(s): _subject(s.fields, mapping) for s, _ in to_screen}
        hit_subjects = [identities[id(s)] for s, n in to_screen if by_name[n].hits]
        priors = await find_prior_decisions(session, hit_subjects)

        logs, all_hits = [], []
        for subject, norm in to_screen:
            outcome = by_name[norm]
            fields = subject.fields
            log, hits = build_screening_log(
                external_id=fields.get("record_id")
                or f"row {subject.row_number} {fields.get('group', '')}".strip(),
                queried_name=fields["name"],
                outcome=outcome,
                index=index,
                threshold=threshold,
                duration_ms=per_subject_ms,
                live_ids=live_ids,
                subject=identities[id(subject)],
                priors=priors,
            )
            log.batch_id = batch.id
            logs.append(log)
            all_hits.extend(hits)
            subject.screening_log_id = log.id
            batch.screened_count += 1
            if outcome.hits:
                batch.hit_row_count += 1
                batch.hit_count += len(outcome.hits)

        # No ORM relationship ties these tables together, so insert the logs
        # first, then the hits and subjects that reference them.
        session.add_all(logs)
        await session.flush()
        session.add_all(all_hits)

    session.add_all(new_subjects)
    batch.heartbeat_at = datetime.now(UTC)
    await session.commit()


def _record(
    batch: ScreeningBatch, row: BatchRow, draft: SubjectDraft, status: RowStatus
) -> BatchSubject:
    return BatchSubject(
        batch_id=batch.id,
        row_number=row.row_number,
        group_index=draft.group_index,
        ordinal=draft.ordinal,
        fields=dict(draft.fields),
        parse=draft.parse,
        status=status,
        skip_reason=draft.skip_reason,
    )


async def process_batch(
    session: AsyncSession, batch_id: uuid.UUID, stop: asyncio.Event | None = None
) -> None:
    """Screen every PENDING row of a claimed batch, resuming if interrupted."""
    batch = await session.get(ScreeningBatch, batch_id)
    if batch is None or batch.column_mapping is None:
        return
    mapping = BatchMapping.model_validate(batch.column_mapping)

    # The index is fixed for the whole run, so one run never mixes list versions.
    # A resumed run may use newer lists; both versions are then recorded.
    index = await get_name_index(session)
    threshold = batch.threshold_used or settings.screening_threshold
    versions = set(batch.list_sync_ids or []) | set(index.list_sync_ids.values())
    batch.list_sync_ids = sorted(versions) or None
    batch.engine_version = matcher.ENGINE_VERSION
    batch.threshold_used = threshold
    await session.commit()

    while True:
        if stop is not None and stop.is_set():
            # Shutting down: hand the batch back so the next start resumes it
            batch.status = BatchStatus.QUEUED
            await session.commit()
            return
        rows = list(
            (
                await session.execute(
                    select(BatchRow)
                    .where(
                        BatchRow.batch_id == batch_id,
                        BatchRow.status == RowStatus.PENDING,
                    )
                    .order_by(BatchRow.row_number)
                    .limit(settings.batch_chunk_size)
                )
            ).scalars()
        )
        if not rows:
            break
        await _process_chunk(session, batch, rows, mapping, index, threshold)

    batch.status = BatchStatus.COMPLETED
    batch.finished_at = datetime.now(UTC)
    await session.commit()


async def _fail(
    session_factory: async_sessionmaker[AsyncSession],
    batch_id: uuid.UUID,
    exc: BaseException,
) -> None:
    async with session_factory() as session:
        batch = await session.get(ScreeningBatch, batch_id)
        if batch is not None:
            batch.status = BatchStatus.FAILED
            batch.error = f"{type(exc).__name__}: {exc}"[:2000]
            batch.finished_at = datetime.now(UTC)
            await session.commit()


async def purge_unstarted(session: AsyncSession) -> None:
    """Delete uploads never started within the TTL (their rows hold raw data)."""
    cutoff = datetime.now(UTC) - timedelta(hours=settings.batch_unstarted_ttl_hours)
    await session.execute(
        delete(ScreeningBatch).where(
            ScreeningBatch.status == BatchStatus.UPLOADED,
            ScreeningBatch.created_at < cutoff,
        )
    )
    await session.commit()


async def run_once(
    session_factory: async_sessionmaker[AsyncSession],
    stop: asyncio.Event | None = None,
) -> bool:
    """Claim and process one batch. Returns False when the queue is empty."""
    async with session_factory() as session:
        batch_id = await claim_next_batch(session)
    if batch_id is None:
        return False
    try:
        async with session_factory() as session:
            await process_batch(session, batch_id, stop)
    except Exception as exc:
        logger.exception("Batch %s failed", batch_id)
        await _fail(session_factory, batch_id, exc)
    return True


async def run_worker(
    session_factory: async_sessionmaker[AsyncSession], stop: asyncio.Event
) -> None:
    logger.info("Batch worker started")
    while not stop.is_set():
        worked = False
        try:
            worked = await run_once(session_factory, stop)
            if not worked:
                async with session_factory() as session:
                    await purge_unstarted(session)
        except Exception:
            logger.exception("Batch worker loop error")
        if not worked:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), settings.batch_poll_interval_s)
    logger.info("Batch worker stopped")
