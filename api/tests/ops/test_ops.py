"""Request IDs, JSON logs and readiness."""

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.ingestion.models import ListSync
from src.main import app
from src.ops import JsonFormatter, request_id


async def test_every_response_carries_a_request_id(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert len(response.headers["x-request-id"]) == 32


async def test_a_sane_caller_id_is_kept_and_a_hostile_one_replaced(
    client: AsyncClient,
) -> None:
    kept = await client.get("/health", headers={"X-Request-ID": "proxy-42.a"})
    assert kept.headers["x-request-id"] == "proxy-42.a"
    replaced = await client.get("/health", headers={"X-Request-ID": "a\nb" * 40})
    assert replaced.headers["x-request-id"] != "a\nb" * 40


async def test_request_log_has_id_and_no_query_string(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="padrom.access")
    await client.get("/health?name=Ion+Popescu", headers={"X-Request-ID": "r1"})
    [record] = [r for r in caplog.records if r.name == "padrom.access"]
    assert record.getMessage() == "GET /health 200"
    assert record.__dict__["path"] == "/health"
    assert "Popescu" not in record.getMessage()


def test_json_formatter_writes_one_object_with_extras() -> None:
    token = request_id.set("abc")
    try:
        record = logging.makeLogRecord(
            {"name": "x", "levelname": "INFO", "msg": "hello %s", "args": ("you",),
             "status": 200, "request_id": "abc"}
        )  # fmt: skip
        entry = json.loads(JsonFormatter().format(record))
    finally:
        request_id.reset(token)
    assert entry["message"] == "hello you"
    assert entry["status"] == 200
    assert entry["request_id"] == "abc"
    assert entry["time"].endswith("+00:00")


@pytest.fixture
def no_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test client does not run the app lifespan, so no worker starts."""
    from src.config import settings

    monkeypatch.setattr(settings, "batch_worker_enabled", False)


async def _sync(session: AsyncSession, source: str, age: timedelta) -> None:
    session.add(
        ListSync(
            source_list=source,
            entry_count=1,
            content_sha256=hashlib.sha256(source.encode()).hexdigest(),
            synced_at=datetime.now(UTC) - age,
        )
    )
    await session.flush()


async def test_ready_with_fresh_lists(
    client: AsyncClient, db_session: AsyncSession, no_worker: None
) -> None:
    await _sync(db_session, "EU", timedelta(hours=2))
    await _sync(db_session, "UN", timedelta(hours=2))
    response = await client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"] == "ok"
    assert set(body["checks"]["lists"]) == {"EU", "UN"}


async def test_stale_or_missing_lists_are_degraded_not_down(
    client: AsyncClient, db_session: AsyncSession, no_worker: None
) -> None:
    empty = await client.get("/health/ready")
    assert (empty.status_code, empty.json()["status"]) == (200, "degraded")
    await _sync(db_session, "EU", timedelta(days=30))
    stale = await client.get("/health/ready")
    assert stale.json()["checks"]["lists"]["EU"]["stale"] is True
    assert stale.json()["status"] == "degraded"


async def test_a_stopped_worker_is_not_ready(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.config import settings

    async def nothing() -> None:
        return None

    done = asyncio.create_task(nothing())
    await done
    monkeypatch.setattr(settings, "batch_worker_enabled", True)
    monkeypatch.setattr(app.state, "worker", done, raising=False)
    response = await client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["worker"] == "stopped"
