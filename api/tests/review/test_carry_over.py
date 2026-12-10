"""
Decisions carry over to rescreens only when nothing changed (ADR 0006).

Same counterparty (record id + screened attributes) and same list entry with the
same content -> the earlier decision is linked. Anything else re-alerts.
"""

import hashlib
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from src.batch import worker
from src.ingestion.models import SanctionEntry
from tests.review.helpers import seed_entry, seed_list_sync

FP = {"decision": "FALSE_POSITIVE", "reason_code": "DIFFERENT_DOB", "decided_by": "Ana"}


async def _screen(client: AsyncClient, external_id: str, name: str) -> dict[str, Any]:
    response = await client.post(
        "/v1/screen/entity", json={"external_id": external_id, "name": name}
    )
    assert response.status_code == 200, response.text
    hit: dict[str, Any] = response.json()["hits"][0]
    return hit


async def _decide(client: AsyncClient, hit_id: str, body: dict[str, Any]) -> None:
    response = await client.post(f"/v1/review/hits/{hit_id}/decisions", json=body)
    assert response.status_code == 201, response.text


# ---------------------------------------------------------------------------
# Single screening
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_clearance_carries_over_to_identical_rescreen(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)

    first = await _screen(client, "C-1", "Viktor Bout")
    assert first["prior_decision"] is None
    await _decide(client, first["hit_id"], FP)

    # Formatting differences are not changes
    second = await _screen(client, " C-1 ", "VIKTOR  bout")
    assert second["hit_id"] != first["hit_id"]
    prior = second["prior_decision"]
    assert prior is not None
    assert prior["decision"] == "FALSE_POSITIVE"
    assert prior["reason_code"] == "DIFFERENT_DOB"
    assert prior["decided_by"] == "Ana"


@pytest.mark.asyncio
async def test_latest_decision_is_the_one_carried(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    first = await _screen(client, "C-1", "Viktor Bout")
    await _decide(client, first["hit_id"], FP)
    await _decide(
        client,
        first["hit_id"],
        {"decision": "TRUE_MATCH", "comment": "Same passport", "decided_by": "Bogdan"},
    )
    prior = (await _screen(client, "C-1", "Viktor Bout"))["prior_decision"]
    # A previous true match is surfaced, never hidden
    assert prior["decision"] == "TRUE_MATCH"
    assert prior["decided_by"] == "Bogdan"


@pytest.mark.parametrize(
    ("external_id", "name"),
    [
        ("C-2", "Viktor Bout"),  # a different counterparty
        ("C-1", "Viktor Bouts"),  # the counterparty's data changed
    ],
)
@pytest.mark.asyncio
async def test_re_alerts_when_counterparty_differs(
    client: AsyncClient, db_session: AsyncSession, external_id: str, name: str
) -> None:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    await _decide(client, (await _screen(client, "C-1", "Viktor Bout"))["hit_id"], FP)

    assert (await _screen(client, external_id, name))["prior_decision"] is None


@pytest.mark.asyncio
async def test_re_alerts_when_list_entry_changed(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    entry = await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    await _decide(client, (await _screen(client, "C-1", "Viktor Bout"))["hit_id"], FP)

    # A re-sync where the EU amended this entry (e.g. added a date of birth)
    new_xml = entry.raw_xml + "<birthdate>1967-01-13</birthdate>"
    await db_session.execute(
        update(SanctionEntry)
        .where(SanctionEntry.id == entry.id)
        .values(
            raw_xml=new_xml,
            content_sha256=hashlib.sha256(new_xml.encode()).hexdigest(),
        )
    )
    await seed_list_sync(db_session)

    assert (await _screen(client, "C-1", "Viktor Bout"))["prior_decision"] is None


@pytest.mark.asyncio
async def test_clearance_is_per_list_entry(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    await _decide(client, (await _screen(client, "C-1", "Viktor Bout"))["hit_id"], FP)

    # A new list entry with the same name is never suppressed
    await seed_entry(db_session, "EU-2", "Viktor Bout")
    await seed_list_sync(db_session)
    response = await client.post(
        "/v1/screen/entity", json={"external_id": "C-1", "name": "Viktor Bout"}
    )
    priors = {h["external_id"]: h["prior_decision"] for h in response.json()["hits"]}
    assert priors["EU-1"] is not None
    assert priors["EU-2"] is None


# ---------------------------------------------------------------------------
# Batch rescreening
# ---------------------------------------------------------------------------

CSV = (
    "Cod client;Nume complet;Data nasterii\n"
    "C-1;Viktor Bout;1980-01-01\n"
    "C-5;Viktor Bout;1980-01-01\n"
    "C-9;Ion Popescu;1975-03-04\n"
)
WITH_ID = {"record_id": 0, "full_name": 1, "date_of_birth": 2}


async def _run_batch(
    client: AsyncClient,
    session: AsyncSession,
    csv: str = CSV,
    mapping: dict[str, int] = WITH_ID,
) -> str:
    upload = await client.post(
        "/v1/batch", files={"file": ("portfolio.csv", csv.encode(), "text/csv")}
    )
    assert upload.status_code == 201, upload.text
    batch_id: str = upload.json()["batch_id"]
    started = await client.post(
        f"/v1/batch/{batch_id}/start", json={"mapping": mapping}
    )
    assert started.status_code == 200, started.text
    claimed = await worker.claim_next_batch(session)
    assert str(claimed) == batch_id
    await worker.process_batch(session, uuid.UUID(batch_id))
    return batch_id


async def _hits(
    client: AsyncClient, batch_id: str, **params: str
) -> dict[str, dict[str, Any]]:
    """record_id -> first hit, for the rows the filter returns."""
    response = await client.get(
        f"/v1/batch/{batch_id}/rows", params={"only_hits": "true", **params}
    )
    assert response.status_code == 200, response.text
    return {
        row["fields"]["record_id"]: row["hits"][0] for row in response.json()["items"]
    }


@pytest.mark.asyncio
async def test_batch_rescreen_labels_previously_cleared(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)

    first = await _run_batch(client, db_session)
    hits = await _hits(client, first)
    assert set(hits) == {"C-1", "C-5"}
    assert {h["review_status"] for h in hits.values()} == {"OPEN"}
    await _decide(client, hits["C-1"]["hit_id"], FP)

    after = (await client.get(f"/v1/batch/{first}")).json()["review"]
    assert after["false_positive"] == 1
    assert after["open"] == 1
    assert after["needs_review"] == 1
    assert after["rows_needing_review"] == 1
    decided = (await _hits(client, first))["C-1"]
    assert decided["review_status"] == "FALSE_POSITIVE"
    assert decided["latest_decision"]["decided_by"] == "Ana"

    # Next month's re-upload of the same portfolio
    second = await _run_batch(client, db_session)
    hits = await _hits(client, second)
    assert hits["C-1"]["review_status"] == "PREVIOUSLY_CLEARED"
    assert hits["C-1"]["prior_decision"]["decision"] == "FALSE_POSITIVE"
    assert hits["C-1"]["latest_decision"] is None
    assert hits["C-5"]["review_status"] == "OPEN"  # same name, other client

    review = (await client.get(f"/v1/batch/{second}")).json()["review"]
    assert review["previously_cleared"] == 1
    assert review["needs_review"] == 1

    assert set(await _hits(client, second, review="needs_review")) == {"C-5"}
    assert set(await _hits(client, second, review="previously_cleared")) == {"C-1"}
    assert set(await _hits(client, second, review="resolved")) == {"C-1"}
    assert set(await _hits(client, second, review="true_match")) == set()

    # Confirming C-5 moves it out of the review queue
    await _decide(
        client,
        hits["C-5"]["hit_id"],
        {"decision": "TRUE_MATCH", "comment": "Passport matches", "decided_by": "Ana"},
    )
    assert set(await _hits(client, second, review="true_match")) == {"C-5"}
    assert set(await _hits(client, second, review="needs_review")) == set()


@pytest.mark.asyncio
async def test_batch_re_alerts_when_row_data_changes(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    first = await _run_batch(client, db_session)
    await _decide(client, (await _hits(client, first))["C-1"]["hit_id"], FP)

    changed = CSV.replace("C-1;Viktor Bout;1980-01-01", "C-1;Viktor Bout;1967-01-13")
    second = await _run_batch(client, db_session, csv=changed)
    assert (await _hits(client, second))["C-1"]["review_status"] == "OPEN"


@pytest.mark.asyncio
async def test_batch_without_record_id_never_inherits(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    no_id = {"full_name": 1, "date_of_birth": 2}

    first = await _run_batch(client, db_session, mapping=no_id)
    rows = (
        await client.get(f"/v1/batch/{first}/rows", params={"only_hits": "true"})
    ).json()["items"]
    for row in rows:
        await _decide(client, row["hits"][0]["hit_id"], FP)

    second = await _run_batch(client, db_session, mapping=no_id)
    rows = (
        await client.get(f"/v1/batch/{second}/rows", params={"only_hits": "true"})
    ).json()["items"]
    assert rows
    assert all(row["hits"][0]["prior_decision"] is None for row in rows)


@pytest.mark.asyncio
async def test_export_includes_decisions_and_review_counts(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    import io

    from openpyxl import load_workbook

    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    first = await _run_batch(client, db_session)
    await _decide(
        client, (await _hits(client, first))["C-1"]["hit_id"], {**FP, "comment": "=1+1"}
    )
    second = await _run_batch(client, db_session)

    for batch_id, c1_status in (
        (first, "FALSE_POSITIVE"),
        (second, "PREVIOUSLY_CLEARED"),
    ):
        response = await client.get(f"/v1/batch/{batch_id}/export")
        assert response.status_code == 200
        workbook = load_workbook(io.BytesIO(response.content), read_only=True)
        rows = list(workbook["Hits"].iter_rows(values_only=True))
        header = list(rows[0])
        by_record = {
            r[header.index("Record ID")]: dict(zip(header, r, strict=True))
            for r in rows[1:]
        }
        assert by_record["C-1"]["Review status"] == c1_status
        assert by_record["C-5"]["Review status"] == "OPEN"
        summary = {r[0]: r[1] for r in workbook["Summary"].iter_rows(values_only=True)}
        assert summary["Hits needing review"] == 1
        if batch_id == first:
            c1 = by_record["C-1"]
            assert c1["Decision"] == "FALSE_POSITIVE"
            assert c1["Reason"] == "DIFFERENT_DOB"
            assert c1["Reviewer"] == "Ana"
            assert c1["Comment"] == "'=1+1"  # formula injection escaped
            assert c1["Review date (UTC)"]
            assert not c1["Prior decision (earlier screening)"]
        else:
            c1 = by_record["C-1"]
            assert not c1["Decision"]
            assert c1["Prior decision (earlier screening)"].startswith(
                "FALSE_POSITIVE (DIFFERENT_DOB) by Ana on "
            )
            assert summary["Hits previously cleared (earlier false positive)"] == 1
