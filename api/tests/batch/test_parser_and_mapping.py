"""Unit tests for batch file parsing and column mapping (no DB)."""

from datetime import date, datetime

import pytest
from pydantic import ValidationError

from src.batch.mapping import (
    entity_type_from_value,
    extract_fields,
    header_signature,
    normalise_header,
    suggest_mapping,
)
from src.batch.parser import (
    FileRejectedError,
    cell_to_text,
    column_letter,
    parse_upload,
)
from src.batch.schemas import ColumnMapping, StartBatchRequest

# ---------------------------------------------------------------------------
# Cells
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, ""),
        ("  Ion Popescu ", "Ion Popescu"),
        (1234567890123.0, "1234567890123"),  # CNP stored as a number
        (42, "42"),
        (0.5, "0.5"),
        (True, "TRUE"),
        (datetime(1980, 5, 17), "1980-05-17"),
        (date(1980, 5, 17), "1980-05-17"),
    ],
)
def test_cell_to_text(value: object, expected: str) -> None:
    assert cell_to_text(value) == expected


def test_column_letter() -> None:
    assert [column_letter(i) for i in (0, 25, 26, 27, 701)] == [
        "A",
        "Z",
        "AA",
        "AB",
        "ZZ",
    ]


# ---------------------------------------------------------------------------
# CSV parsing
# ---------------------------------------------------------------------------


def test_csv_semicolon_and_blank_rows() -> None:
    sheet = parse_upload(
        "clients.csv",
        b"Nume;Prenume;CNP\nPopescu;Ion;1800517123456\n;;\nIonescu;Maria;\n\n\n",
        max_rows=100,
    )
    assert sheet.headers == ["Nume", "Prenume", "CNP"]
    # Interior blank row kept (reported as skipped later), trailing ones trimmed
    assert sheet.rows == [
        (2, ["Popescu", "Ion", "1800517123456"]),
        (3, ["", "", ""]),
        (4, ["Ionescu", "Maria", ""]),
    ]


def test_csv_windows_1250_romanian_export() -> None:
    data = "Denumire,Tara\nŞtefan Ţurcanu,România\n".encode("cp1250")
    sheet = parse_upload("export.csv", data, max_rows=100)
    assert sheet.rows[0][1] == ["Ştefan Ţurcanu", "România"]


def test_csv_header_row_option_and_generated_headers() -> None:
    sheet = parse_upload(
        "clients.csv",
        b"Report 2026\n\nName,,Country\nIon Popescu,x,RO\n",
        header_row=3,
        max_rows=100,
    )
    assert sheet.headers == ["Name", "Column B", "Country"]
    assert sheet.rows == [(4, ["Ion Popescu", "x", "RO"])]


def test_row_limit() -> None:
    with pytest.raises(FileRejectedError, match="more than 2 rows"):
        parse_upload("a.csv", b"Name\na\nb\nc\n", max_rows=2)


@pytest.mark.parametrize(
    ("filename", "message"),
    [
        ("old.xls", "not supported"),
        ("macro.xlsm", "not supported"),
        ("notes.txt", "Upload an Excel workbook"),
    ],
)
def test_rejected_file_types(filename: str, message: str) -> None:
    with pytest.raises(FileRejectedError, match=message):
        parse_upload(filename, b"x", max_rows=10)


def test_headers_without_rows_rejected() -> None:
    with pytest.raises(FileRejectedError, match="no data rows"):
        parse_upload("a.csv", b"Name,Country\n", max_rows=10)


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------


def test_normalise_header_strips_diacritics() -> None:
    assert normalise_header("Data Nașterii") == "data nasterii"
    assert normalise_header(" Nr. Poliță ") == "nr polita"


def test_header_signature_ignores_case_and_diacritics() -> None:
    assert header_signature(["Nume", "Țara"]) == header_signature(["NUME", "Tara"])
    assert header_signature(["Nume"]) != header_signature(["Prenume"])


def test_suggest_romanian_person_layout() -> None:
    headers = ["Nr. Crt", "Nume", "Prenume", "CNP", "Data nașterii", "Cetățenie"]
    assert suggest_mapping(headers) == ColumnMapping(
        record_id=0,
        last_name=1,
        first_name=2,
        national_id=3,
        date_of_birth=4,
        country=5,
    )


def test_suggest_company_layout() -> None:
    headers = ["Cod client", "Denumire", "CUI", "Tip persoana", "Tara"]
    assert suggest_mapping(headers) == ColumnMapping(
        record_id=0, full_name=1, national_id=2, entity_type=3, country=4
    )


def test_combined_identifier_header() -> None:
    assert suggest_mapping(["Denumire", "CNP/CUI"]) == ColumnMapping(
        full_name=0, national_id=1
    )


def test_nume_alone_is_full_name() -> None:
    assert suggest_mapping(["Nume", "Oras"]) == ColumnMapping(full_name=0)


def test_unknown_layout_suggests_nothing() -> None:
    assert suggest_mapping(["Col1", "Col2"]) == ColumnMapping()


def test_extract_fields_keeps_only_mapped_columns() -> None:
    mapping = ColumnMapping(first_name=2, last_name=1, record_id=0, entity_type=4)
    cells = ["P-7", "Popescu", "Ion", "secret-not-mapped", "PF"]
    assert extract_fields(cells, mapping) == {
        "name": "Ion Popescu",
        "record_id": "P-7",
        "entity_type_raw": "PF",
        "entity_type": "PERSON",
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("PF", "PERSON"), ("Persoană fizică", "PERSON"), ("PJ", "ENTITY"), ("?", "")],
)
def test_entity_type_values(raw: str, expected: str) -> None:
    assert entity_type_from_value(raw) == expected


@pytest.mark.parametrize(
    "mapping",
    [
        {},  # no name
        {"full_name": 0, "first_name": 1},  # both sources
        {"first_name": 0},  # half a name
        {"full_name": 0, "record_id": 0},  # column used twice
    ],
)
def test_start_request_validation(mapping: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        StartBatchRequest(mapping=ColumnMapping(**mapping))


def test_merge_reused_mapping_rules() -> None:
    from src.batch.schemas import BatchMapping
    from src.batch.service import merge_reused_mapping

    def flat(**columns: int) -> BatchMapping:
        return BatchMapping.model_validate(columns)

    previous = flat(full_name=1, record_id=0)
    fresh = flat(first_name=1, last_name=2, record_id=5, national_id=3, country=0)
    # Legacy batch (no stored suggestion): free gaps filled; names untouched;
    # a column already in use (0) is not reused for another field
    merged, added = merge_reused_mapping(previous, None, fresh)
    assert merged == flat(full_name=1, record_id=0, national_id=3)
    assert added == ["national_id"]

    # The old suggestion already proposed national_id=3: removed on purpose
    merged, added = merge_reused_mapping(
        previous, flat(full_name=1, national_id=3), fresh
    )
    assert merged == previous
    assert added == []
