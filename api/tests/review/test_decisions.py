"""Review decisions API and the append-only guarantee (ADR 0006)."""

import hashlib
import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from src.review.models import HitDecision, ReviewStatus, review_status
from src.review.service import hit_review_status_query
from src.screening.models import ScreeningHit
from tests.review.helpers import seed_entry, seed_list_sync

FP = {"decision": "FALSE_POSITIVE", "reason_code": "DIFFERENT_DOB", "decided_by": "Ana"}


@pytest_asyncio.fixture
async def hit_id(client: AsyncClient, db_session: AsyncSession) -> str:
    await seed_entry(db_session, "EU-1", "Viktor Bout")
    await seed_list_sync(db_session)
    data = (
        await client.post(
            "/v1/screen/entity", json={"external_id": "C-1", "name": "Viktor Bout"}
        )
    ).json()
    value: str = data["hits"][0]["hit_id"]
    return value


async def _decide(client: AsyncClient, hit: str, body: dict[str, Any]) -> Any:
    return await client.post(f"/v1/review/hits/{hit}/decisions", json=body)


@pytest.mark.asyncio
async def test_record_and_read_history(client: AsyncClient, hit_id: str) -> None:
    first = await _decide(
        client,
        hit_id,
        {
            "decision": "NEEDS_INFO",
            "comment": "Ask broker for DOB",
            "decided_by": "Ana",
        },
    )
    assert first.status_code == 201, first.text
    second = await _decide(client, hit_id, {**FP, "comment": "  DOB 1980 vs 1967  "})
    assert second.status_code == 201

    body = second.json()
    assert body["decision"] == "FALSE_POSITIVE"
    assert body["comment"] == "DOB 1980 vs 1967"  # trimmed
    assert body["hit_id"] == hit_id

    history = (await client.get(f"/v1/review/hits/{hit_id}/decisions")).json()
    assert [d["decision"] for d in history["items"]] == ["NEEDS_INFO", "FALSE_POSITIVE"]
    assert history["items"][0]["decided_at"] < history["items"][1]["decided_at"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"decision": "FALSE_POSITIVE", "decided_by": "Ana"}, "needs a reason"),
        (
            {"decision": "FALSE_POSITIVE", "reason_code": "OTHER", "decided_by": "Ana"},
            "Add a comment",
        ),
        ({"decision": "TRUE_MATCH", "decided_by": "Ana"}, "Add a comment"),
        (
            {"decision": "NEEDS_INFO", "comment": " ", "decided_by": "Ana"},
            "Add a comment",
        ),
        (
            {
                "decision": "TRUE_MATCH",
                "reason_code": "COMMON_NAME",
                "comment": "x",
                "decided_by": "Ana",
            },
            "false positives only",
        ),
        ({**FP, "decided_by": "   "}, "at least 1 character"),
        ({**FP, "decided_by": "x" * 201}, "200"),
        ({**FP, "decision": "MAYBE"}, "Input should be"),
    ],
)
@pytest.mark.asyncio
async def test_validation(
    client: AsyncClient, hit_id: str, body: dict[str, Any], message: str
) -> None:
    response = await _decide(client, hit_id, body)
    assert response.status_code == 422
    assert message in response.text


@pytest.mark.asyncio
async def test_unknown_hit_is_404(client: AsyncClient) -> None:
    missing = uuid.uuid4()
    assert (await _decide(client, str(missing), FP)).status_code == 404
    assert (await client.get(f"/v1/review/hits/{missing}/decisions")).status_code == 404


@pytest.mark.asyncio
async def test_decisions_cannot_be_updated_or_deleted(
    client: AsyncClient, hit_id: str, db_session: AsyncSession
) -> None:
    decision_id = uuid.UUID((await _decide(client, hit_id, FP)).json()["decision_id"])

    with pytest.raises(DBAPIError, match="append-only"):
        async with db_session.begin_nested():
            await db_session.execute(
                update(HitDecision)
                .where(HitDecision.id == decision_id)
                .values(decision="TRUE_MATCH")
            )
    with pytest.raises(DBAPIError, match="append-only"):
        async with db_session.begin_nested():
            await db_session.execute(
                delete(HitDecision).where(HitDecision.id == decision_id)
            )
    stored = await db_session.get(HitDecision, decision_id, populate_existing=True)
    assert stored is not None and stored.decision == "FALSE_POSITIVE"


@pytest.mark.parametrize(
    ("latest", "prior", "expected"),
    [
        (None, None, ReviewStatus.OPEN),
        (None, "FALSE_POSITIVE", ReviewStatus.PREVIOUSLY_CLEARED),
        (None, "TRUE_MATCH", ReviewStatus.OPEN),  # surfaced, still needs review
        (None, "NEEDS_INFO", ReviewStatus.OPEN),
        ("NEEDS_INFO", "FALSE_POSITIVE", ReviewStatus.NEEDS_INFO),
        ("TRUE_MATCH", "FALSE_POSITIVE", ReviewStatus.TRUE_MATCH),
        ("FALSE_POSITIVE", None, ReviewStatus.FALSE_POSITIVE),
    ],
)
def test_review_status_rules(
    latest: str | None, prior: str | None, expected: ReviewStatus
) -> None:
    assert review_status(latest, prior) == expected


@pytest.mark.asyncio
async def test_sql_review_status_matches_python(
    client: AsyncClient, hit_id: str, db_session: AsyncSession
) -> None:
    """The SQL used for filters and counts follows the latest decision."""

    async def sql_status() -> str:
        row = (
            await db_session.execute(
                hit_review_status_query().where(ScreeningHit.id == uuid.UUID(hit_id))
            )
        ).one()
        return str(row.review_status)

    assert await sql_status() == ReviewStatus.OPEN
    await _decide(
        client, hit_id, {"decision": "NEEDS_INFO", "comment": "?", "decided_by": "A"}
    )
    assert await sql_status() == ReviewStatus.NEEDS_INFO
    await _decide(client, hit_id, FP)
    assert await sql_status() == ReviewStatus.FALSE_POSITIVE


@pytest.mark.asyncio
async def test_python_content_hash_equals_sql_backfill(
    db_session: AsyncSession,
) -> None:
    """Ingestion (Python) and the migration backfill (SQL) must agree."""
    raw = '<entity name="Șerban Ţăranu — Ünïcode" note="&amp; €"/>'
    sql = (
        await db_session.execute(
            text("SELECT encode(sha256(convert_to(:raw, 'UTF8')), 'hex')"),
            {"raw": raw},
        )
    ).scalar_one()
    assert sql == hashlib.sha256(raw.encode("utf-8")).hexdigest()


@pytest.mark.asyncio
async def test_screen_response_has_no_prior_for_first_screening(
    client: AsyncClient, hit_id: str, db_session: AsyncSession
) -> None:
    hit = await db_session.get(ScreeningHit, uuid.UUID(hit_id))
    assert hit is not None and hit.prior_decision_id is None
    assert hit.entry_content_hash is not None
    rows = (await db_session.execute(select(HitDecision))).scalars().all()
    assert rows == []
