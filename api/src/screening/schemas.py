import uuid
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.screening import evidence as ev


class ScreeningRequest(BaseModel):
    external_id: str
    name: str
    # Optional secondary identifiers: shown as evidence against each hit and
    # part of the counterparty identity for review carry-over (ADR 0008)
    date_of_birth: str | None = Field(default=None, max_length=40)
    country: str | None = Field(default=None, max_length=100)
    entity_type: Literal["PERSON", "ENTITY"] | None = None

    def evidence_inputs(self) -> dict[str, str]:
        return {
            k: v
            for k, v in {
                "date_of_birth": self.date_of_birth,
                "country": self.country,
                "entity_type": self.entity_type,
            }.items()
            if v
        }


class ListDetails(BaseModel):
    """What the list says about the entry (ADR 0008)."""

    reference_number: str | None  # public reference, e.g. EU.320.35, QDi.014
    birth_dates: list[str]  # as listed: 1957-01-01, c. 1963, 1960–1962
    nationalities: list[str]  # ISO alpha-2
    countries: list[str]  # birth place / address, ISO alpha-2

    @classmethod
    def build(
        cls, reference_number: str | None, details: Mapping[str, Any] | None
    ) -> "ListDetails":
        return cls(
            reference_number=reference_number,
            birth_dates=[ev.format_birth_date(b) for b in ev.birth_dates(details)],
            nationalities=ev.codes(details, "nationalities"),
            countries=ev.codes(details, "countries"),
        )


class EvidenceCheck(BaseModel):
    result: str  # MATCH | PARTIAL | MISMATCH | UNKNOWN
    detail: str


class EvidenceResponse(BaseModel):
    """File vs list. Helps the reviewer; never changes the result (ADR 0008)."""

    date_of_birth: EvidenceCheck
    country: EvidenceCheck
    entity_type: EvidenceCheck

    @classmethod
    def build(cls, evidence: ev.Evidence) -> "EvidenceResponse":
        def check(c: ev.Check) -> EvidenceCheck:
            return EvidenceCheck(result=c.result.value, detail=c.detail)

        return cls(
            date_of_birth=check(evidence.date_of_birth),
            country=check(evidence.country),
            entity_type=check(evidence.entity_type),
        )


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
    list_details: ListDetails
    evidence: EvidenceResponse


class ListVersion(BaseModel):
    list_sync_id: uuid.UUID
    source_list: str
    synced_at: datetime
    entry_count: int
    stale: bool  # older than LIST_MAX_AGE_DAYS when screened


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
    list_versions: list[ListVersion]  # what this screening was checked against
    stale_list_warning: str | None  # set when a list is older than LIST_MAX_AGE_DAYS


class HistorySource(StrEnum):
    """Which screenings the history shows (F11)."""

    SINGLE = "single"  # one-off screens from the Screen page / API
    BATCH = "batch"  # rows of spreadsheet batches
    ALL = "all"


class HistoryItem(BaseModel):
    screening_id: uuid.UUID
    external_id: str
    queried_name: str
    result: str
    score: float
    screened_at: datetime
    duration_ms: int
    batch_id: uuid.UUID | None  # set when the screening came from a batch


class HistoryResponse(BaseModel):
    items: list[HistoryItem]
    total: int
    page: int
    page_size: int
