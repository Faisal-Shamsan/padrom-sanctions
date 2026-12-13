import uuid
from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, Field, model_validator

from src.batch.cells import SubjectKind
from src.review.schemas import DecisionResponse
from src.screening.schemas import (
    EvidenceResponse,
    ListDetails,
    ListVersion,
    PriorDecision,
)


class ColumnMapping(BaseModel):
    """Column indexes (0-based) for each field; None = not in the file."""

    full_name: int | None = Field(default=None, ge=0)
    first_name: int | None = Field(default=None, ge=0)
    last_name: int | None = Field(default=None, ge=0)
    record_id: int | None = Field(default=None, ge=0)
    entity_type: int | None = Field(default=None, ge=0)
    date_of_birth: int | None = Field(default=None, ge=0)
    country: int | None = Field(default=None, ge=0)
    national_id: int | None = Field(default=None, ge=0)

    def used_columns(self) -> list[int]:
        return [v for v in self.model_dump().values() if v is not None]


_NAME_FIELDS = ("full_name", "first_name", "last_name")


def _check_name_source(m: ColumnMapping, where: str) -> None:
    has_parts = m.first_name is not None or m.last_name is not None
    if m.full_name is None and not has_parts:
        raise ValueError(
            f"{where}: map a full-name column, or first-name and last-name."
        )
    if m.full_name is not None and has_parts:
        raise ValueError(
            f"{where}: map either a full-name column or name parts, not both."
        )
    if has_parts and (m.first_name is None or m.last_name is None):
        raise ValueError(f"{where}: map both the first-name and the last-name columns.")
    used = m.used_columns()
    if len(used) != len(set(used)):
        raise ValueError(f"{where}: each column can be mapped to one field only.")


class SubjectGroup(ColumnMapping):
    """One kind of subject in each row, such as board members (ADR 0009)."""

    label: str = Field(default="Counterparty", min_length=1, max_length=60)
    kind: SubjectKind = SubjectKind.ANY
    role: int | None = Field(default=None, ge=0)  # a column holding the function

    def used_columns(self) -> list[int]:
        fields = (*_NAME_FIELDS, "record_id", "entity_type", "date_of_birth",
                  "country", "national_id", "role")  # fmt: skip
        return [v for f in fields if (v := getattr(self, f)) is not None]

    def name_columns(self) -> list[int]:
        return [v for f in _NAME_FIELDS if (v := getattr(self, f)) is not None]


class ContextColumn(BaseModel):
    """A column shown beside every subject of its row ("Company")."""

    column: int = Field(ge=0)
    label: str = Field(min_length=1, max_length=60)
    # Identifies the subject, with its name, when no record id is mapped
    part_of_key: bool = False


class BatchMapping(BaseModel):
    """Mapping v2 (ADR 0009): subject groups plus context columns."""

    groups: list[SubjectGroup] = Field(min_length=1, max_length=10)
    context: list[ContextColumn] = Field(default_factory=list, max_length=10)

    @model_validator(mode="before")
    @classmethod
    def _from_flat(cls, data: Any) -> Any:
        """The ADR 0005 flat mapping is one group with no context."""
        if isinstance(data, dict) and "groups" not in data:
            return {"groups": [data], "context": []}
        if isinstance(data, ColumnMapping) and not isinstance(data, SubjectGroup):
            return {"groups": [data.model_dump()], "context": []}
        return data

    @model_validator(mode="after")
    def _check(self) -> Self:
        labels = [g.label.strip().lower() for g in self.groups]
        if len(labels) != len(set(labels)):
            raise ValueError("Each subject group needs its own label.")
        names: list[int] = []
        for group in self.groups:
            _check_name_source(group, group.label)
            names.extend(group.name_columns())
        if len(names) != len(set(names)):
            raise ValueError("A name column can belong to one subject group only.")
        context = [c.column for c in self.context]
        if len(context) != len(set(context)):
            raise ValueError("Each context column can be added once.")
        return self

    def used_columns(self) -> list[int]:
        return sorted(
            {c for g in self.groups for c in g.used_columns()}
            | {c.column for c in self.context}
        )


class StartBatchRequest(BaseModel):
    mapping: BatchMapping


class BatchSummaryResponse(BaseModel):
    """One batch, as shown in the batch list."""

    batch_id: uuid.UUID
    status: str
    filename: str
    sheet_name: str | None
    total_rows: int
    screened_count: int
    skipped_count: int
    error_count: int
    hit_row_count: int
    hit_count: int
    created_by: str | None
    created_at: datetime
    finished_at: datetime | None


class BatchListResponse(BaseModel):
    items: list[BatchSummaryResponse]


class ReviewCounts(BaseModel):
    """Hits per review status (ADR 0006)."""

    open: int
    needs_info: int
    previously_cleared: int
    false_positive: int
    true_match: int
    needs_review: int  # open + needs_info
    rows_needing_review: int


class BatchDetailResponse(BatchSummaryResponse):
    file_sha256: str
    file_size_bytes: int
    sheet_names: list[str]
    header_row: int
    headers: list[str]
    column_mapping: BatchMapping | None
    # Only while UPLOADED: what the user needs to confirm the mapping
    suggested_mapping: BatchMapping | None
    mapping_reused_from: uuid.UUID | None  # batch whose mapping was suggested
    # Fields added to a reused mapping because their column is newly recognised
    mapping_additions: list[str]
    preview_rows: list[list[str]]
    # Once started
    pending_count: int
    list_versions: list[ListVersion]
    stale_list_warning: str | None
    engine_version: str | None
    threshold_used: float | None
    queued_at: datetime | None
    started_at: datetime | None
    error: str | None
    review: ReviewCounts


class BatchHitResponse(BaseModel):
    hit_id: uuid.UUID
    rank: int
    score: float
    matched_name: str
    matched_name_kind: str
    source_list: str
    list_external_id: str
    entity_type: str
    primary_name: str
    list_details: ListDetails  # what the list says (ADR 0008)
    evidence: EvidenceResponse  # file vs list; informs review only
    review_status: str
    latest_decision: DecisionResponse | None  # on this hit
    prior_decision: PriorDecision | None  # carried over from an earlier screening


class DataQualityFlag(BaseModel):
    code: str
    text: str


class BatchRowResponse(BaseModel):
    """One subject of a row (ADR 0009); single-subject files have one per row."""

    row_number: int
    group_index: int
    group_label: str
    ordinal: int  # position among the names found in the same cell
    status: str
    skip_reason: str | None
    fields: dict[str, Any]  # mapped values (name, record_id, ...)
    role: str | None  # taken off the name cell, or from the group's role column
    original: str | None  # the name cell as in the file
    context: dict[str, str]  # context column label -> value
    notes: list[str]  # what the system did to read the name
    flags: list[DataQualityFlag]
    result: str | None
    best_score: float | None
    hits: list[BatchHitResponse]


class BatchRowsResponse(BaseModel):
    items: list[BatchRowResponse]
    total: int
    page: int
    page_size: int
