"""
Batch screening tables (ADR 0005).

Status columns are Text validated by StrEnums (not Postgres enums) so that Alembic
autogenerate keeps working when values are added.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.base import Base


class BatchStatus(StrEnum):
    UPLOADED = "UPLOADED"  # parsed and staged, waiting for a column mapping
    QUEUED = "QUEUED"  # mapping confirmed, waiting for the worker
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ReviewFilter(StrEnum):
    """Row filters on the results page (ADR 0006)."""

    NEEDS_REVIEW = "needs_review"  # a hit is open or needs more information
    PREVIOUSLY_CLEARED = "previously_cleared"  # a hit carries an earlier clearance
    TRUE_MATCH = "true_match"  # a hit was confirmed
    RESOLVED = "resolved"  # has hits, none needing review


class RowStatus(StrEnum):
    PENDING = "PENDING"
    SCREENED = "SCREENED"
    SKIPPED = "SKIPPED"  # e.g. blank row, no name in the mapped columns
    ERROR = "ERROR"


class ScreeningBatch(Base):
    __tablename__ = "screening_batch"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    status: Mapped[str] = mapped_column(Text, index=True)

    # The uploaded file. Its bytes are never stored, only this evidence.
    filename: Mapped[str] = mapped_column(Text)
    file_sha256: Mapped[str] = mapped_column(String(64))
    file_size_bytes: Mapped[int] = mapped_column(Integer)
    sheet_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    sheet_names: Mapped[list[str]] = mapped_column(ARRAY(Text))
    header_row: Mapped[int] = mapped_column(Integer)
    headers: Mapped[list[str]] = mapped_column(JSONB)
    # SHA-256 of the normalised headers: lets a re-upload of the same export
    # reuse the previous mapping.
    header_signature: Mapped[str] = mapped_column(String(64), index=True)
    column_mapping: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Header-based suggestion when the batch started; tells a deliberately
    # unmapped column from one the suggester did not recognise (ADR 0005)
    suggested_mapping: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )

    # Reconciliation: total_rows = screened + skipped + error (+ pending)
    total_rows: Mapped[int] = mapped_column(Integer)
    screened_count: Mapped[int] = mapped_column(Integer, server_default="0")
    skipped_count: Mapped[int] = mapped_column(Integer, server_default="0")
    error_count: Mapped[int] = mapped_column(Integer, server_default="0")
    hit_row_count: Mapped[int] = mapped_column(Integer, server_default="0")
    hit_count: Mapped[int] = mapped_column(Integer, server_default="0")

    # What the batch was screened with (set when the worker starts it)
    list_sync_ids: Mapped[list[uuid.UUID] | None] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=True
    )
    engine_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    threshold_used: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class BatchRow(Base):
    __tablename__ = "batch_row"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("screening_batch.id", ondelete="CASCADE"),
    )
    # Row number as shown in the source file (Excel/CSV line number)
    row_number: Mapped[int] = mapped_column(Integer)
    # Before screening: every cell as text (list). After screening: empty; the
    # mapped fields live on the row's subjects (data minimisation, ADR 0009).
    cells: Mapped[Any] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text)
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("batch_id", "row_number"),
        # The worker fetches the next PENDING rows of a batch in row order
        Index("ix_batch_row_batch_status_row", "batch_id", "status", "row_number"),
    )


class BatchSubject(Base):
    """One person or entity found in a row (ADR 0009), with its own screening."""

    __tablename__ = "batch_subject"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("screening_batch.id", ondelete="CASCADE"),
    )
    row_number: Mapped[int] = mapped_column(Integer)
    group_index: Mapped[int] = mapped_column(Integer)
    ordinal: Mapped[int] = mapped_column(Integer)  # among the names of one cell
    # Mapped values, context, role and the original name cell
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # How the name was read: {"notes": [...], "flags": [...]}
    parse: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    status: Mapped[str] = mapped_column(Text)  # SCREENED | SKIPPED
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    screening_log_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_log.id"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("batch_id", "row_number", "group_index", "ordinal"),
        Index("ix_batch_subject_batch_status", "batch_id", "status"),
        Index("ix_batch_subject_log", "screening_log_id"),
    )
