"""Seed helpers shared by the review tests."""

import hashlib

from sqlalchemy.ext.asyncio import AsyncSession

from src.ingestion.models import ListSync, SanctionEntry


async def seed_entry(
    session: AsyncSession, external_id: str, name: str, raw_xml: str = "<e/>"
) -> SanctionEntry:
    """A list entry with a content hash, as ingestion writes it."""
    raw = f'<e id="{external_id}">{name}{raw_xml}</e>'
    entry = SanctionEntry(
        source_list="EU",
        external_id=external_id,
        entity_type="PERSON",
        primary_name=name,
        aliases=[],
        raw_xml=raw,
        content_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    )
    session.add(entry)
    await session.flush()
    return entry


async def seed_list_sync(session: AsyncSession) -> ListSync:
    """A new list version, which also makes the screening index rebuild."""
    sync = ListSync(source_list="EU", entry_count=1, content_sha256="0" * 64)
    session.add(sync)
    await session.flush()
    return sync
