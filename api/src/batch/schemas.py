import uuid
from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, Field, model_validator

from src.review.schemas import DecisionResponse
from src.screening.schemas import EvidenceResponse, ListDetails, PriorDecision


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


class StartBatchRequest(BaseModel):
    mapping: ColumnMapping

    @model_validator(mode="after")
    def _check_name_source(self) -> Self:
        m = self.mapping
        has_parts = m.first_name is not None or m.last_name is not None
        if m.full_name is None and not has_parts:
            raise ValueError("Map a full-name column, or first-name and last-name.")
        if m.full_name is not None and has_parts:
            raise ValueError("Map either a full-name column or name parts, not both.")
        if has_parts and (m.first_name is None or m.last_name is None):
            raise ValueError("Map both the first-name and the last-name columns.")
        used = m.used_columns()
        if len(used) != len(set(used)):
            raise ValueError("Each column can be mapped to one field only.")
        return self


class ListVersion(BaseModel):
    list_sync_id: uuid.UUID
    source_list: str
    synced_at: datetime
    entry_count: int
    stale: bool  # older than LIST_MAX_AGE_DAYS when the batch was screened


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
    column_mapping: ColumnMapping | None
    # Only while UPLOADED: what the user needs to confirm the mapping
    suggested_mapping: ColumnMapping | None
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


class BatchRowResponse(BaseModel):
    row_number: int
    status: str
    skip_reason: str | None
    fields: dict[str, Any]  # mapped values (name, record_id, ...)
    result: str | None
    best_score: float | None
    hits: list[BatchHitResponse]


class BatchRowsResponse(BaseModel):
    items: list[BatchRowResponse]
    total: int
    page: int
    page_size: int
