"""
Excel export of a screened batch (ADR 0005).

Sheets: Summary (evidence + reconciliation), Results (every row), Hits (one line
per potential match, with empty review columns), Skipped (row + reason).
Text cells starting with = + - @ are escaped so they cannot run as formulas.
"""

import asyncio
import io
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.batch import service
from src.batch.models import BatchStatus, BatchSubject, RowStatus
from src.batch.schemas import BatchDetailResponse
from src.review.models import HitDecision, review_status
from src.review.service import decisions_by_id, latest_decisions
from src.screening import evidence as ev
from src.screening.models import MatchResult, ScreeningHit, ScreeningLog

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Mapped input fields, in display order: (field key, column title)
_INPUT_FIELDS = (
    ("record_id", "Record ID"),
    ("entity_type_raw", "Type (as in file)"),
    ("date_of_birth", "Date of birth"),
    ("country", "Country"),
    ("national_id", "National ID"),
)


def safe_text(value: object) -> object:
    """Neutralise spreadsheet formula injection in text cells."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _timestamp(value: datetime | None) -> str:
    return f"{value:%Y-%m-%d %H:%M:%S}" if value else ""


@dataclass(frozen=True)
class _ExportRow:
    row_number: int
    status: str
    skip_reason: str | None
    fields: dict[str, Any]
    result: str | None
    best_score: float | None
    hits: list[ScreeningHit]


@dataclass(frozen=True)
class _Decisions:
    latest: dict[uuid.UUID, HitDecision]  # hit id -> decision in force
    prior: dict[uuid.UUID, HitDecision]  # decision id -> carried-over decision

    def for_hit(
        self, hit: ScreeningHit
    ) -> tuple[HitDecision | None, HitDecision | None]:
        own = self.latest.get(hit.id)
        prior = self.prior.get(hit.prior_decision_id) if hit.prior_decision_id else None
        return own, prior


def _describe(decision: HitDecision) -> str:
    parts = [decision.decision]
    if decision.reason_code:
        parts.append(f"({decision.reason_code})")
    parts.append(f"by {decision.decided_by} on {_timestamp(decision.decided_at)}")
    return " ".join(parts)


async def _load_rows(
    session: AsyncSession, batch_id: uuid.UUID
) -> tuple[list[_ExportRow], _Decisions]:
    rows = (
        (
            await session.execute(
                select(BatchSubject)
                .where(BatchSubject.batch_id == batch_id)
                .order_by(
                    BatchSubject.row_number,
                    BatchSubject.group_index,
                    BatchSubject.ordinal,
                )
            )
        )
        .scalars()
        .all()
    )
    logs = {
        log.id: log
        for log in (
            await session.execute(
                select(ScreeningLog)
                .options(selectinload(ScreeningLog.hits))
                .where(ScreeningLog.batch_id == batch_id)
            )
        ).scalars()
    }
    result = []
    for row in rows:
        log = logs.get(row.screening_log_id) if row.screening_log_id else None
        result.append(
            _ExportRow(
                row_number=row.row_number,
                status=row.status,
                skip_reason=row.skip_reason,
                fields=dict(row.fields),
                result=MatchResult(log.result).value if log else None,
                best_score=log.best_score if log else None,
                hits=list(log.hits) if log else [],
            )
        )
    hits = [h for r in result for h in r.hits]
    decisions = _Decisions(
        latest=await latest_decisions(session, (h.id for h in hits)),
        prior=await decisions_by_id(
            session, (h.prior_decision_id for h in hits if h.prior_decision_id)
        ),
    )
    return result, decisions


def _render(
    detail: BatchDetailResponse, rows: list[_ExportRow], decisions: _Decisions
) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook(write_only=True)
    bold = Font(bold=True)

    def sheet(
        title: str, headers: list[str], body: list[list[object]], widths: list[int]
    ) -> None:
        ws = workbook.create_sheet(title)
        for i, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = width
        ws.freeze_panes = "A2"
        if body:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(body) + 1}"
        header_cells = []
        for h in headers:
            cell = WriteOnlyCell(ws, value=h)
            cell.font = bold
            header_cells.append(cell)
        ws.append(header_cells)
        for values in body:
            ws.append([safe_text(v) for v in values])

    used_fields = [
        (key, title)
        for key, title in _INPUT_FIELDS
        if any(key in r.fields for r in rows)
    ]

    # Every processed row has a result line of its own, or repeats a subject
    # already listed on an earlier row (ADR 0009)
    covered = len(
        {r.row_number for r in rows}
        | {int(n) for r in rows for n in r.fields.get("also_rows", [])}
    )

    # --- Summary -----------------------------------------------------------
    versions = "; ".join(
        f"{v.source_list} synced {v.synced_at:%Y-%m-%d %H:%M} UTC, "
        f"{v.entry_count} entries" + (" (STALE)" if v.stale else "")
        for v in detail.list_versions
    )
    summary: list[list[object]] = [
        ["File", detail.filename],
        ["Sheet", detail.sheet_name or "(CSV)"],
        ["File SHA-256", detail.file_sha256],
        ["Uploaded by", detail.created_by or "(not given)"],
        ["Uploaded at (UTC)", _timestamp(detail.created_at)],
        ["Screening started (UTC)", _timestamp(detail.started_at)],
        ["Screening finished (UTC)", _timestamp(detail.finished_at)],
        ["Status", detail.status],
        ["Lists screened against", versions or "(none recorded)"],
        ["Warning", detail.stale_list_warning or ""],
        ["Matching engine", detail.engine_version or ""],
        ["Match threshold", detail.threshold_used],
        ["", ""],
        ["Rows in file", detail.total_rows],
        ["Rows covered by a result line", covered],
        ["Rows not processed", detail.pending_count],
        ["Reconciles (rows = covered + not processed)",
         "YES" if detail.total_rows == covered + detail.pending_count else "NO"],
        ["Subjects screened", detail.screened_count],
        ["Subjects skipped (with a reason)", detail.skipped_count],
        ["Errors", detail.error_count],
        ["Subjects with potential matches", detail.hit_row_count],
        ["Potential matches (hits)", detail.hit_count],
        ["", ""],
        ["Review (at export time)", ""],
        ["Hits needing review", detail.review.needs_review],
        ["  of which open", detail.review.open],
        ["  of which waiting for information", detail.review.needs_info],
        ["Hits previously cleared (earlier false positive)",
         detail.review.previously_cleared],
        ["Hits decided false positive", detail.review.false_positive],
        ["Hits confirmed true match", detail.review.true_match],
        ["Rows needing review", detail.review.rows_needing_review],
        ["", ""],
        ["Note", "A potential match is not a confirmed match. Every hit needs human "
                 "review before any action is taken."],
        ["Evidence checks", "DOB, country and type checks compare the file with "
                            "the list entry to help review. They never change a "
                            "result or close an alert. Evidence version "
                            f"{ev.EVIDENCE_VERSION}."],
    ]  # fmt: skip
    sheet("Summary", ["Item", "Value"], summary, [40, 90])

    # --- Results -----------------------------------------------------------
    results_headers = (
        ["Row", "Name screened"]
        + [title for _, title in used_fields]
        + ["Status", "Result", "Hits", "Top score", "Top match (list name)",
           "Top match list", "Top match reference", "Best score", "Skip reason"]
    )  # fmt: skip
    results_body: list[list[object]] = []
    for r in rows:
        top = r.hits[0] if r.hits else None
        results_body.append(
            [r.row_number, r.fields.get("name", "")]
            + [r.fields.get(key, "") for key, _ in used_fields]
            + [
                r.status,
                r.result or "",
                len(r.hits),
                round(top.score, 4) if top else None,
                top.primary_name if top else "",
                top.source_list if top else "",
                (top.list_reference_number or top.list_external_id) if top else "",
                round(r.best_score, 4) if r.best_score is not None else None,
                r.skip_reason or "",
            ]
        )
    sheet(
        "Results",
        results_headers,
        results_body,
        [7, 32] + [16] * len(used_fields) + [11, 17, 6, 10, 36, 10, 18, 10, 30],
    )

    # --- Hits --------------------------------------------------------------
    hits_headers = (
        ["Row", "Name screened"]
        + [title for _, title in used_fields]
        + ["Rank", "Score", "List primary name", "Matched list name", "Matched via",
           "List", "List reference", "List ID", "Listed as",
           "List date(s) of birth", "List nationality", "List other countries",
           "DOB check", "DOB detail", "Country check", "Country detail",
           "Type check", "Review status",
           "Decision", "Reason", "Reviewer", "Review date (UTC)", "Comment",
           "Prior decision (earlier screening)"]
    )  # fmt: skip
    hits_body: list[list[object]] = []
    for r in rows:
        for h in r.hits:
            own, prior = decisions.for_hit(h)
            evidence = ev.evidence_for(r.fields, h.entity_type, h.list_details)
            status = review_status(
                own.decision if own else None, prior.decision if prior else None
            )
            hits_body.append(
                [r.row_number, r.fields.get("name", "")]
                + [r.fields.get(key, "") for key, _ in used_fields]
                + [
                    h.rank,
                    round(h.score, 4),
                    h.primary_name,
                    h.matched_name,
                    h.matched_name_kind.title(),
                    h.source_list,
                    h.list_reference_number or "",
                    h.list_external_id,
                    h.entity_type.title(),
                    "; ".join(
                        ev.format_birth_date(b) for b in ev.birth_dates(h.list_details)
                    ),
                    ", ".join(ev.codes(h.list_details, "nationalities")),
                    ", ".join(ev.codes(h.list_details, "countries")),
                    evidence.date_of_birth.result.value,
                    evidence.date_of_birth.detail,
                    evidence.country.result.value,
                    evidence.country.detail,
                    evidence.entity_type.result.value,
                    status.value,
                    own.decision if own else "",
                    (own.reason_code or "") if own else "",
                    own.decided_by if own else "",
                    _timestamp(own.decided_at) if own else "",
                    (own.comment or "") if own else "",
                    _describe(prior) if prior else "",
                ]
            )  # fmt: skip
    sheet(
        "Hits",
        hits_headers,
        hits_body,
        [7, 32]
        + [16] * len(used_fields)
        + [6, 8, 36, 36, 11, 6, 14, 12, 10, 24, 14, 14, 11, 40, 11, 40, 11]
        + [20, 16, 22, 16, 19, 40, 50],
    )

    # --- Skipped -----------------------------------------------------------
    skipped = [
        [r.row_number, r.skip_reason or ""]
        for r in rows
        if r.status == RowStatus.SKIPPED
    ]
    sheet("Skipped", ["Row", "Reason"], skipped, [7, 40])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def build_export(session: AsyncSession, batch_id: uuid.UUID) -> tuple[str, bytes]:
    detail = await service.get_batch_detail(session, batch_id)
    if detail.status not in (BatchStatus.COMPLETED, BatchStatus.FAILED):
        raise service.BatchConflictError("The batch has not finished screening yet.")
    rows, decisions = await _load_rows(session, batch_id)
    content = await asyncio.to_thread(_render, detail, rows, decisions)
    stem = detail.filename.rsplit(".", 1)[0][:60] or "batch"
    return f"screening-{stem}-{detail.created_at:%Y%m%d-%H%M}.xlsx", content
