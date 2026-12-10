import uuid
from datetime import datetime

from pydantic import BaseModel


class ScreeningRequest(BaseModel):
    external_id: str
    name: str


class PriorDecision(BaseModel):
    """A review decision (ADR 0006)."""

    decision_id: uuid.UUID
    decision: str  # FALSE_POSITIVE | TRUE_MATCH | NEEDS_INFO
    reason_code: str | None
    comment: str | None
    decided_by: str
    decided_at: datetime


class MatchedEntry(BaseModel):
    hit_id: uuid.UUID  # use with /v1/review/hits/{hit_id}/decisions
    # Latest decision on an equivalent earlier hit (same counterparty, same
    # unchanged list entry); None if never reviewed or anything changed
    prior_decision: PriorDecision | None
    entry_id: uuid.UUID
    primary_name: str
    source_list: str
    score: float
    external_id: str
    entity_type: str
    matched_name: str  # the list name (primary or alias) that scored best
    matched_name_kind: str  # "PRIMARY" | "ALIAS"


class ScreeningResponse(BaseModel):
    screening_id: uuid.UUID
    external_id: str
    result: str
    score: float  # top hit score; 0.0 when there is no hit
    best_score: float  # highest composite seen, even below threshold
    matched_entry: MatchedEntry | None  # top hit (kept for compatibility)
    hits: list[MatchedEntry]  # every hit >= threshold, ranked
    screened_at: datetime
    duration_ms: int


class HistoryItem(BaseModel):
    screening_id: uuid.UUID
    external_id: str
    queried_name: str
    result: str
    score: float
    screened_at: datetime
    duration_ms: int


class HistoryResponse(BaseModel):
    items: list[HistoryItem]
    total: int
    page: int
    page_size: int
