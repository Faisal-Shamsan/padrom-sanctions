import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.base import Base


class SanctionEntry(Base):
    __tablename__ = "sanction_entry"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    source_list: Mapped[str] = mapped_column(index=True)
    external_id: Mapped[str] = mapped_column()
    entity_type: Mapped[str] = mapped_column()
    primary_name: Mapped[str] = mapped_column(Text, index=True)
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    raw_xml: Mapped[str] = mapped_column(Text)
    # SHA-256 of raw_xml: detects changes to an entry between syncs (ADR 0006)
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("source_list", "external_id"),
        Index("ix_sanction_entry_aliases_gin", "aliases", postgresql_using="gin"),
    )


class ListSync(Base):
    """One row per list per successful sync: the list version (ADR 0006)."""

    __tablename__ = "list_sync"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    source_list: Mapped[str] = mapped_column(String(10), index=True)
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    entry_count: Mapped[int] = mapped_column(Integer)
    content_sha256: Mapped[str] = mapped_column(String(64))
