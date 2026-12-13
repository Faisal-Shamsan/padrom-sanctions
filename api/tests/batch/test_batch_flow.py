"""Integration tests for batch screening (CSV path; .xlsx needs openpyxl)."""

import asyncio
import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.batch import worker
from src.batch.models import BatchRow, BatchStatus, ScreeningBatch
from src.config import settings
from src.ingestion.models import ListSync, SanctionEntry
from src.screening.matcher import ENGINE_VERSION
from src.screening.models import ScreeningLog

CSV = (
    "Cod client;Nume;Prenume;CNP;Observatii\n"
    "C-1;Bout;Viktor;1700101123456;internal note\n"  # surname-first file layout
    "C-2;Popescu;Ion;1800517123456;\n"
    ";;;;\n"  # blank row
    "C-4;;;1900101123456;no name\n"
    "C-5;Bout;Viktor;1700101123456;duplicate person\n"
)
MAPPING = {"record_id": 0, "last_name": 1, "first_name": 2, "national_id": 3}
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest_asyncio.fixture
async def lists(db_session: AsyncSession) -> None:
    db_session.add(
        SanctionEntry(
            source_list="EU",
            external_id="EU-BOUT",
            entity_type="PERSON",
            primary_name="Viktor BOUT",
            aliases=["Victor Bout"],
            raw_xml="<test/>",
        )
    )
    db_session.add(ListSync(source_list="EU", entry_count=1, content_sha256="0" * 64))
    await db_session.flush()


async def _upload(client: AsyncClient, csv: str = CSV, **form: str) -> dict[str, Any]:
    response = await client.post(
        "/v1/batch",
        files={"file": ("clients.csv", csv.encode(), "text/csv")},
        data={"created_by": "Test Reviewer", **form},
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def _group0(mapping: dict[str, Any]) -> dict[str, int]:
    """The column fields of a (single-group) mapping, as the flat ADR 0005 shape."""
    assert len(mapping["groups"]) == 1
    return {
        k: v
        for k, v in mapping["groups"][0].items()
        if isinstance(v, int) and not isinstance(v, bool)
    }


async def _run_worker(session: AsyncSession) -> None:
    batch_id = await worker.claim_next_batch(session)
    assert batch_id is not None
    await worker.process_batch(session, batch_id)


@pytest.mark.asyncio
async def test_upload_returns_preview_and_suggested_mapping(
    client: AsyncClient,
) -> None:
    data = await _upload(client)
    assert data["status"] == BatchStatus.UPLOADED
    assert data["total_rows"] == 5
    assert data["headers"] == ["Cod client", "Nume", "Prenume", "CNP", "Observatii"]
    assert data["preview_rows"][0][:3] == ["C-1", "Bout", "Viktor"]
    suggested = _group0(data["suggested_mapping"])
    assert suggested == MAPPING
    assert len(data["file_sha256"]) == 64
    assert data["created_by"] == "Test Reviewer"


@pytest.mark.asyncio
async def test_unsupported_file_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/batch", files={"file": ("old.xls", b"x", "application/vnd.ms-excel")}
    )
    assert response.status_code == 422
    assert "not supported" in response.json()["detail"]


@pytest.mark.asyncio
async def test_oversized_file_rejected(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "batch_max_file_mb", 0)
    response = await client.post(
        "/v1/batch", files={"file": ("a.csv", b"Name\nx\n", "text/csv")}
    )
    assert response.status_code == 413


@pytest.mark.asyncio
async def test_start_refused_without_lists(client: AsyncClient) -> None:
    batch = await _upload(client)
    response = await client.post(
        f"/v1/batch/{batch['batch_id']}/start", json={"mapping": MAPPING}
    )
    assert response.status_code == 409
    assert "No sanctions lists" in response.json()["detail"]


@pytest.mark.asyncio
async def test_start_validates_mapping(client: AsyncClient, lists: None) -> None:
    batch = await _upload(client)
    url = f"/v1/batch/{batch['batch_id']}/start"
    assert (
        await client.post(url, json={"mapping": {"first_name": 2}})
    ).status_code == 422
    out_of_range = await client.post(url, json={"mapping": {"full_name": 9}})
    assert out_of_range.status_code == 422
    assert "does not exist" in out_of_range.json()["detail"]


@pytest.mark.asyncio
async def test_full_batch_flow(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    batch = await _upload(client)
    batch_id = batch["batch_id"]
    started = await client.post(
        f"/v1/batch/{batch_id}/start", json={"mapping": MAPPING}
    )
    assert started.status_code == 200
    assert started.json()["status"] == BatchStatus.QUEUED

    # Starting twice is a conflict
    again = await client.post(f"/v1/batch/{batch_id}/start", json={"mapping": MAPPING})
    assert again.status_code == 409

    await _run_worker(db_session)

    detail = (await client.get(f"/v1/batch/{batch_id}")).json()
    assert detail["status"] == BatchStatus.COMPLETED
    assert detail["screened_count"] == 3
    assert detail["skipped_count"] == 2
    assert detail["error_count"] == 0
    assert detail["pending_count"] == 0
    assert detail["hit_row_count"] == 2
    assert detail["hit_count"] == 2
    assert detail["engine_version"] == ENGINE_VERSION
    assert detail["threshold_used"] == 0.85
    assert [v["source_list"] for v in detail["list_versions"]] == ["EU"]

    rows = (await client.get(f"/v1/batch/{batch_id}/rows?page_size=10")).json()
    by_row = {r["row_number"]: r for r in rows["items"]}
    assert by_row[2]["result"] == "POTENTIAL_MATCH"
    assert by_row[2]["hits"][0]["list_external_id"] == "EU-BOUT"
    assert by_row[3]["result"] == "NO_MATCH"
    assert by_row[4]["skip_reason"] == "Blank row"
    # A CNP but no name: accounted for, with the reason (ADR 0009)
    assert by_row[5]["skip_reason"] == (
        "The group's other columns have values but its name cell is empty"
    )
    # Only mapped columns are retained (the "Observatii" column is gone)
    assert by_row[2]["fields"] == {
        "name": "Viktor Bout",
        "record_id": "C-1",
        "national_id": "1700101123456",
        "group": "Counterparty",
        "kind": "ANY",
    }
    assert by_row[2]["original"] == "Viktor Bout"
    assert by_row[2]["context"] == {}

    hits_only = (await client.get(f"/v1/batch/{batch_id}/rows?only_hits=true")).json()
    assert [r["row_number"] for r in hits_only["items"]] == [2, 6]

    logs = (
        (
            await db_session.execute(
                select(ScreeningLog).where(ScreeningLog.batch_id == uuid.UUID(batch_id))
            )
        )
        .scalars()
        .all()
    )
    assert sorted(log.external_id for log in logs) == ["C-1", "C-2", "C-5"]


@pytest.mark.asyncio
async def test_abandoned_batch_is_resumed_without_duplicates(
    client: AsyncClient,
    lists: None,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "batch_chunk_size", 2)
    batch = await _upload(client)
    batch_id = uuid.UUID(batch["batch_id"])
    await client.post(f"/v1/batch/{batch_id}/start", json={"mapping": MAPPING})

    # First worker processes one chunk, then "dies" (stop requested)
    stop = asyncio.Event()
    claimed = await worker.claim_next_batch(db_session)
    assert claimed == batch_id
    original = worker._process_chunk

    async def chunk_then_stop(*args: Any, **kwargs: Any) -> None:
        await original(*args, **kwargs)
        stop.set()

    monkeypatch.setattr(worker, "_process_chunk", chunk_then_stop)
    await worker.process_batch(db_session, batch_id, stop)
    monkeypatch.setattr(worker, "_process_chunk", original)

    detail = (await client.get(f"/v1/batch/{batch_id}")).json()
    assert detail["status"] == BatchStatus.QUEUED  # handed back on shutdown
    assert detail["screened_count"] + detail["skipped_count"] == 2

    # A crashed worker leaves RUNNING with an old heartbeat: it is reclaimed too
    await db_session.execute(
        update(ScreeningBatch)
        .where(ScreeningBatch.id == batch_id)
        .values(
            status=BatchStatus.RUNNING,
            heartbeat_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    await _run_worker(db_session)

    detail = (await client.get(f"/v1/batch/{batch_id}")).json()
    assert detail["status"] == BatchStatus.COMPLETED
    assert detail["screened_count"] == 3
    assert detail["skipped_count"] == 2
    log_count = (
        await db_session.execute(
            select(func.count())
            .select_from(ScreeningLog)
            .where(ScreeningLog.batch_id == batch_id)
        )
    ).scalar_one()
    assert log_count == 3


@pytest.mark.asyncio
async def test_sync_during_a_run_does_not_change_its_list_versions(
    client: AsyncClient,
    lists: None,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The index is fixed for a run: a sync between chunks is not picked up (F8)."""
    monkeypatch.setattr(settings, "batch_chunk_size", 1)
    original_ids = set((await db_session.execute(select(ListSync.id))).scalars().all())
    batch = await _upload(client)
    batch_id = uuid.UUID(batch["batch_id"])
    await client.post(f"/v1/batch/{batch_id}/start", json={"mapping": MAPPING})

    original = worker._process_chunk
    synced = False

    async def sync_after_first_chunk(*args: Any, **kwargs: Any) -> None:
        nonlocal synced
        await original(*args, **kwargs)
        if not synced:  # a list sync lands while the batch is running
            synced = True
            db_session.add(
                ListSync(source_list="EU", entry_count=1, content_sha256="1" * 64)
            )
            await db_session.flush()

    monkeypatch.setattr(worker, "_process_chunk", sync_after_first_chunk)
    await _run_worker(db_session)

    detail = (await client.get(f"/v1/batch/{batch_id}")).json()
    assert detail["status"] == BatchStatus.COMPLETED
    assert {v["list_sync_id"] for v in detail["list_versions"]} == {
        str(i) for i in original_ids
    }
    logs = (
        (
            await db_session.execute(
                select(ScreeningLog).where(ScreeningLog.batch_id == batch_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 3
    assert all(set(log.list_sync_ids or []) == original_ids for log in logs)


@pytest.mark.asyncio
async def test_running_batch_with_fresh_heartbeat_is_not_claimed(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    batch = await _upload(client)
    await client.post(f"/v1/batch/{batch['batch_id']}/start", json={"mapping": MAPPING})
    assert await worker.claim_next_batch(db_session) is not None
    assert await worker.claim_next_batch(db_session) is None


@pytest.mark.asyncio
async def test_same_layout_reuses_previous_mapping(
    client: AsyncClient, lists: None
) -> None:
    custom = {"full_name": 1, "record_id": 0}  # deliberately not the suggestion
    first = await _upload(client)
    await client.post(f"/v1/batch/{first['batch_id']}/start", json={"mapping": custom})

    second = await _upload(client)
    suggested = _group0(second["suggested_mapping"])
    assert suggested == custom
    assert second["mapping_reused_from"] == first["batch_id"]


@pytest.mark.asyncio
async def test_batch_hits_show_evidence_from_the_row(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    await db_session.execute(
        update(SanctionEntry)
        .where(SanctionEntry.external_id == "EU-BOUT")
        .values(
            reference_number="EU.1.23",
            details={
                "birth_dates": [{"date": "1967-01-13", "year": 1967, "month": 1,
                                 "year_from": None, "year_to": None,
                                 "circa": False}],
                "nationalities": ["RU"],
                "countries": [],
            },
        )
    )  # fmt: skip
    batch = await _upload(client)
    await client.post(f"/v1/batch/{batch['batch_id']}/start", json={"mapping": MAPPING})
    await _run_worker(db_session)

    rows = (
        await client.get(
            f"/v1/batch/{batch['batch_id']}/rows", params={"only_hits": "true"}
        )
    ).json()["items"]
    hit = rows[0]["hits"][0]
    assert hit["list_details"]["reference_number"] == "EU.1.23"
    # The file has no DOB column, but the CNP 1700101123456 is not valid -> unknown
    assert hit["evidence"]["date_of_birth"]["result"] == "UNKNOWN"
    assert hit["evidence"]["country"]["result"] == "UNKNOWN"


@pytest.mark.asyncio
async def test_deliberately_unmapped_column_is_not_re_proposed(
    client: AsyncClient, lists: None
) -> None:
    # The suggestion proposed the CNP column; the user removed it on purpose
    without_cnp = {k: v for k, v in MAPPING.items() if k != "national_id"}
    first = await _upload(client)
    await client.post(
        f"/v1/batch/{first['batch_id']}/start", json={"mapping": without_cnp}
    )
    second = await _upload(client)
    suggested = _group0(second["suggested_mapping"])
    assert suggested == without_cnp
    assert second["mapping_additions"] == []


@pytest.mark.asyncio
async def test_newly_recognised_column_is_added_to_reused_mapping(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    without_cnp = {k: v for k, v in MAPPING.items() if k != "national_id"}
    first = await _upload(client)
    await client.post(
        f"/v1/batch/{first['batch_id']}/start", json={"mapping": without_cnp}
    )
    # As if the batch had started before the CNP header was recognised
    await db_session.execute(
        update(ScreeningBatch)
        .where(ScreeningBatch.id == uuid.UUID(first["batch_id"]))
        .values(suggested_mapping={**MAPPING, "national_id": None})
    )

    second = await _upload(client)
    suggested = _group0(second["suggested_mapping"])
    assert suggested == MAPPING
    assert second["mapping_additions"] == ["national_id"]


@pytest.mark.asyncio
async def test_export_refused_until_finished(client: AsyncClient) -> None:
    batch = await _upload(client)
    response = await client.get(f"/v1/batch/{batch['batch_id']}/export")
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_unstarted_uploads_are_purged(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    batch = await _upload(client)
    batch_id = uuid.UUID(batch["batch_id"])
    await db_session.execute(
        update(ScreeningBatch)
        .where(ScreeningBatch.id == batch_id)
        .values(created_at=datetime.now(UTC) - timedelta(days=2))
    )
    await worker.purge_unstarted(db_session)
    assert await db_session.get(ScreeningBatch, batch_id) is None
    remaining = (
        await db_session.execute(
            select(func.count())
            .select_from(BatchRow)
            .where(BatchRow.batch_id == batch_id)
        )
    ).scalar_one()
    assert remaining == 0


@pytest.mark.asyncio
async def test_xlsx_upload_and_excel_export(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    from openpyxl import Workbook, load_workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Cod client", "Denumire", "Tip persoana"])
    ws.append(["C-1", "Viktor Bout", "PF"])
    ws.append(["C-2", None, "PJ"])
    # Text that looks like a formula (typed as text / imported from CSV)
    ws["B3"].value = '=HYPERLINK("http://evil","x")'
    ws["B3"].data_type = "s"
    ws.append([None, None, None])
    ws.append(["C-4", "Agro Invest SRL", "PJ"])
    buffer = io.BytesIO()
    wb.save(buffer)

    upload = await client.post(
        "/v1/batch",
        files={"file": ("portofoliu.xlsx", buffer.getvalue(), XLSX_MIME)},
    )
    assert upload.status_code == 201, upload.text
    batch = upload.json()
    suggested = _group0(batch["suggested_mapping"])
    assert suggested == {"record_id": 0, "full_name": 1, "entity_type": 2}

    await client.post(
        f"/v1/batch/{batch['batch_id']}/start", json={"mapping": suggested}
    )
    await _run_worker(db_session)

    response = await client.get(f"/v1/batch/{batch['batch_id']}/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == XLSX_MIME
    assert "portofoliu" in response.headers["content-disposition"]

    report = load_workbook(io.BytesIO(response.content))
    assert report.sheetnames == [
        "Summary", "By group", "Results", "Hits", "Data quality", "Skipped",
    ]  # fmt: skip

    summary = {row[0]: row[1] for row in report["Summary"].iter_rows(values_only=True)}
    assert summary["Rows in file"] == 4
    assert summary["Subjects screened"] == 3
    assert summary["Subjects skipped (with a reason)"] == 1
    assert summary["Rows covered by a result line"] == 4
    assert summary["Reconciles (rows = covered + not processed)"] == "YES"
    assert summary["Subjects with potential matches"] == 1
    assert "EU synced" in summary["Lists screened against"]

    results = list(report["Results"].iter_rows(values_only=True))
    assert results[0][:5] == (
        "Row", "Name as written", "Name screened", "Also on rows", "Record ID",
    )  # fmt: skip
    # Formula text is stored as a plain string, never as a formula
    hostile = next(r for r in results[1:] if r[4] == "C-2")
    assert hostile[1].startswith("'=HYPERLINK")
    assert report["Results"]["B3"].data_type == "s"

    hits = list(report["Hits"].iter_rows(values_only=True))
    assert len(hits) == 2  # header + one hit
    header = hits[0]
    hit = dict(zip(header, hits[1], strict=True))
    assert hit["Name screened"] == "Viktor Bout"
    assert hit["List ID"] == "EU-BOUT"
    assert hit["List reference"] is None  # fixture entry has no public reference
    assert hit["Decision"] is None  # left for the reviewer

    skipped = list(report["Skipped"].iter_rows(values_only=True))
    assert skipped[1] == (4, "Blank row")
