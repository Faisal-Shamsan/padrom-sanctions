"""
Review decisions on screening hits (ADR 0006). Append-only.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DDL, DateTime, ForeignKey, Text, event, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.base import Base


class Decision(StrEnum):
    FALSE_POSITIVE = "FALSE_POSITIVE"
    TRUE_MATCH = "TRUE_MATCH"
    NEEDS_INFO = "NEEDS_INFO"


class ReasonCode(StrEnum):
    DIFFERENT_DOB = "DIFFERENT_DOB"
    DIFFERENT_NATIONALITY = "DIFFERENT_NATIONALITY"
    PERSON_VS_ENTITY = "PERSON_VS_ENTITY"
    COMMON_NAME = "COMMON_NAME"
    OTHER = "OTHER"


class ReviewStatus(StrEnum):
    """Where a hit stands in review. Derived, never stored."""

    OPEN = "OPEN"  # no decision, no earlier clearance
    PREVIOUSLY_CLEARED = "PREVIOUSLY_CLEARED"  # an equivalent hit was cleared
    NEEDS_INFO = "NEEDS_INFO"  # latest decision on this hit
    FALSE_POSITIVE = "FALSE_POSITIVE"
    TRUE_MATCH = "TRUE_MATCH"


# Statuses that still need a reviewer's attention
NEEDS_REVIEW = (ReviewStatus.OPEN, ReviewStatus.NEEDS_INFO)


def review_status(latest: str | None, prior: str | None) -> ReviewStatus:
    """A decision on the hit itself wins; otherwise a prior clearance applies."""
    if latest is not None:
        return ReviewStatus(latest)
    if prior == Decision.FALSE_POSITIVE:
        return ReviewStatus.PREVIOUSLY_CLEARED
    return ReviewStatus.OPEN


class HitDecision(Base):
    __tablename__ = "hit_decision"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    hit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_hit.id"), index=True
    )
    decision: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str] = mapped_column(Text)
    # clock_timestamp(): decisions within one transaction stay strictly ordered
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


# Append-only in the database itself: UPDATE and DELETE are rejected.
# The Alembic migration creates the same function and trigger.
APPEND_ONLY_FUNCTION = """
CREATE OR REPLACE FUNCTION hit_decision_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'hit_decision is append-only: record a new decision instead';
END;
$$ LANGUAGE plpgsql
"""
APPEND_ONLY_TRIGGER = """
CREATE TRIGGER hit_decision_append_only
BEFORE UPDATE OR DELETE ON hit_decision
FOR EACH ROW EXECUTE FUNCTION hit_decision_append_only()
"""

for _statement in (APPEND_ONLY_FUNCTION, APPEND_ONLY_TRIGGER):
    event.listen(
        HitDecision.__table__,
        "after_create",
        DDL(_statement),  # type: ignore[no-untyped-call]
    )
