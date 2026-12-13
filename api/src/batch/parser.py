"""
Spreadsheet parsing for batch uploads (ADR 0005). Pure: no DB, no settings.

Every cell becomes text so identifiers survive intact: Excel stores CNP/CUI codes
as numbers, which naive conversion turns into "1.23e12" or "123.0".
"""

import csv
import io
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import PurePath


class FileRejectedError(Exception):
    """The upload cannot be used; the message is shown to the user."""


@dataclass(frozen=True)
class ParsedSheet:
    sheet_names: list[str]
    sheet_name: str | None  # None for CSV
    headers: list[str]
    rows: list[tuple[int, list[str]]]  # (row number in the source file, cells)


def column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA (spreadsheet column names)."""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def cell_to_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # 1234567890123.0 -> "1234567890123" (IDs stored as numbers)
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, datetime):
        if value.time() == time(0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, date | time):
        return value.isoformat()
    return str(value).strip()


def _table(
    raw_rows: Iterable[tuple[int, Iterable[object]]], header_row: int, max_rows: int
) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Split raw rows into headers and data rows; trim trailing blank rows."""
    headers: list[str] | None = None
    rows: list[tuple[int, list[str]]] = []
    trailing_blank = 0

    for number, raw in raw_rows:
        if number < header_row:
            continue
        cells = [cell_to_text(v) for v in raw]
        while cells and not cells[-1]:
            cells.pop()
        if number == header_row:
            headers = cells
            continue
        if headers is None:  # header row missing from the source
            break
        if not cells:
            trailing_blank += 1
            rows.append((number, cells))
            continue
        trailing_blank = 0
        rows.append((number, cells))
        if len(rows) > max_rows:
            raise FileRejectedError(
                f"The file has more than {max_rows:,} rows. Split it into smaller "
                "files and upload them separately."
            )

    if trailing_blank:
        rows = rows[:-trailing_blank]
    if not headers:
        raise FileRejectedError(
            f"Row {header_row} is empty. Choose the row that contains the column "
            "headers."
        )
    if not rows:
        raise FileRejectedError("The file has headers but no data rows.")

    width = max(len(headers), *(len(cells) for _, cells in rows))
    headers = headers + [""] * (width - len(headers))
    headers = [h or f"Column {column_letter(i)}" for i, h in enumerate(headers)]
    rows = [(n, cells + [""] * (width - len(cells))) for n, cells in rows]
    return headers, rows


def _decode_csv(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Romanian Excel saves "CSV" as Windows-1250 by default
        return data.decode("cp1250", errors="replace")


def _parse_csv(data: bytes, header_row: int, max_rows: int) -> ParsedSheet:
    text = _decode_csv(data)
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(
            text[:8192], delimiters=",;\t|"
        )
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    headers, rows = _table(
        ((i, row) for i, row in enumerate(reader, start=1)), header_row, max_rows
    )
    return ParsedSheet(sheet_names=[], sheet_name=None, headers=headers, rows=rows)


# (min_row, min_col, max_row, max_col), 1-based and inclusive, as in Excel
CellRange = tuple[int, int, int, int]


def merged_ranges(worksheet: object) -> list[CellRange]:
    """Merged-cell ranges of a read-only worksheet.

    openpyxl's streaming reader does not expose merges, so the <mergeCell>
    elements at the end of the sheet XML are read in a second streaming pass.
    """
    from defusedxml.ElementTree import iterparse
    from openpyxl.utils.cell import range_boundaries

    get_source = getattr(worksheet, "_get_source", None)
    if get_source is None:  # pragma: no cover - not a read-only worksheet
        return []
    ranges: list[CellRange] = []
    with get_source() as source:
        for _event, element in iterparse(source, events=("end",)):
            tag = element.tag.rsplit("}", 1)[-1]
            if tag == "mergeCell":
                min_col, min_row, max_col, max_row = range_boundaries(
                    element.get("ref", "")
                )
                if None not in (min_col, min_row, max_col, max_row):
                    ranges.append((min_row, min_col, max_row, max_col))
            if tag in {"c", "row", "mergeCell"}:
                element.clear()
    return ranges


def fill_merged(
    rows: Iterable[tuple[int, Iterable[object]]], ranges: list[CellRange]
) -> Iterator[tuple[int, list[object]]]:
    """Give every cell of a merged range the value of its top-left cell.

    In Excel a merged block shows one value across all its rows and columns
    (for example a company name beside each of its board members); the file
    stores it only in the top-left cell.
    """
    pending = sorted(ranges)
    active: list[tuple[CellRange, object]] = []
    for number, raw in rows:
        cells = list(raw)
        active = [(r, v) for r, v in active if r[2] >= number]
        while pending and pending[0][0] == number:
            rng = pending.pop(0)
            col = rng[1] - 1
            active.append((rng, cells[col] if col < len(cells) else None))
        while pending and pending[0][0] < number:  # range above the rows read
            pending.pop(0)
        for (_, min_col, _, max_col), value in active:
            if value is None:
                continue
            if len(cells) < max_col:
                cells.extend([None] * (max_col - len(cells)))
            for col in range(min_col - 1, max_col):
                cells[col] = value
        yield number, cells


def _parse_xlsx(
    data: bytes, sheet: str | None, header_row: int, max_rows: int
) -> ParsedSheet:
    try:
        # openpyxl uses defusedxml automatically when it is installed
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - deployment problem
        raise FileRejectedError(
            "Excel support is not installed on this server. Upload a .csv file."
        ) from exc

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # zipfile/openpyxl raise several unrelated types
        raise FileRejectedError(
            "The file could not be read as an Excel workbook (.xlsx)."
        ) from exc

    try:
        sheet_names = list(workbook.sheetnames)
        if sheet is not None and sheet not in sheet_names:
            raise FileRejectedError(f"The workbook has no sheet named {sheet!r}.")
        worksheet = workbook[sheet] if sheet is not None else workbook.worksheets[0]
        raw_rows = (
            (i, row)
            for i, row in enumerate(worksheet.iter_rows(values_only=True), start=1)
        )
        headers, rows = _table(
            fill_merged(raw_rows, merged_ranges(worksheet)), header_row, max_rows
        )
        return ParsedSheet(
            sheet_names=sheet_names,
            sheet_name=worksheet.title,
            headers=headers,
            rows=rows,
        )
    finally:
        workbook.close()


def parse_upload(
    filename: str,
    data: bytes,
    *,
    sheet: str | None = None,
    header_row: int = 1,
    max_rows: int,
) -> ParsedSheet:
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".csv":
        return _parse_csv(data, header_row, max_rows)
    if suffix == ".xlsx":
        return _parse_xlsx(data, sheet, header_row, max_rows)
    if suffix in {".xls", ".xlsm", ".xlsb"}:
        raise FileRejectedError(
            f"{suffix} files are not supported. In Excel, use Save As and choose "
            "Excel Workbook (.xlsx) or CSV."
        )
    raise FileRejectedError("Upload an Excel workbook (.xlsx) or a CSV file.")
