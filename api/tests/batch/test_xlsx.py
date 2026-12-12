"""Unit tests for .xlsx parsing and export helpers (no DB)."""

import io
from datetime import datetime

import pytest
from openpyxl import Workbook

from src.batch.export import safe_text
from src.batch.parser import FileRejectedError, parse_upload


def _workbook_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Clienti"
    ws.append(["Nume", "Prenume", "CNP", "Data nașterii"])
    ws.append(["Popescu", "Ion", 1800517123456, datetime(1980, 5, 17)])
    ws.append([None, None, None, None])  # interior blank row
    ws.append(["Bout", "Viktor", 1700101123456.0, None])
    for _ in range(5):  # formatted-but-empty trailing rows
        ws.append([None, None, None, None])
    other = wb.create_sheet("Brokeri")
    other.append(["Denumire"])
    other.append(["Broker Asigurari SRL"])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_xlsx_first_sheet_cells_as_text() -> None:
    sheet = parse_upload("clienti.xlsx", _workbook_bytes(), max_rows=100)
    assert sheet.sheet_names == ["Clienti", "Brokeri"]
    assert sheet.sheet_name == "Clienti"
    assert sheet.headers == ["Nume", "Prenume", "CNP", "Data nașterii"]
    assert sheet.rows == [
        (2, ["Popescu", "Ion", "1800517123456", "1980-05-17"]),
        (3, ["", "", "", ""]),
        (4, ["Bout", "Viktor", "1700101123456", ""]),
    ]


def test_xlsx_named_sheet() -> None:
    sheet = parse_upload("c.xlsx", _workbook_bytes(), sheet="Brokeri", max_rows=100)
    assert sheet.headers == ["Denumire"]
    assert sheet.rows == [(2, ["Broker Asigurari SRL"])]


def test_xlsx_unknown_sheet_rejected() -> None:
    with pytest.raises(FileRejectedError, match="no sheet named"):
        parse_upload("c.xlsx", _workbook_bytes(), sheet="Nope", max_rows=100)


def test_corrupt_xlsx_rejected() -> None:
    with pytest.raises(FileRejectedError, match="could not be read"):
        parse_upload("c.xlsx", b"this is not a zip file", max_rows=100)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('=HYPERLINK("http://x")', '\'=HYPERLINK("http://x")'),
        ("+40 21 000", "'+40 21 000"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("Ion Popescu", "Ion Popescu"),
        (0.91, 0.91),
    ],
)
def test_safe_text_blocks_formula_injection(value: object, expected: object) -> None:
    assert safe_text(value) == expected


def _merged_workbook_bytes() -> bytes:
    """A counterparty sheet laid out like real reinsurer files: the company
    cell is merged down beside its people, and one note spans two columns."""
    wb = Workbook()
    ws = wb.active
    ws.append(["Title merged over two header cells", None, None, None])
    ws.merge_cells("A1:B1")  # above the header row: must not leak into data
    ws.append(["Company", "Board member", "Note", "Note 2"])
    ws.append(["Alpha Re AG", "Ana Exemplu", "shared note", None])
    ws.append([None, "Bogdan Exemplu", None, None])
    ws.append([None, "Carmen Exemplu", None, None])
    ws.append(["Beta Re SA", "Dan Exemplu", None, None])
    ws.append([None, None, None, None])  # blank row inside Beta's block
    ws.merge_cells("A3:A5")
    ws.merge_cells("A6:A7")
    ws.merge_cells("C3:D3")
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_xlsx_merged_cells_fill_their_whole_range() -> None:
    sheet = parse_upload(
        "reinsurers.xlsx", _merged_workbook_bytes(), header_row=2, max_rows=100
    )
    assert sheet.headers == ["Company", "Board member", "Note", "Note 2"]
    assert sheet.rows == [
        (3, ["Alpha Re AG", "Ana Exemplu", "shared note", "shared note"]),
        (4, ["Alpha Re AG", "Bogdan Exemplu", "", ""]),
        (5, ["Alpha Re AG", "Carmen Exemplu", "", ""]),
        (6, ["Beta Re SA", "Dan Exemplu", "", ""]),
        # a merged cell makes the row non-blank, as it looks in Excel
        (7, ["Beta Re SA", "", "", ""]),
    ]


def test_xlsx_merge_above_header_row_is_ignored() -> None:
    sheet = parse_upload(
        "reinsurers.xlsx", _merged_workbook_bytes(), header_row=2, max_rows=100
    )
    assert sheet.headers[1] == "Board member"
