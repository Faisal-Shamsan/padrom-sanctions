"""
Excel export of a screened batch (ADR 0005, per-subject report ADR 0009).

Sheets:
- Summary: evidence and reconciliation;
- By group: counts per subject group;
- Results: one line per subject, with what was read from each cell;
- Hits: one line per potential match, with empty review columns;
- Data quality: every flag, with the cell and what the system did;
- Skipped: row and reason.

Text cells starting with = + - @ are escaped so they cannot run as formulas.
"""

import asyncio
import io
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.batch import service
from src.batch.cells import FLAG_TEXT, Flag
from src.batch.models import BatchStatus, BatchSubject, RowStatus
from src.batch.schemas import BatchDetailResponse, SubjectGroup
from src.review.models import HitDecision, ReviewStatus, review_status
from src.review.priors import canonical
from src.review.service import decisions_by_id, latest_decisions
from src.screening import evidence as ev
from src.screening.countries import country_name, read_countries
from src.screening.models import MatchResult, ScreeningHit, ScreeningLog

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Mapped input fields shown as written, in display order: (key, column title).
# Country and date of birth get their own "as written" / "read as" pair.
_INPUT_FIELDS = (
    ("record_id", "Record ID"),
    ("entity_type_raw", "Type (as in file)"),
    ("national_id", "National ID"),
)

# Which cell a flag is about, and what the system did about it
_FLAG_CELL = {
    Flag.BIRTH_DATA_UNREADABLE: "date_of_birth",
    Flag.COUNTRY_UNRECOGNISED: "country",
}
_FLAG_ACTION = {
    Flag.NAME_IS_COUNTRY: "Screened as written. Check the row for a column shift.",
    Flag.NAME_HAS_NO_LETTERS: "Not screened.",
    Flag.ATTRIBUTES_WITHOUT_NAME: "Not screened: there is no name to screen.",
    Flag.NAME_CLEANED: "Screened the cleaned name.",
    Flag.FREE_TEXT: "Screened as written. Read the cell: it may hold several names.",
    Flag.BIRTH_DATA_UNREADABLE: "Screened. The birth data is not used as evidence.",
    Flag.COUNTRY_UNRECOGNISED: (
        "Screened. The unrecognised part is not used as evidence."
    ),
    Flag.DUPLICATE_SUBJECT: "Screened in each group.",
}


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
    group_index: int
    ordinal: int
    status: str
    skip_reason: str | None
    fields: dict[str, Any]  # mapped inputs and the name screened
    group: str
    role: str
    original: str  # the name cell as written
    context: dict[str, str]
    notes: list[str]
    flags: list[Flag]
    result: str | None
    best_score: float | None
    screened_at: datetime | None
    list_sync_ids: list[uuid.UUID]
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

    def status(self, hit: ScreeningHit) -> ReviewStatus:
        own, prior = self.for_hit(hit)
        return review_status(
            own.decision if own else None, prior.decision if prior else None
        )


def _describe(decision: HitDecision) -> str:
    parts = [decision.decision]
    if decision.reason_code:
        parts.append(f"({decision.reason_code})")
    parts.append(f"by {decision.decided_by} on {_timestamp(decision.decided_at)}")
    return " ".join(parts)


def _flags(parse: dict[str, Any]) -> list[Flag]:
    known = {f.value: f for f in Flag}
    codes = parse.get("flags") or []
    return [known[str(c)] for c in codes if str(c) in known]


def _export_row(
    subject: BatchSubject, log: ScreeningLog | None, labels: list[str]
) -> _ExportRow:
    fields = dict(subject.fields)
    context = fields.pop("context", None) or {}
    role = fields.pop("role", None) or ""
    original = fields.pop("original", None)
    group = fields.get("group") or (
        labels[subject.group_index] if subject.group_index < len(labels) else ""
    )
    parse = subject.parse or {}
    notes = parse.get("notes") or []
    return _ExportRow(
        row_number=subject.row_number,
        group_index=subject.group_index,
        ordinal=subject.ordinal,
        status=subject.status,
        skip_reason=subject.skip_reason,
        fields=fields,
        group=str(group),
        role=str(role),
        original=str(original if original is not None else fields.get("name", "")),
        context={str(k): str(v) for k, v in context.items()},
        notes=[str(n) for n in notes],
        flags=_flags(parse),
        result=MatchResult(log.result).value if log else None,
        best_score=log.best_score if log else None,
        screened_at=log.screened_at if log else None,
        list_sync_ids=list(log.list_sync_ids or []) if log else [],
        hits=list(log.hits) if log else [],
    )


async def _load_rows(
    session: AsyncSession, batch_id: uuid.UUID, labels: list[str]
) -> tuple[list[_ExportRow], _Decisions]:
    subjects = (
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
    result = [
        _export_row(
            s, logs.get(s.screening_log_id) if s.screening_log_id else None, labels
        )
        for s in subjects
    ]
    hits = [h for r in result for h in r.hits]
    decisions = _Decisions(
        latest=await latest_decisions(session, (h.id for h in hits)),
        prior=await decisions_by_id(
            session, (h.prior_decision_id for h in hits if h.prior_decision_id)
        ),
    )
    return result, decisions


# ---------------------------------------------------------------------------
# What was read from each cell
# ---------------------------------------------------------------------------


def country_read_as(value: str | None) -> str:
    """'Germany (DE)', 'United States (US), approx. from 'Amercian'', or why not."""
    if not value:
        return ""
    if ev.is_no_data(value):
        return "no data"
    reading = read_countries(value)
    parts = []
    for m in reading.matches:
        text = f"{country_name(m.code)} ({m.code})"
        if m.approximate:
            text += f", approx. from {m.text!r}"
        parts.append(text)
    parts += [f"not recognised: {u!r}" for u in reading.unrecognised]
    return "; ".join(parts) if parts else "no data"


def birth_read_as(value: str | None) -> str:
    if not value:
        return ""
    if ev.is_no_data(value):
        return "no data"
    parsed = ev.parse_input_date(value)
    return str(parsed) if parsed else "not understood"


def _duplicates(rows: list[_ExportRow]) -> dict[int, str]:
    """Subjects whose name (and context) appears in more than one group, by
    position in `rows`: 'Also Executive (row 3)'. Within a group, repeats are
    already screened once (also_rows)."""
    seen: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        name = r.fields.get("name", "")
        if r.status == RowStatus.SCREENED and name:
            key = (canonical(name), *(canonical(v) for v in r.context.values()))
            seen[key].append(i)
    found: dict[int, str] = {}
    for positions in seen.values():
        if len({rows[i].group_index for i in positions}) < 2:
            continue
        for i in positions:
            others = [
                f"{rows[j].group} (row {rows[j].row_number})"
                for j in positions
                if rows[j].group_index != rows[i].group_index
            ]
            found[i] = "Also " + ", ".join(others)
    return found


def _cell_ref(flag: Flag, group: SubjectGroup | None, headers: list[str]) -> str:
    from openpyxl.utils import get_column_letter

    if group is None:
        return ""
    attribute = _FLAG_CELL.get(flag)
    index = getattr(group, attribute) if attribute else None
    columns = [index] if index is not None else group.name_columns()
    return ", ".join(
        f"{get_column_letter(c + 1)} · {headers[c] if c < len(headers) else ''}"
        for c in columns
        if c is not None
    )


def _review_summary(r: _ExportRow, decisions: _Decisions) -> str:
    counts = Counter(decisions.status(h).value for h in r.hits)
    return ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))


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

    mapping = detail.column_mapping
    groups = list(mapping.groups) if mapping else []
    several_groups = len(groups) > 1
    context_labels = list(dict.fromkeys(k for r in rows for k in r.context))
    used_fields = [
        (key, title)
        for key, title in _INPUT_FIELDS
        if any(r.fields.get(key) for r in rows)
    ]
    has_country = any("country" in r.fields for r in rows)
    has_dob = any("date_of_birth" in r.fields for r in rows)
    has_role = any(r.role for r in rows)
    lists = detail.list_versions
    versions_by_id = {v.list_sync_id: v for v in lists}
    list_columns = list(dict.fromkeys(v.source_list for v in lists))
    duplicates = _duplicates(rows)

    def flags_of(i: int) -> list[Flag]:
        flags = list(rows[i].flags)
        if i in duplicates:
            flags.append(Flag.DUPLICATE_SUBJECT)
        return flags

    def who(r: _ExportRow) -> list[object]:
        """The columns that say which subject a line is about."""
        return (
            [r.row_number]
            + [r.context.get(label, "") for label in context_labels]
            + ([r.group] if several_groups else [])
            + ([r.role] if has_role else [])
            + [r.original, r.fields.get("name", "")]
        )

    who_headers = (
        ["Row"]
        + context_labels
        + (["Group"] if several_groups else [])
        + (["Role (from the cell)"] if has_role else [])
        + ["Name as written", "Name screened"]
    )
    who_widths = (
        [7] + [26] * len(context_labels) + ([16] if several_groups else [])
        + ([22] if has_role else []) + [32, 30]
    )  # fmt: skip

    def attributes(r: _ExportRow) -> list[object]:
        values: list[object] = [r.fields.get(key, "") for key, _ in used_fields]
        if has_country:
            country = r.fields.get("country", "")
            values += [country, country_read_as(country)]
        if has_dob:
            dob = r.fields.get("date_of_birth", "")
            values += [dob, birth_read_as(dob)]
        return values

    attribute_headers = [title for _, title in used_fields]
    attribute_widths = [16] * len(used_fields)
    if has_country:
        attribute_headers += ["Country / nationality as written", "read as"]
        attribute_widths += [18, 26]
    if has_dob:
        attribute_headers += ["Birth date / year as written", "read as"]
        attribute_widths += [16, 12]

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
        for v in lists
    )
    flag_count = sum(len(flags_of(i)) for i in range(len(rows)))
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
        ["Subject groups", ", ".join(g.label for g in groups)],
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
        ["Data-quality flags", flag_count],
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

    # --- By group ----------------------------------------------------------
    by_group: dict[str, Counter[str]] = {g.label: Counter() for g in groups}
    for i, r in enumerate(rows):
        c = by_group.setdefault(r.group, Counter())
        c["subjects"] += 1
        c[r.status] += 1
        if r.result == MatchResult.POTENTIAL_MATCH:
            c["matched"] += 1
            c["hits"] += len(r.hits)
        c["flags"] += len(flags_of(i))
    group_body: list[list[object]] = [
        [label, c["subjects"], c[RowStatus.SCREENED], c["matched"], c["hits"],
         c[RowStatus.SKIPPED], c[RowStatus.ERROR], c["flags"]]
        for label, c in by_group.items()
    ]  # fmt: skip
    sheet(
        "By group",
        ["Group", "Subjects", "Screened", "With potential matches", "Hits",
         "Skipped", "Errors", "Data-quality flags"],
        group_body,
        [22, 10, 10, 14, 8, 10, 8, 12],
    )  # fmt: skip

    # --- Results -----------------------------------------------------------
    results_headers = (
        who_headers
        + ["Also on rows"]
        + attribute_headers
        + ["Status", "Result", "Hits", "Top match (list name)", "Matched list name",
           "Top match list",
           "Top match reference", "Top score", "Best score", "DOB check (top match)",
           "Country check (top match)", "Review status", "Checked at (UTC)"]
        + [f"{name} list version (synced UTC)" for name in list_columns]
        + ["Data quality", "Notes", "Skip reason"]
    )  # fmt: skip
    results_body: list[list[object]] = []
    for i, r in enumerate(rows):
        top = r.hits[0] if r.hits else None
        evidence = (
            ev.evidence_for(r.fields, top.entity_type, top.list_details)
            if top
            else None
        )
        synced = {
            v.source_list: f"{v.synced_at:%Y-%m-%d %H:%M}"
            for sid in r.list_sync_ids
            if (v := versions_by_id.get(sid)) is not None
        }
        results_body.append(
            who(r)
            + [", ".join(str(n) for n in r.fields.get("also_rows", []))]
            + attributes(r)
            + [
                r.status,
                r.result or "",
                len(r.hits),
                top.primary_name if top else "",
                top.matched_name if top else "",
                top.source_list if top else "",
                (top.list_reference_number or top.list_external_id) if top else "",
                round(top.score, 4) if top else None,
                round(r.best_score, 4) if r.best_score is not None else None,
                evidence.date_of_birth.result.value if evidence else "",
                evidence.country.result.value if evidence else "",
                _review_summary(r, decisions),
                _timestamp(r.screened_at),
            ]
            + [synced.get(name, "") for name in list_columns]
            + [
                "; ".join(FLAG_TEXT[f] for f in flags_of(i)),
                "; ".join(r.notes + ([duplicates[i]] if i in duplicates else [])),
                r.skip_reason or "",
            ]
        )  # fmt: skip
    sheet(
        "Results",
        results_headers,
        results_body,
        who_widths + [10] + attribute_widths
        + [11, 17, 6, 34, 30, 8, 16, 9, 9, 12, 12, 18, 19]
        + [17] * len(list_columns) + [40, 40, 30],
    )  # fmt: skip

    # --- Hits --------------------------------------------------------------
    hits_headers = (
        who_headers
        + attribute_headers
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
            hits_body.append(
                who(r)
                + attributes(r)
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
                    decisions.status(h).value,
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
        who_widths
        + attribute_widths
        + [6, 8, 36, 36, 11, 6, 14, 12, 10, 24, 14, 14, 11, 40, 11, 40, 11]
        + [20, 16, 22, 16, 19, 40, 50],
    )

    # --- Data quality ------------------------------------------------------
    headers = detail.headers
    quality: list[list[object]] = []
    for i, r in enumerate(rows):
        group = groups[r.group_index] if r.group_index < len(groups) else None
        for flag in flags_of(i):
            attribute = _FLAG_CELL.get(flag)
            written = r.fields.get(attribute, "") if attribute else r.original
            action = _FLAG_ACTION[flag]
            if flag == Flag.NAME_CLEANED:
                action = f"Screened the cleaned name: {r.fields.get('name', '')}"
            if flag == Flag.DUPLICATE_SUBJECT:
                action = f"{action} {duplicates[i]}."
            quality.append(
                [r.row_number]
                + [r.context.get(label, "") for label in context_labels]
                + ([r.group] if several_groups else [])
                + [_cell_ref(flag, group, headers), written, FLAG_TEXT[flag], action]
            )
    sheet(
        "Data quality",
        ["Row"] + context_labels + (["Group"] if several_groups else [])
        + ["Cell", "Value as written", "Flag", "What the system did"],
        quality,
        [7] + [26] * len(context_labels) + ([16] if several_groups else [])
        + [28, 36, 50, 50],
    )  # fmt: skip

    # --- Skipped -----------------------------------------------------------
    skipped: list[list[object]] = [
        [r.row_number, *(r.context.get(label, "") for label in context_labels)]
        + ([r.group] if several_groups else [])
        + [r.skip_reason or ""]
        for r in rows
        if r.status == RowStatus.SKIPPED
    ]
    sheet(
        "Skipped",
        ["Row"] + context_labels + (["Group"] if several_groups else []) + ["Reason"],
        skipped,
        [7] + [26] * len(context_labels) + ([16] if several_groups else []) + [50],
    )  # fmt: skip

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def build_export(session: AsyncSession, batch_id: uuid.UUID) -> tuple[str, bytes]:
    detail = await service.get_batch_detail(session, batch_id)
    if detail.status not in (BatchStatus.COMPLETED, BatchStatus.FAILED):
        raise service.BatchConflictError("The batch has not finished screening yet.")
    labels = (
        [g.label for g in detail.column_mapping.groups] if detail.column_mapping else []
    )
    rows, decisions = await _load_rows(session, batch_id, labels)
    content = await asyncio.to_thread(_render, detail, rows, decisions)
    stem = detail.filename.rsplit(".", 1)[0][:60] or "batch"
    return f"screening-{stem}-{detail.created_at:%Y%m%d-%H%M}.xlsx", content
