"""
Batch screening service (ADR 0005): upload staging, mapping, results queries.

The background processing itself lives in worker.py.
"""

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, Select, and_, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.batch.cells import FLAG_TEXT, Flag
from src.batch.mapping import header_signature, suggest_batch_mapping
from src.batch.models import (
    BatchRow,
    BatchStatus,
    BatchSubject,
    ReviewFilter,
    RowStatus,
    ScreeningBatch,
)
from src.batch.parser import parse_upload
from src.batch.schemas import (
    BatchDetailResponse,
    BatchHitResponse,
    BatchListResponse,
    BatchMapping,
    BatchRowResponse,
    BatchRowsResponse,
    BatchSummaryResponse,
    DataQualityFlag,
    ReviewCounts,
    StartBatchRequest,
    SubjectGroup,
)
from src.config import settings
from src.ingestion.models import SanctionEntry
from src.review.models import NEEDS_REVIEW, HitDecision, ReviewStatus, review_status
from src.review.service import (
    decisions_by_id,
    hit_review_status_query,
    latest_decisions,
    review_counts_for_logs,
    to_response,
)
from src.screening.evidence import evidence_for
from src.screening.models import MatchResult, ScreeningHit, ScreeningLog
from src.screening.schemas import EvidenceResponse, ListDetails, ListVersion
from src.screening.service import (
    current_list_sync_ids,
    list_versions,
    stale_warning,
    to_prior_decision,
)

PREVIEW_ROWS = 20


class BatchNotFoundError(Exception):
    pass


class BatchConflictError(Exception):
    """The batch is in the wrong state, or the system is not ready for it."""


class MappingError(Exception):
    pass


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


async def create_batch(
    session: AsyncSession,
    *,
    filename: str,
    data: bytes,
    sheet: str | None,
    header_row: int,
    created_by: str | None,
) -> BatchDetailResponse:
    """Parse and stage an upload. Raises parser.FileRejectedError."""
    parsed = await asyncio.to_thread(
        parse_upload,
        filename,
        data,
        sheet=sheet,
        header_row=header_row,
        max_rows=settings.batch_max_rows,
    )
    batch = ScreeningBatch(
        id=uuid.uuid4(),
        status=BatchStatus.UPLOADED,
        filename=filename,
        file_sha256=hashlib.sha256(data).hexdigest(),
        file_size_bytes=len(data),
        sheet_name=parsed.sheet_name,
        sheet_names=parsed.sheet_names,
        header_row=header_row,
        headers=parsed.headers,
        header_signature=header_signature(parsed.headers),
        total_rows=len(parsed.rows),
        created_by=(created_by or "").strip() or None,
    )
    session.add(batch)
    await session.flush()
    await session.execute(
        insert(BatchRow),
        [
            {
                "batch_id": batch.id,
                "row_number": number,
                "cells": cells,
                "status": RowStatus.PENDING,
            }
            for number, cells in parsed.rows
        ],
    )
    await session.commit()
    return await get_batch_detail(session, batch.id)


# ---------------------------------------------------------------------------
# Start
# ---------------------------------------------------------------------------


async def start_batch(
    session: AsyncSession, batch_id: uuid.UUID, body: StartBatchRequest
) -> BatchDetailResponse:
    batch = (
        await session.execute(
            select(ScreeningBatch)
            .where(ScreeningBatch.id == batch_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if batch is None:
        raise BatchNotFoundError
    if batch.status != BatchStatus.UPLOADED:
        raise BatchConflictError(
            f"The batch has already been started ({batch.status})."
        )

    out_of_range = [i for i in body.mapping.used_columns() if i >= len(batch.headers)]
    if out_of_range:
        raise MappingError(
            f"Column index {out_of_range[0]} does not exist in the file."
        )

    has_entries = (
        await session.execute(select(SanctionEntry.id).limit(1))
    ).first() is not None
    if not has_entries:
        # Screening against empty lists would report every row as NO_MATCH
        raise BatchConflictError(
            "No sanctions lists are loaded. Run a data sync before screening."
        )

    batch.column_mapping = body.mapping.model_dump()
    batch.suggested_mapping = suggest_batch_mapping(batch.headers).model_dump()
    batch.status = BatchStatus.QUEUED
    batch.queued_at = datetime.now(UTC)
    await session.commit()
    return await get_batch_detail(session, batch_id)


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


def _summary_fields(batch: ScreeningBatch) -> dict[str, object]:
    return {
        "batch_id": batch.id,
        "status": batch.status,
        "filename": batch.filename,
        "sheet_name": batch.sheet_name,
        "total_rows": batch.total_rows,
        "screened_count": batch.screened_count,
        "skipped_count": batch.skipped_count,
        "error_count": batch.error_count,
        "hit_row_count": batch.hit_row_count,
        "hit_count": batch.hit_count,
        "created_by": batch.created_by,
        "created_at": batch.created_at,
        "finished_at": batch.finished_at,
    }


async def list_batches(session: AsyncSession, limit: int = 50) -> BatchListResponse:
    batches = (
        await session.execute(
            select(ScreeningBatch)
            .order_by(ScreeningBatch.created_at.desc())
            .limit(limit)
        )
    ).scalars()
    return BatchListResponse(
        items=[BatchSummaryResponse(**_summary_fields(b)) for b in batches]
    )


async def _list_versions(
    session: AsyncSession, batch: ScreeningBatch
) -> list[ListVersion]:
    """Versions the batch was screened with, or the current ones before start."""
    ids = batch.list_sync_ids or await current_list_sync_ids(session)
    return await list_versions(
        session, ids, reference=batch.started_at or datetime.now(UTC)
    )


_NAME_FIELDS = frozenset({"full_name", "first_name", "last_name"})
_GROUP_ONLY = frozenset({"label", "kind", "role"})


def _merge_group(
    previous: SubjectGroup,
    previous_suggestion: SubjectGroup | None,
    fresh: SubjectGroup,
) -> tuple[SubjectGroup, list[str]]:
    merged = previous.model_dump()
    old = previous_suggestion.model_dump() if previous_suggestion else {}
    used = set(previous.used_columns())
    additions = []
    for field, column in fresh.model_dump().items():
        if (
            field in _GROUP_ONLY
            or column is None
            or field in _NAME_FIELDS
            or merged[field] is not None
            or column in used
            or (previous_suggestion is not None and old.get(field) == column)
        ):
            continue
        merged[field] = column
        used.add(column)
        additions.append(field)
    return SubjectGroup.model_validate(merged), additions


def merge_reused_mapping(
    previous: BatchMapping,
    previous_suggestion: BatchMapping | None,
    fresh: BatchMapping,
) -> tuple[BatchMapping, list[str]]:
    """
    Fill gaps in a reused single-group mapping with columns the suggester newly
    recognises. A field the previous suggestion already proposed for the same
    column was removed on purpose and stays unmapped. Name fields are never
    changed. A mapping with several groups is reused as confirmed (ADR 0009).
    """
    single = [m for m in (previous, previous_suggestion, fresh) if m is not None]
    if any(len(m.groups) != 1 for m in single):
        return previous, []
    group, additions = _merge_group(
        previous.groups[0],
        previous_suggestion.groups[0] if previous_suggestion else None,
        fresh.groups[0],
    )
    return BatchMapping(groups=[group], context=previous.context), additions


async def _suggestion(
    session: AsyncSession, batch: ScreeningBatch
) -> tuple[BatchMapping, uuid.UUID | None, list[str]]:
    """Reuse the mapping of the last started batch with the same layout."""
    fresh = suggest_batch_mapping(batch.headers)
    previous = (
        await session.execute(
            select(
                ScreeningBatch.id,
                ScreeningBatch.column_mapping,
                ScreeningBatch.suggested_mapping,
            )
            .where(
                ScreeningBatch.header_signature == batch.header_signature,
                ScreeningBatch.column_mapping.is_not(None),
                ScreeningBatch.id != batch.id,
            )
            .order_by(ScreeningBatch.created_at.desc())
            .limit(1)
        )
    ).first()
    if previous is None:
        return fresh, None, []
    merged, additions = merge_reused_mapping(
        BatchMapping.model_validate(previous.column_mapping),
        (
            BatchMapping.model_validate(previous.suggested_mapping)
            if previous.suggested_mapping
            else None
        ),
        fresh,
    )
    return merged, previous.id, additions


async def get_batch_detail(
    session: AsyncSession, batch_id: uuid.UUID
) -> BatchDetailResponse:
    batch = await session.get(ScreeningBatch, batch_id, populate_existing=True)
    if batch is None:
        raise BatchNotFoundError

    suggested: BatchMapping | None = None
    reused_from: uuid.UUID | None = None
    additions: list[str] = []
    preview: list[list[str]] = []
    if batch.status == BatchStatus.UPLOADED:
        suggested, reused_from, additions = await _suggestion(session, batch)
        preview = [
            list(cells)
            for cells in (
                await session.execute(
                    select(BatchRow.cells)
                    .where(BatchRow.batch_id == batch.id)
                    .order_by(BatchRow.row_number)
                    .limit(PREVIEW_ROWS)
                )
            ).scalars()
        ]

    versions = await _list_versions(session, batch)
    review = await _review_counts(session, batch.id)
    # Progress counts rows; the screened and skipped counters count subjects
    pending = (
        await session.execute(
            select(func.count()).where(
                BatchRow.batch_id == batch.id, BatchRow.status == RowStatus.PENDING
            )
        )
    ).scalar_one()
    return BatchDetailResponse(
        **_summary_fields(batch),
        file_sha256=batch.file_sha256,
        file_size_bytes=batch.file_size_bytes,
        sheet_names=batch.sheet_names,
        header_row=batch.header_row,
        headers=batch.headers,
        column_mapping=(
            BatchMapping.model_validate(batch.column_mapping)
            if batch.column_mapping
            else None
        ),
        suggested_mapping=suggested,
        mapping_reused_from=reused_from,
        mapping_additions=additions,
        preview_rows=preview,
        pending_count=pending,
        list_versions=versions,
        stale_list_warning=stale_warning(versions),
        engine_version=batch.engine_version,
        threshold_used=batch.threshold_used,
        queued_at=batch.queued_at,
        started_at=batch.started_at,
        error=batch.error,
        review=review,
    )


def _rows_with_hit_status(
    batch_id: uuid.UUID, statuses: tuple[ReviewStatus, ...]
) -> Select[tuple[uuid.UUID]]:
    """Screening logs of this batch with at least one hit in one of `statuses`."""
    hit_status = hit_review_status_query().subquery()
    return (
        select(hit_status.c.screening_log_id)
        .join(ScreeningLog, ScreeningLog.id == hit_status.c.screening_log_id)
        .where(
            ScreeningLog.batch_id == batch_id,
            hit_status.c.review_status.in_([s.value for s in statuses]),
        )
    )


async def _review_counts(session: AsyncSession, batch_id: uuid.UUID) -> ReviewCounts:
    counts = await review_counts_for_logs(
        session,
        ScreeningHit.screening_log_id.in_(
            select(ScreeningLog.id).where(ScreeningLog.batch_id == batch_id)
        ),
    )
    rows_needing_review = (
        await session.execute(
            select(func.count()).select_from(
                _rows_with_hit_status(batch_id, NEEDS_REVIEW).distinct().subquery()
            )
        )
    ).scalar_one()
    return ReviewCounts(
        open=counts[ReviewStatus.OPEN],
        needs_info=counts[ReviewStatus.NEEDS_INFO],
        previously_cleared=counts[ReviewStatus.PREVIOUSLY_CLEARED],
        false_positive=counts[ReviewStatus.FALSE_POSITIVE],
        true_match=counts[ReviewStatus.TRUE_MATCH],
        needs_review=sum(counts[s] for s in NEEDS_REVIEW),
        rows_needing_review=rows_needing_review,
    )


async def get_rows(
    session: AsyncSession,
    batch_id: uuid.UUID,
    *,
    only_hits: bool,
    status: RowStatus | None,
    review: ReviewFilter | None = None,
    page: int,
    page_size: int,
) -> BatchRowsResponse:
    if await session.get(ScreeningBatch, batch_id) is None:
        raise BatchNotFoundError

    batch = await session.get(ScreeningBatch, batch_id)
    labels = (
        [g.label for g in BatchMapping.model_validate(batch.column_mapping).groups]
        if batch is not None and batch.column_mapping
        else []
    )
    stmt = select(BatchSubject).where(BatchSubject.batch_id == batch_id)
    if status is not None:
        stmt = stmt.where(BatchSubject.status == status)
    if only_hits:
        stmt = stmt.join(
            ScreeningLog, ScreeningLog.id == BatchSubject.screening_log_id
        ).where(ScreeningLog.result == MatchResult.POTENTIAL_MATCH)
    if review is not None:
        stmt = stmt.where(_review_filter(batch_id, review))

    total = (
        await session.execute(select(func.count()).select_from(stmt.subquery()))
    ).scalar_one()
    subjects = (
        (
            await session.execute(
                stmt.order_by(
                    BatchSubject.row_number,
                    BatchSubject.group_index,
                    BatchSubject.ordinal,
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )

    log_ids = [s.screening_log_id for s in subjects if s.screening_log_id]
    logs = {
        log.id: log
        for log in (
            await session.execute(
                select(ScreeningLog)
                .options(selectinload(ScreeningLog.hits))
                .where(ScreeningLog.id.in_(log_ids))
            )
        ).scalars()
    }

    hits = [h for log in logs.values() for h in log.hits]
    latest = await latest_decisions(session, (h.id for h in hits))
    priors = await decisions_by_id(
        session, (h.prior_decision_id for h in hits if h.prior_decision_id)
    )

    items = [
        _row_response(subject, logs, labels, latest, priors) for subject in subjects
    ]
    return BatchRowsResponse(items=items, total=total, page=page, page_size=page_size)


def subject_flags(parse: dict[str, object]) -> list[DataQualityFlag]:
    codes = parse.get("flags") or []
    known = {f.value: f for f in Flag}
    return [
        DataQualityFlag(code=str(c), text=FLAG_TEXT[known[str(c)]])
        for c in (codes if isinstance(codes, list) else [])
        if str(c) in known
    ]


def _row_response(
    subject: BatchSubject,
    logs: dict[uuid.UUID, ScreeningLog],
    labels: list[str],
    latest: dict[uuid.UUID, HitDecision],
    priors: dict[uuid.UUID, HitDecision],
) -> BatchRowResponse:
    log = logs.get(subject.screening_log_id) if subject.screening_log_id else None
    fields = dict(subject.fields)
    context = fields.pop("context", None) or {}
    role = fields.pop("role", None)
    original = fields.pop("original", None)
    parse = subject.parse or {}
    label = fields.get("group") or (
        labels[subject.group_index] if subject.group_index < len(labels) else ""
    )
    notes = parse.get("notes") or []
    return BatchRowResponse(
        row_number=subject.row_number,
        group_index=subject.group_index,
        group_label=str(label),
        ordinal=subject.ordinal,
        status=subject.status,
        skip_reason=subject.skip_reason,
        fields=fields,
        role=role,
        original=original,
        context={str(k): str(v) for k, v in context.items()},
        notes=[str(n) for n in notes] if isinstance(notes, list) else [],
        flags=subject_flags(parse),
        result=MatchResult(log.result).value if log else None,
        best_score=log.best_score if log else None,
        hits=[
            BatchHitResponse(
                hit_id=h.id,
                rank=h.rank,
                score=h.score,
                matched_name=h.matched_name,
                matched_name_kind=h.matched_name_kind,
                source_list=h.source_list,
                list_external_id=h.list_external_id,
                entity_type=h.entity_type,
                primary_name=h.primary_name,
                list_details=ListDetails.build(h.list_reference_number, h.list_details),
                evidence=EvidenceResponse.build(
                    evidence_for(fields, h.entity_type, h.list_details)
                ),
                **_review_fields(h, latest, priors),
            )
            for h in (log.hits if log else [])
        ],
    )


def _review_filter(batch_id: uuid.UUID, review: ReviewFilter) -> ColumnElement[bool]:
    log_id = BatchSubject.screening_log_id
    if review == ReviewFilter.NEEDS_REVIEW:
        return log_id.in_(_rows_with_hit_status(batch_id, NEEDS_REVIEW))
    if review == ReviewFilter.PREVIOUSLY_CLEARED:
        return log_id.in_(
            _rows_with_hit_status(batch_id, (ReviewStatus.PREVIOUSLY_CLEARED,))
        )
    if review == ReviewFilter.TRUE_MATCH:
        return log_id.in_(_rows_with_hit_status(batch_id, (ReviewStatus.TRUE_MATCH,)))
    # RESOLVED: has hits, and none of them still needs review
    return and_(
        log_id.in_(_rows_with_hit_status(batch_id, tuple(ReviewStatus))),
        log_id.not_in(_rows_with_hit_status(batch_id, NEEDS_REVIEW)),
    )


def _review_fields(
    hit: ScreeningHit,
    latest: dict[uuid.UUID, HitDecision],
    priors: dict[uuid.UUID, HitDecision],
) -> dict[str, object]:
    own = latest.get(hit.id)
    prior = priors.get(hit.prior_decision_id) if hit.prior_decision_id else None
    return {
        "review_status": review_status(
            own.decision if own else None, prior.decision if prior else None
        ),
        "latest_decision": to_response(own) if own else None,
        "prior_decision": to_prior_decision(prior) if prior else None,
    }
