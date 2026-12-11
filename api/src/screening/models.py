import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.dialects.postgresql import ENUM as PgENUM
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.base import Base


class MatchResult(StrEnum):
    POTENTIAL_MATCH = "POTENTIAL_MATCH"
    NO_MATCH = "NO_MATCH"


class MatchedNameKind(StrEnum):
    PRIMARY = "PRIMARY"
    ALIAS = "ALIAS"


class ScreeningLog(Base):
    __tablename__ = "screening_log"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    queried_name: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[MatchResult] = mapped_column(
        PgENUM("POTENTIAL_MATCH", "NO_MATCH", name="matchresult", create_type=False),
        nullable=False,
    )
    # Score of the top hit (0.0 when there is no hit)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    # Top hit only; kept for backward compatibility. Nulled by re-sync, so it is
    # NOT the evidence of record — see ScreeningHit (ADR 0006).
    matched_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sanction_entry.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    screened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)

    # ADR 0006 — what produced this result. NULL on rows created before v2.
    best_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    engine_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    threshold_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    list_sync_ids: Mapped[list[uuid.UUID] | None] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=True
    )
    # Who was screened, for carrying review decisions over to rescreens
    # (ADR 0006). subject_key is NULL when there is no stable record id.
    subject_key: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    subject_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set when the screening was one row of a batch (ADR 0005)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("screening_batch.id", name="screening_log_batch_id_fkey"),
        nullable=True,
        index=True,
    )

    # lazy="raise": async code must load hits explicitly (selectinload)
    hits: Mapped[list["ScreeningHit"]] = relationship(
        order_by="ScreeningHit.rank", lazy="raise", viewonly=True
    )


class ScreeningHit(Base):
    """
    One potential match of a screening, with a snapshot of the list entry.

    The snapshot columns are copied at screening time so the evidence survives
    re-syncs, which replace every sanction_entry row (ADR 0006).
    """

    __tablename__ = "screening_hit"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    screening_log_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("screening_log.id"),
        nullable=False,
        index=True,
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    matched_name: Mapped[str] = mapped_column(Text, nullable=False)
    matched_name_kind: Mapped[str] = mapped_column(Text, nullable=False)

    # Snapshot of the list entry
    source_list: Mapped[str] = mapped_column(Text, nullable=False)
    list_external_id: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    primary_name: Mapped[str] = mapped_column(Text, nullable=False)
    list_sync_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("list_sync.id"), nullable=True
    )
    entry_content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Public list reference and secondary identifiers as listed (ADR 0008)
    list_reference_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    list_details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Latest decision on an equivalent earlier hit, linked at screening time
    # (ADR 0006). use_alter: hit_decision also references screening_hit.
    prior_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "hit_decision.id",
            name="screening_hit_prior_decision_id_fkey",
            use_alter=True,
        ),
        nullable=True,
    )
    # Live link while the entry still exists; nulled by re-sync
    sanction_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sanction_entry.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    __table_args__ = (UniqueConstraint("screening_log_id", "rank"),)
