import hashlib
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ingestion.details import EntryDetails, eu_details, un_details
from src.ingestion.models import ListSync, SanctionEntry
from src.ingestion.schemas import (
    ListStatus,
    ListSyncResult,
    StatusResponse,
    SyncResponse,
)

EU_URL = (
    "https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/"
    "content?token=dG9rZW4tMjAxNw"
)
UN_URL = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"


class EmptyListError(Exception):
    """A feed parsed to zero entries; replacing the list would wipe it."""


@dataclass
class _ParsedEntry:
    source_list: str
    external_id: str
    entity_type: str
    primary_name: str
    aliases: list[str] = field(default_factory=list)
    raw_xml: str = ""
    reference_number: str | None = None  # public list reference (ADR 0008)
    details: EntryDetails | None = None


# UN alias qualities kept for matching. The feed uses "Good", "a.k.a." and
# "f.k.a."; "Low" marks weak aliases, which are not screened (ADR 0004).
UN_ALIAS_QUALITIES = frozenset({"good", "a.k.a.", "f.k.a."})


def _un_aliases(element: ET.Element, tag: str) -> list[str]:
    aliases: list[str] = []
    for alias_el in element.iter(tag):
        quality = alias_el.findtext("QUALITY", "").strip().lower()
        alias_name = alias_el.findtext("ALIAS_NAME", "").strip()
        if quality in UN_ALIAS_QUALITIES and alias_name:
            aliases.append(alias_name)
    return list(dict.fromkeys(aliases))


def _ns_tag(tag: str, ns: str) -> str:
    """Wrap tag with namespace prefix if namespace is non-empty."""
    return f"{{{ns}}}{tag}" if ns else tag


def _parse_eu_xml(xml_text: str) -> list[_ParsedEntry]:
    root = ET.fromstring(xml_text)
    ns = root.tag.split("}")[0].lstrip("{") if "}" in root.tag else ""

    entries: list[_ParsedEntry] = []

    for entity in root.iter(_ns_tag("sanctionEntity", ns)):
        logical_id = entity.get("logicalId", "")
        if not logical_id:
            continue

        # Real EU files use code="person" classificationCode="P"; accept both forms
        subject_type_el = entity.find(f".//{_ns_tag('subjectType', ns)}")
        codes = (
            {
                subject_type_el.get("code", "").lower(),
                subject_type_el.get("classificationCode", "").lower(),
            }
            if subject_type_el is not None
            else set()
        )
        entity_type = "PERSON" if codes & {"p", "person"} else "ENTITY"

        # ADR 0004: keep every name — all of them are matched. Most EU names are
        # strong="true" in many languages; the primary (the label reviewers see)
        # is the first strong English name, else the first strong name with no
        # language, else the first strong name, else the first name.
        names: list[str] = []
        strong_by_lang: dict[str, str] = {}
        first_strong: str | None = None

        for name_alias in entity.iter(_ns_tag("nameAlias", ns)):
            whole_name = name_alias.get("wholeName", "").strip()
            parts = [
                name_alias.get(attr, "").strip()
                for attr in ("firstName", "middleName", "lastName")
            ]
            name = whole_name or " ".join(p for p in parts if p)
            if not name:
                continue

            if name_alias.get("strong") == "true":
                first_strong = first_strong or name
                lang = name_alias.get("nameLanguage", "").strip().upper()
                strong_by_lang.setdefault(lang, name)
            names.append(name)

        if not names:
            continue
        primary_name = (
            strong_by_lang.get("EN")
            or strong_by_lang.get("")
            or first_strong
            or names[0]
        )

        # De-duplicate (order preserved) and exclude the primary name itself
        aliases = [n for n in dict.fromkeys(names) if n != primary_name]

        raw_xml = ET.tostring(entity, encoding="unicode")
        reference, details = eu_details(entity, ns)
        entries.append(
            _ParsedEntry(
                source_list="EU",
                external_id=logical_id,
                entity_type=entity_type,
                primary_name=primary_name,
                aliases=aliases,
                raw_xml=raw_xml,
                reference_number=reference,
                details=details,
            )
        )

    return entries


def _parse_un_xml(xml_text: str) -> list[_ParsedEntry]:
    root = ET.fromstring(xml_text)
    entries: list[_ParsedEntry] = []

    for individual in root.iter("INDIVIDUAL"):
        dataid = individual.findtext("DATAID", "").strip()
        if not dataid:
            continue

        parts = [
            individual.findtext("FIRST_NAME", "").strip(),
            individual.findtext("SECOND_NAME", "").strip(),
            individual.findtext("THIRD_NAME", "").strip(),
            individual.findtext("FOURTH_NAME", "").strip(),
        ]
        primary_name = " ".join(p for p in parts if p)
        if not primary_name:
            continue

        aliases = _un_aliases(individual, "INDIVIDUAL_ALIAS")

        raw_xml = ET.tostring(individual, encoding="unicode")
        reference, details = un_details(individual)
        entries.append(
            _ParsedEntry(
                source_list="UN",
                external_id=dataid,
                entity_type="PERSON",
                primary_name=primary_name,
                aliases=aliases,
                raw_xml=raw_xml,
                reference_number=reference,
                details=details,
            )
        )

    for entity_el in root.iter("ENTITY"):
        dataid = entity_el.findtext("DATAID", "").strip()
        if not dataid:
            continue

        primary_name = entity_el.findtext("FIRST_NAME", "").strip()
        if not primary_name:
            continue

        aliases = _un_aliases(entity_el, "ENTITY_ALIAS")

        raw_xml = ET.tostring(entity_el, encoding="unicode")
        reference, details = un_details(entity_el)
        entries.append(
            _ParsedEntry(
                source_list="UN",
                external_id=dataid,
                entity_type="ENTITY",
                primary_name=primary_name,
                aliases=aliases,
                raw_xml=raw_xml,
                reference_number=reference,
                details=details,
            )
        )

    return entries


async def _download(url: str) -> str:
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.text


async def _sync_one_list(
    session: AsyncSession,
    source_list: str,
    url: str,
    parser: Callable[[str], list[_ParsedEntry]],
) -> ListSyncResult:
    t0 = time.monotonic()
    xml_text = await _download(url)
    parsed = parser(xml_text)
    if not parsed:
        # Never replace a list with nothing: every screening would then return
        # NO_MATCH. A zero-entry feed means a format change or a bad download.
        raise EmptyListError(f"{source_list} feed parsed to zero entries")

    await session.execute(
        delete(SanctionEntry).where(SanctionEntry.source_list == source_list)
    )

    session.add_all(
        [
            SanctionEntry(
                source_list=entry.source_list,
                external_id=entry.external_id,
                entity_type=entry.entity_type,
                primary_name=entry.primary_name,
                aliases=entry.aliases,
                raw_xml=entry.raw_xml,
                content_sha256=hashlib.sha256(
                    entry.raw_xml.encode("utf-8")
                ).hexdigest(),
                reference_number=entry.reference_number,
                details=dict(entry.details) if entry.details else None,
            )
            for entry in parsed
        ]
    )
    # ADR 0006: record the list version this sync produced
    list_sync = ListSync(
        source_list=source_list,
        entry_count=len(parsed),
        content_sha256=hashlib.sha256(xml_text.encode("utf-8")).hexdigest(),
    )
    session.add(list_sync)
    await session.flush()

    duration = time.monotonic() - t0
    return ListSyncResult(
        source_list=source_list,
        inserted=len(parsed),
        duration_seconds=round(duration, 3),
        list_sync_id=list_sync.id,
    )


async def run_full_sync(session: AsyncSession) -> SyncResponse:
    eu_result = await _sync_one_list(session, "EU", EU_URL, _parse_eu_xml)
    un_result = await _sync_one_list(session, "UN", UN_URL, _parse_un_xml)
    await session.commit()

    results = [eu_result, un_result]
    return SyncResponse(
        results=results,
        total_inserted=sum(r.inserted for r in results),
    )


async def get_status(session: AsyncSession) -> StatusResponse:
    stmt = select(
        SanctionEntry.source_list,
        func.count().label("entry_count"),
        func.max(SanctionEntry.synced_at).label("last_synced_at"),
    ).group_by(SanctionEntry.source_list)

    result = await session.execute(stmt)
    rows = result.all()

    lists = [
        ListStatus(
            source_list=row.source_list,
            entry_count=row.entry_count,
            last_synced_at=row.last_synced_at,
        )
        for row in rows
    ]
    return StatusResponse(lists=lists)
