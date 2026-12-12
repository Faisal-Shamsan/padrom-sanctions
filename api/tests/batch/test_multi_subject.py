"""Several subjects per row, context columns, name cells (ADR 0009).

The workbook copies the layout of a real reinsurer due-diligence file with
synthetic names: company merged down beside its people, board members and
executives side by side, titles, roles, an inverted name, a shifted row.
"""

import hashlib
import io
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from openpyxl import Workbook
from sqlalchemy.ext.asyncio import AsyncSession

from src.batch import worker
from src.batch.cells import FLAG_TEXT, Flag
from src.batch.mapping import suggest_batch_mapping
from src.config import settings
from src.ingestion.models import ListSync, SanctionEntry

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

HEADERS = [
    "Broker", "NR.", "Reasigurator", "Actionari", "Beneficial owner",
    "Membrii Board/ Board of Director", "Nationalitate membrii board", "An nastere",
    "Directori executivi/ Board of Management", "Nationalitate membrii executivi",
    "An nastere",
]  # fmt: skip


def _workbook() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(HEADERS)
    rows: list[list[Any]] = [
        # 2: listed person, titled and inverted; listed parent company
        ["B1", 1, "Alfa Re AG", "Ultimate parent company: Omega Holdings Ltd", None,
         "Dr. EXEMPLU, Ion Vasile", "Romanian", 1970,
         "Ana Model - CEO", "German", "jan 1975"],
        # 3: the same person on the board and among the executives
        [None, None, None, None, None, "Mr. Dan Test, Chairman", "Swiss", 1960,
         "Dan Test", "Swiss", 1960],
        # 4: board columns shifted one to the left (nationality in the name cell)
        [None, None, None, None, None, "German", "1966", None, None, None, None],
        # 5: an executive's nationality without a name
        [None, None, None, None, None, None, None, None, None, "Croat", None],
        # 6-7: second company; two board members in one cell
        ["B2", 2, "Beta Re SA", None, None, "Eva Proba & Radu Proba", "Greek",
         "44 ani", "Gheorghe Test (CFO)", "Amercian", 1980],
        [None, None, None, None, None, None, None, None, None, None, None],
    ]  # fmt: skip
    for row in rows:
        ws.append(row)
    for merge in ("A2:A5", "B2:B5", "C2:C5", "D2:D5", "A6:A7", "B6:B7", "C6:C7"):
        ws.merge_cells(merge)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


@pytest_asyncio.fixture
async def lists(db_session: AsyncSession) -> None:
    for external_id, entity_type, name in (
        ("EU-P1", "PERSON", "Ion Vasile EXEMPLU"),
        ("EU-E1", "ENTITY", "Omega Holdings Limited"),
    ):
        raw = f"<e id='{external_id}'/>"
        db_session.add(
            SanctionEntry(
                source_list="EU",
                external_id=external_id,
                entity_type=entity_type,
                primary_name=name,
                aliases=[],
                raw_xml=raw,
                content_sha256=hashlib.sha256(raw.encode()).hexdigest(),
            )
        )
    db_session.add(ListSync(source_list="EU", entry_count=2, content_sha256="2" * 64))
    await db_session.flush()


async def _screen(
    client: AsyncClient, session: AsyncSession, mapping: dict[str, Any] | None = None
) -> tuple[str, dict[str, Any]]:
    uploaded = await client.post(
        "/v1/batch",
        files={"file": ("reinsurers.xlsx", _workbook(), XLSX_MIME)},
        data={"created_by": "Test"},
    )
    assert uploaded.status_code == 201, uploaded.text
    batch = uploaded.json()
    chosen = mapping or batch["suggested_mapping"]
    started = await client.post(
        f"/v1/batch/{batch['batch_id']}/start", json={"mapping": chosen}
    )
    assert started.status_code == 200, started.text
    while (claimed := await worker.claim_next_batch(session)) is not None:
        await worker.process_batch(session, claimed)
    return batch["batch_id"], batch


async def _subjects(client: AsyncClient, batch_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"/v1/batch/{batch_id}/rows?page_size=200")
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def _by(items: list[dict[str, Any]], group: str, row: int) -> list[dict[str, Any]]:
    return [i for i in items if i["group_label"] == group and i["row_number"] == row]


def test_suggestion_finds_both_groups_and_the_company() -> None:
    mapping = suggest_batch_mapping(HEADERS)
    groups = {g.label: g for g in mapping.groups}
    assert list(groups) == [
        "Board member", "Executive", "Beneficial owner", "Shareholder", "Company",
    ]  # fmt: skip
    board, executive = groups["Board member"], groups["Executive"]
    assert (board.full_name, board.country, board.date_of_birth) == (5, 6, 7)
    assert (executive.full_name, executive.country, executive.date_of_birth) == (
        8, 9, 10,
    )  # fmt: skip
    assert board.kind == executive.kind == "PERSON"
    assert groups["Shareholder"].kind == groups["Company"].kind == "ENTITY"
    assert [(c.column, c.label, c.part_of_key) for c in mapping.context] == [
        (2, "Reasigurator", True)
    ]


def test_single_subject_files_keep_the_adr_0005_suggestion() -> None:
    mapping = suggest_batch_mapping(["Cod client", "Nume", "Prenume", "CNP"])
    assert len(mapping.groups) == 1
    assert mapping.context == []
    group = mapping.groups[0]
    assert (group.record_id, group.last_name, group.first_name) == (0, 1, 2)


@pytest.mark.asyncio
async def test_every_person_is_screened_with_role_company_and_evidence(
    client: AsyncClient,
    lists: None,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "batch_chunk_size", 2)  # repeats cross chunks
    batch_id, _ = await _screen(client, db_session)
    items = await _subjects(client, batch_id)

    [listed] = _by(items, "Board member", 2)
    assert listed["fields"]["name"] == "Ion Vasile EXEMPLU"
    assert listed["original"] == "Dr. EXEMPLU, Ion Vasile"
    assert listed["context"] == {"Reasigurator": "Alfa Re AG"}
    assert listed["result"] == "POTENTIAL_MATCH"
    assert listed["hits"][0]["list_external_id"] == "EU-P1"
    assert listed["hits"][0]["evidence"]["entity_type"]["result"] == "MATCH"
    assert any("Surname, Given" in n for n in listed["notes"])

    [ceo] = _by(items, "Executive", 2)
    assert (ceo["fields"]["name"], ceo["role"]) == ("Ana Model", "CEO")
    assert ceo["fields"]["date_of_birth"] == "jan 1975"

    # The parent company in the shareholder column is screened as an entity
    [parent] = _by(items, "Shareholder", 2)
    assert parent["fields"]["name"] == "Omega Holdings Ltd"
    assert parent["role"] == "Ultimate parent company"
    assert parent["hits"][0]["list_external_id"] == "EU-E1"

    # Merged company and shareholder cells: one subject each, other rows listed
    companies = [i for i in items if i["group_label"] == "Company"]
    assert [(c["row_number"], c["fields"]["name"]) for c in companies] == [
        (2, "Alfa Re AG"), (6, "Beta Re SA"),
    ]  # fmt: skip
    assert companies[0]["fields"]["also_rows"] == [3, 4, 5]
    assert len([i for i in items if i["group_label"] == "Shareholder"]) == 1

    # Same person in two groups: screened in each, with its own role
    assert _by(items, "Board member", 3)[0]["role"] == "Chairman"
    assert _by(items, "Executive", 3)[0]["fields"]["name"] == "Dan Test"

    # Shifted row: flagged, still screened
    [shifted] = _by(items, "Board member", 4)
    codes = {f["code"] for f in shifted["flags"]}
    assert {"name_is_country", "country_unrecognised"} <= codes
    assert shifted["status"] == "SCREENED"

    # A nationality without a name is accounted for
    [orphan] = _by(items, "Executive", 5)
    assert orphan["status"] == "SKIPPED"
    assert orphan["flags"][0]["code"] == "attributes_without_name"

    # Two people in one cell; the role stays with its own person
    board6 = _by(items, "Board member", 6)
    assert [(b["ordinal"], b["fields"]["name"]) for b in board6] == [
        (0, "Eva Proba"), (1, "Radu Proba"),
    ]  # fmt: skip
    assert {f["code"] for f in board6[0]["flags"]} == {"birth_data_unreadable"}
    assert _by(items, "Executive", 6)[0]["role"] == "CFO"

    detail = (await client.get(f"/v1/batch/{batch_id}")).json()
    assert detail["pending_count"] == 0
    assert detail["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_cleared_namesake_carries_over_when_the_file_is_screened_again(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    """No ID column: company + name identify the person (ADR 0009 §5)."""
    first, _ = await _screen(client, db_session)
    [listed] = _by(await _subjects(client, first), "Board member", 2)
    hit_id = listed["hits"][0]["hit_id"]
    decided = await client.post(
        f"/v1/review/hits/{hit_id}/decisions",
        json={
            "decision": "FALSE_POSITIVE",
            "reason_code": "DIFFERENT_DOB",
            "decided_by": "Reviewer",
        },
    )
    assert decided.status_code == 201, decided.text

    second, _ = await _screen(client, db_session)
    [again] = _by(await _subjects(client, second), "Board member", 2)
    assert again["hits"][0]["review_status"] == "PREVIOUSLY_CLEARED"
    # The parent company was not cleared, so it still needs review
    [parent] = _by(await _subjects(client, second), "Shareholder", 2)
    assert parent["hits"][0]["review_status"] == "OPEN"


@pytest.mark.asyncio
async def test_without_key_columns_nothing_carries_over(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    mapping = suggest_batch_mapping(HEADERS).model_dump()
    mapping["context"] = [{**c, "part_of_key": False} for c in mapping["context"]]
    first, _ = await _screen(client, db_session, mapping)
    [listed] = _by(await _subjects(client, first), "Board member", 2)
    await client.post(
        f"/v1/review/hits/{listed['hits'][0]['hit_id']}/decisions",
        json={"decision": "FALSE_POSITIVE", "reason_code": "DIFFERENT_DOB",
              "decided_by": "Reviewer"},
    )  # fmt: skip
    second, _ = await _screen(client, db_session, mapping)
    [again] = _by(await _subjects(client, second), "Board member", 2)
    assert again["hits"][0]["review_status"] == "OPEN"


@pytest.mark.asyncio
async def test_mapping_rules_are_enforced(client: AsyncClient, lists: None) -> None:
    uploaded = await client.post(
        "/v1/batch",
        files={"file": ("reinsurers.xlsx", _workbook(), XLSX_MIME)},
    )
    url = f"/v1/batch/{uploaded.json()['batch_id']}/start"
    shared_name = {
        "groups": [
            {"label": "Board member", "full_name": 5},
            {"label": "Executive", "full_name": 5},
        ]
    }
    response = await client.post(url, json={"mapping": shared_name})
    assert response.status_code == 422
    same_label = {
        "groups": [
            {"label": "Board", "full_name": 5},
            {"label": "board", "full_name": 8},
        ]
    }
    assert (await client.post(url, json={"mapping": same_label})).status_code == 422


@pytest.mark.asyncio
async def test_report_has_one_line_per_subject_with_what_was_read(
    client: AsyncClient, lists: None, db_session: AsyncSession
) -> None:
    from openpyxl import load_workbook

    batch_id, _ = await _screen(client, db_session)
    response = await client.get(f"/v1/batch/{batch_id}/export")
    assert response.status_code == 200
    report = load_workbook(io.BytesIO(response.content))

    def table(name: str) -> list[dict[str, Any]]:
        header, *body = report[name].iter_rows(values_only=True)
        return [dict(zip(header, line, strict=True)) for line in body]

    results = table("Results")
    listed = next(r for r in results if r["Group"] == "Board member" and r["Row"] == 2)
    assert listed["Reasigurator"] == "Alfa Re AG"
    assert listed["Name as written"] == "Dr. EXEMPLU, Ion Vasile"
    assert listed["Name screened"] == "Ion Vasile EXEMPLU"
    assert listed["read as"] == "1970"  # the birth-data pair comes last
    assert listed["Result"] == "POTENTIAL_MATCH"
    assert listed["Review status"] == "1 OPEN"
    assert listed["Matched list name"] == "Ion Vasile EXEMPLU"
    assert listed["Checked at (UTC)"]
    assert listed["EU list version (synced UTC)"]

    ceo = next(r for r in results if r["Group"] == "Executive" and r["Row"] == 2)
    assert ceo["Role (from the cell)"] == "CEO"
    beta = next(r for r in results if r["Group"] == "Executive" and r["Row"] == 6)
    assert beta["Reasigurator"] == "Beta Re SA"  # merged cell, second row
    company = next(r for r in results if r["Group"] == "Company" and r["Row"] == 2)
    assert company["Also on rows"] == "3, 4, 5"

    # Nationality read as: demonym, typo, column shift
    country_col = list(next(report["Results"].iter_rows(values_only=True))).index(
        "Country / nationality as written"
    )
    read = {
        (line[0], line[2]): line[country_col + 1]
        for line in report["Results"].iter_rows(min_row=2, values_only=True)
    }
    assert read[(2, "Board member")] == "Romania (RO)"
    assert read[(6, "Executive")] == "United States (US), approx. from 'Amercian'"
    assert read[(4, "Board member")] == "not recognised: '1966'"

    quality = table("Data quality")
    by_flag = {(q["Row"], q["Group"], q["Flag"]): q for q in quality}
    shifted = by_flag[(4, "Board member", FLAG_TEXT[Flag.NAME_IS_COUNTRY])]
    assert shifted["Cell"] == "F · Membrii Board/ Board of Director"
    assert shifted["Value as written"] == "German"
    age = by_flag[(6, "Board member", FLAG_TEXT[Flag.BIRTH_DATA_UNREADABLE])]
    assert age["Cell"] == "H · An nastere"
    assert age["Value as written"] == "44 ani"
    # The same person on the board and among the executives of one company
    dup = by_flag[(3, "Board member", FLAG_TEXT[Flag.DUPLICATE_SUBJECT])]
    assert "Executive (row 3)" in dup["What the system did"]

    groups = {g["Group"]: g for g in table("By group")}
    assert groups["Board member"]["With potential matches"] == 1
    assert groups["Company"]["Subjects"] == 2
    assert groups["Executive"]["Skipped"] == 1

    summary = {row[0]: row[1] for row in report["Summary"].iter_rows(values_only=True)}
    assert summary["Reconciles (rows = covered + not processed)"] == "YES"
