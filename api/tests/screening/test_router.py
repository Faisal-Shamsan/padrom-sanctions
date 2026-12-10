"""Integration tests for POST /v1/screen/entity."""

import uuid

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ingestion.models import ListSync, SanctionEntry
from src.screening.matcher import ENGINE_VERSION
from src.screening.models import MatchResult, ScreeningHit, ScreeningLog


@pytest_asyncio.fixture
async def sanctioned_entry(db_session: AsyncSession) -> SanctionEntry:
    """Seed a single SanctionEntry for matching tests."""
    entry = SanctionEntry(
        source_list="EU",
        external_id="EU-TEST-001",
        entity_type="PERSON",
        primary_name="Viktor Bout",
        aliases=["Victor Bout", "Viktor Anatolyevich Bout"],
        raw_xml="<test/>",
    )
    db_session.add(entry)
    await db_session.flush()
    return entry


@pytest.mark.asyncio
async def test_screen_matching_name_returns_potential_match(
    client: AsyncClient,
    sanctioned_entry: SanctionEntry,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/v1/screen/entity",
        json={"external_id": "CPTY-001", "name": "Viktor Bout"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["result"] == MatchResult.POTENTIAL_MATCH.value
    assert data["score"] == 1.0
    assert data["matched_entry"] is not None
    assert data["matched_entry"]["entry_id"] == str(sanctioned_entry.id)
    assert data["external_id"] == "CPTY-001"
    assert data["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_screen_unrelated_name_returns_no_match(
    client: AsyncClient,
    sanctioned_entry: SanctionEntry,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/v1/screen/entity",
        json={"external_id": "CPTY-002", "name": "John Smith"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["result"] == MatchResult.NO_MATCH.value
    assert data["matched_entry"] is None
    assert data["score"] == 0.0


@pytest.mark.asyncio
async def test_potential_match_persists_screening_log(
    client: AsyncClient,
    sanctioned_entry: SanctionEntry,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/v1/screen/entity",
        json={"external_id": "CPTY-003", "name": "Viktor Bout"},
    )
    assert response.status_code == 200
    screening_id = uuid.UUID(response.json()["screening_id"])

    log = await db_session.get(ScreeningLog, screening_id)
    assert log is not None
    assert log.result == MatchResult.POTENTIAL_MATCH
    assert log.queried_name == "Viktor Bout"
    assert log.matched_entry_id == sanctioned_entry.id
    assert log.score == 1.0


@pytest.mark.asyncio
async def test_no_match_persists_screening_log(
    client: AsyncClient,
    sanctioned_entry: SanctionEntry,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/v1/screen/entity",
        json={"external_id": "CPTY-004", "name": "John Smith"},
    )
    assert response.status_code == 200
    screening_id = uuid.UUID(response.json()["screening_id"])

    log = await db_session.get(ScreeningLog, screening_id)
    assert log is not None
    assert log.result == MatchResult.NO_MATCH
    assert log.matched_entry_id is None
    assert log.score == 0.0


@pytest.mark.asyncio
async def test_screen_alias_match(
    client: AsyncClient,
    sanctioned_entry: SanctionEntry,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/v1/screen/entity",
        json={"external_id": "CPTY-005", "name": "Victor Bout"},
    )
    assert response.status_code == 200
    data = response.json()
    # Alias exact match → POTENTIAL_MATCH with score 1.0
    assert data["result"] == MatchResult.POTENTIAL_MATCH.value
    assert data["score"] == 1.0


# ---------------------------------------------------------------------------
# Matching engine v2 + audit evidence (ADR 0004, ADR 0006)
# ---------------------------------------------------------------------------


async def _seed(
    session: AsyncSession, external_id: str, primary: str, aliases: list[str]
) -> SanctionEntry:
    entry = SanctionEntry(
        source_list="EU",
        external_id=external_id,
        entity_type="PERSON",
        primary_name=primary,
        aliases=aliases,
        raw_xml="<test/>",
    )
    session.add(entry)
    await session.flush()
    return entry


@pytest.mark.asyncio
async def test_returns_and_persists_every_hit_with_snapshot(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await _seed(db_session, "EU-A", "Viktor Bout", [])
    await _seed(db_session, "EU-B", "Viktor Baut", [])
    await _seed(db_session, "EU-C", "John Smith", [])

    data = (
        await client.post(
            "/v1/screen/entity", json={"external_id": "C-1", "name": "Viktor Bout"}
        )
    ).json()

    assert [h["external_id"] for h in data["hits"]] == ["EU-A", "EU-B"]
    assert data["matched_entry"] == data["hits"][0]

    hits = (
        (
            await db_session.execute(
                select(ScreeningHit)
                .where(ScreeningHit.screening_log_id == uuid.UUID(data["screening_id"]))
                .order_by(ScreeningHit.rank)
            )
        )
        .scalars()
        .all()
    )
    assert [(h.rank, h.list_external_id) for h in hits] == [(1, "EU-A"), (2, "EU-B")]
    assert hits[0].score == 1.0
    assert hits[0].matched_name_kind == "PRIMARY"


@pytest.mark.asyncio
async def test_alias_only_match_is_found(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    # Primary name in another script: the old SQL pre-filter on primary_name
    # could never reach this entry from a Latin-script query.
    await _seed(db_session, "EU-CYR", "Виктор Бут", ["Viktor Bout"])

    data = (
        await client.post(
            "/v1/screen/entity", json={"external_id": "C-2", "name": "Viktor Bout"}
        )
    ).json()

    assert data["result"] == MatchResult.POTENTIAL_MATCH.value
    assert data["hits"][0]["matched_name"] == "Viktor Bout"
    assert data["hits"][0]["matched_name_kind"] == "ALIAS"


@pytest.mark.asyncio
async def test_no_match_records_best_score_and_engine_metadata(
    client: AsyncClient, sanctioned_entry: SanctionEntry, db_session: AsyncSession
) -> None:
    data = (
        await client.post(
            "/v1/screen/entity", json={"external_id": "C-3", "name": "Viktor Smith"}
        )
    ).json()

    assert data["result"] == MatchResult.NO_MATCH.value
    assert data["score"] == 0.0
    assert 0.0 < data["best_score"] < 0.85

    log = await db_session.get(ScreeningLog, uuid.UUID(data["screening_id"]))
    assert log is not None
    assert log.best_score == data["best_score"]
    assert log.engine_version == ENGINE_VERSION
    assert log.threshold_used == 0.85


@pytest.mark.asyncio
async def test_hit_evidence_survives_resync(
    client: AsyncClient, sanctioned_entry: SanctionEntry, db_session: AsyncSession
) -> None:
    data = (
        await client.post(
            "/v1/screen/entity", json={"external_id": "C-4", "name": "Viktor Bout"}
        )
    ).json()

    # A re-sync deletes and re-inserts every entry
    await db_session.execute(delete(SanctionEntry))
    await db_session.flush()
    db_session.expire_all()

    hit = (
        await db_session.execute(
            select(ScreeningHit).where(
                ScreeningHit.screening_log_id == uuid.UUID(data["screening_id"])
            )
        )
    ).scalar_one()
    assert hit.sanction_entry_id is None  # live link gone
    assert hit.list_external_id == "EU-TEST-001"  # evidence kept
    assert hit.primary_name == "Viktor Bout"
    assert hit.source_list == "EU"


@pytest.mark.asyncio
async def test_index_is_rebuilt_after_a_new_list_version(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    first = await _seed(db_session, "EU-OLD", "Viktor Bout", [])
    sync_1 = ListSync(source_list="EU", entry_count=1, content_sha256="a" * 64)
    db_session.add(sync_1)
    await db_session.flush()

    data = (
        await client.post(
            "/v1/screen/entity", json={"external_id": "C-5", "name": "Viktor Bout"}
        )
    ).json()
    assert data["hits"][0]["external_id"] == "EU-OLD"
    log = await db_session.get(ScreeningLog, uuid.UUID(data["screening_id"]))
    assert log is not None
    assert log.list_sync_ids == [sync_1.id]

    # Simulate a sync: replace the list and record a new version
    await db_session.delete(first)
    await _seed(db_session, "EU-NEW", "Viktor Bout", [])
    db_session.add(ListSync(source_list="EU", entry_count=1, content_sha256="b" * 64))
    await db_session.flush()

    data = (
        await client.post(
            "/v1/screen/entity", json={"external_id": "C-6", "name": "Viktor Bout"}
        )
    ).json()
    assert [h["external_id"] for h in data["hits"]] == ["EU-NEW"]


# ---------------------------------------------------------------------------
# Secondary identifiers and evidence (ADR 0008)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_hit_carries_list_details_and_evidence(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    db_session.add(
        SanctionEntry(
            source_list="EU",
            external_id="616",
            entity_type="PERSON",
            primary_name="Akhter Mohmad",
            aliases=[],
            raw_xml="<test/>",
            reference_number="EU.320.35",
            details={
                "birth_dates": [
                    {
                        "date": None,
                        "year": 1963,
                        "month": None,
                        "year_from": None,
                        "year_to": None,
                        "circa": True,
                    },
                ],
                "nationalities": ["AF"],
                "countries": ["PK"],
            },  # fmt: skip
        )
    )
    await db_session.flush()

    data = (
        await client.post(
            "/v1/screen/entity",
            json={
                "external_id": "C-1",
                "name": "Akhter Mohmad",
                "date_of_birth": "17.05.1980",
                "country": "România",
                "entity_type": "PERSON",
            },
        )
    ).json()
    hit = data["hits"][0]
    assert hit["list_details"] == {
        "reference_number": "EU.320.35",
        "birth_dates": ["c. 1963"],
        "nationalities": ["AF"],
        "countries": ["PK"],
    }
    evidence = hit["evidence"]
    assert evidence["date_of_birth"]["result"] == "MISMATCH"
    assert evidence["date_of_birth"]["detail"] == "file 1980-05-17; list: c. 1963"
    assert evidence["country"]["result"] == "MISMATCH"
    assert evidence["entity_type"]["result"] == "MATCH"
    # Evidence informs review only: the hit is still a potential match
    assert data["result"] == MatchResult.POTENTIAL_MATCH.value

    snapshot = await db_session.get(ScreeningHit, uuid.UUID(hit["hit_id"]))
    assert snapshot is not None
    assert snapshot.list_reference_number == "EU.320.35"
    assert snapshot.list_details is not None


@pytest.mark.asyncio
async def test_optional_identifiers_are_validated(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/screen/entity",
        json={"external_id": "C-1", "name": "X", "entity_type": "COMPANY"},
    )
    assert response.status_code == 422
