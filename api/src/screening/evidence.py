"""
Secondary-identifier evidence for a hit (ADR 0008).

Compares what the client file says about a counterparty (date of birth, country,
person/company) with what the list entry says. The result helps a reviewer
decide; it never changes the score, the ranking, the result or the review
status, and it never closes an alert by itself.

Pure functions: no database access.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

from src.screening.countries import country_name, read_countries

EVIDENCE_VERSION = "1.1.0"

# "circa 1963" on a list is read as 1961-1965
CIRCA_YEARS = 2


class CheckResult(StrEnum):
    MATCH = "MATCH"  # consistent with the list at the list's precision
    PARTIAL = "PARTIAL"  # same year, different day or month
    MISMATCH = "MISMATCH"  # outside everything the list states
    UNKNOWN = "UNKNOWN"  # missing on either side, or not recognised


_RANK = {
    CheckResult.MATCH: 3,
    CheckResult.PARTIAL: 2,
    CheckResult.MISMATCH: 1,
    CheckResult.UNKNOWN: 0,
}


@dataclass(frozen=True)
class Check:
    result: CheckResult
    detail: str


@dataclass(frozen=True)
class Evidence:
    date_of_birth: Check
    country: Check
    entity_type: Check


@dataclass(frozen=True)
class InputDate:
    year: int
    month: int | None = None
    day: int | None = None

    @property
    def full(self) -> bool:
        return self.month is not None and self.day is not None

    def __str__(self) -> str:
        if self.full:
            return f"{self.year:04d}-{self.month:02d}-{self.day:02d}"
        if self.month is not None:
            return f"{self.year:04d}-{self.month:02d}"
        return str(self.year)


# ---------------------------------------------------------------------------
# Input parsing
# ---------------------------------------------------------------------------

_YMD = re.compile(r"^(\d{4})[-./](\d{1,2})[-./](\d{1,2})(?:[ T].*)?$")
_DMY = re.compile(r"^(\d{1,2})[-./](\d{1,2})[-./](\d{4})$")  # Romanian: day first
_YEAR = re.compile(r"^(\d{4})$")
_MY_NUMERIC = re.compile(r"^(\d{1,2})[-./](\d{4})$")  # 01/1975
_YM_NUMERIC = re.compile(r"^(\d{4})[-./](\d{1,2})$")  # 1975-01
_MY_NAMED = re.compile(r"^([^\W\d_]+)\.?[\s\-./]*(\d{4})$")  # jan 1975, Jan-1975

# English and Romanian month names and their usual abbreviations, folded
_MONTHS: dict[str, int] = {}
for _number, _names in enumerate(
    (
        "jan january ian ianuarie",
        "feb february februarie",
        "mar march martie",
        "apr april aprilie",
        "may mai",
        "jun june iun iunie",
        "jul july iul iulie",
        "aug august",
        "sep sept september septembrie",
        "oct october octombrie",
        "nov november noi noiembrie",
        "dec december decembrie",
    ),
    start=1,
):
    for _name in _names.split():
        _MONTHS[_name] = _number

# Values that mean "no date given", not an unreadable date
NO_DATA_MARKERS = frozenset(
    {"n/a", "na", "n.a.", "-", "--", "?", "unknown", "necunoscut", "nil", "none"}
)


def _valid(year: int, month: int, day: int) -> InputDate | None:
    try:
        date(year, month, day)
    except ValueError:
        return None
    return InputDate(year, month, day)


def _year_month(year: int, month: int) -> InputDate | None:
    if not (1800 <= year <= 2100 and 1 <= month <= 12):
        return None
    return InputDate(year, month)


def parse_input_date(value: str | None) -> InputDate | None:
    """ISO dates, DD.MM.YYYY / DD/MM/YYYY / DD-MM-YYYY (day first), a month and
    year (01/1975, 1975-01, "jan 1975", "ianuarie 1975"), or a year."""
    text = (value or "").strip()
    if m := _YMD.match(text):
        return _valid(int(m[1]), int(m[2]), int(m[3]))
    if m := _DMY.match(text):
        return _valid(int(m[3]), int(m[2]), int(m[1]))
    if m := _YEAR.match(text):
        year = int(m[1])
        return InputDate(year) if 1800 <= year <= 2100 else None
    if m := _MY_NUMERIC.match(text):
        return _year_month(int(m[2]), int(m[1]))
    if m := _YM_NUMERIC.match(text):
        return _year_month(int(m[1]), int(m[2]))
    if m := _MY_NAMED.match(text):
        month = _MONTHS.get(m[1].lower())
        return _year_month(int(m[2]), month) if month else None
    return None


def is_no_data(value: str | None) -> bool:
    """Empty, or a placeholder such as "N/A" that means nothing was given."""
    text = (value or "").strip().lower()
    return not text or text in NO_DATA_MARKERS


_CNP_WEIGHTS = (2, 7, 9, 1, 4, 6, 3, 5, 8, 2, 7, 9)
_CNP_CENTURY = {"1": 1900, "2": 1900, "3": 1800, "4": 1800, "5": 2000, "6": 2000}


def cnp_birth_date(value: str | None) -> InputDate | None:
    """
    Date of birth encoded in a valid Romanian CNP, else None.

    Only CNPs with a correct check digit and a sex/century digit of 1-6 are
    used; 7, 8 and 9 (residents, foreigners) do not encode the century.
    """
    digits = re.sub(r"\D", "", value or "")
    if len(digits) != 13 or digits[0] not in _CNP_CENTURY:
        return None
    total = sum(int(d) * w for d, w in zip(digits[:12], _CNP_WEIGHTS, strict=True))
    check = total % 11
    if (1 if check == 10 else check) != int(digits[12]):
        return None
    year = _CNP_CENTURY[digits[0]] + int(digits[1:3])
    return _valid(year, int(digits[3:5]), int(digits[5:7]))


# ---------------------------------------------------------------------------
# Formatting of list data (also used by the export)
# ---------------------------------------------------------------------------


def format_birth_date(bd: Mapping[str, Any]) -> str:
    prefix = "c. " if bd.get("circa") else ""
    if bd.get("date"):
        return f"{prefix}{bd['date']}"
    if bd.get("year"):
        month = f"-{bd['month']:02d}" if bd.get("month") else ""
        return f"{prefix}{bd['year']}{month}"
    low, high = bd.get("year_from"), bd.get("year_to")
    return f"{prefix}{low or '?'}–{high or '?'}"


def birth_dates(details: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    value = (details or {}).get("birth_dates") or []
    return list(value) if isinstance(value, Sequence) else []


def codes(details: Mapping[str, Any] | None, key: str) -> list[str]:
    value = (details or {}).get(key) or []
    return [str(v) for v in value] if isinstance(value, Sequence) else []


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _compare_one(given: InputDate, bd: Mapping[str, Any]) -> CheckResult:
    circa = bool(bd.get("circa"))
    slack = CIRCA_YEARS if circa else 0
    year = bd.get("year")
    listed_date = bd.get("date")

    if listed_date and not circa:
        listed = date.fromisoformat(listed_date)
        if given.full:
            if (given.year, given.month, given.day) == (
                listed.year,
                listed.month,
                listed.day,
            ):
                return CheckResult.MATCH
            return (
                CheckResult.PARTIAL
                if given.year == listed.year
                else CheckResult.MISMATCH
            )
        if given.year != listed.year:
            return CheckResult.MISMATCH
        if given.month is not None and given.month != listed.month:
            return CheckResult.PARTIAL
        return CheckResult.MATCH

    if year:
        if abs(given.year - int(year)) > slack:
            return CheckResult.MISMATCH
        month = bd.get("month")
        if not circa and month and given.month and given.month != month:
            return CheckResult.PARTIAL
        return CheckResult.MATCH

    low, high = bd.get("year_from"), bd.get("year_to")
    if low is None and high is None:
        return CheckResult.UNKNOWN
    if low is not None and given.year < int(low) - slack:
        return CheckResult.MISMATCH
    if high is not None and given.year > int(high) + slack:
        return CheckResult.MISMATCH
    return CheckResult.MATCH


def check_date_of_birth(
    inputs: Mapping[str, Any], details: Mapping[str, Any] | None
) -> Check:
    raw = inputs.get("date_of_birth")
    given = parse_input_date(raw)
    source = "file"
    if given is None:
        given = cnp_birth_date(inputs.get("national_id"))
        source = "CNP"
    listed = birth_dates(details)
    listed_text = ", ".join(format_birth_date(bd) for bd in listed)
    if given is None:
        detail = (
            "No date of birth in the file"
            if is_no_data(raw)
            else f"Date of birth {str(raw).strip()!r} in the file not understood"
        )
        return Check(
            CheckResult.UNKNOWN, f"{detail}; list: {listed_text}" if listed else detail
        )
    if not listed:
        return Check(CheckResult.UNKNOWN, f"{source} {given}; list gives no date")
    best = max((_compare_one(given, bd) for bd in listed), key=_RANK.__getitem__)
    return Check(best, f"{source} {given}; list: {listed_text}")


def check_country(
    inputs: Mapping[str, Any], details: Mapping[str, Any] | None
) -> Check:
    raw = (inputs.get("country") or "").strip()
    nationalities = codes(details, "nationalities")
    linked = codes(details, "countries")
    listed = ", ".join(
        [f"{c} (nationality)" for c in nationalities]
        + [f"{c}" for c in linked if c not in nationalities]
    )
    if not raw:
        detail = "No country in the file"
        return Check(
            CheckResult.UNKNOWN, f"{detail}; list: {listed}" if listed else detail
        )
    reading = read_countries(raw)
    if reading.empty:
        return Check(CheckResult.UNKNOWN, f"No country in the file ({raw!r})")
    if not reading.matches:
        return Check(CheckResult.UNKNOWN, f"Country {raw!r} not recognised")
    given = ", ".join(str(m) for m in reading.matches)
    if reading.unrecognised:
        given += "; not recognised: " + ", ".join(repr(u) for u in reading.unrecognised)
    if not (nationalities or linked):
        return Check(CheckResult.UNKNOWN, f"file {given}; list gives no country")
    for match in reading.matches:
        if match.code in nationalities:
            return Check(
                CheckResult.MATCH,
                f"file {given}: {match.code} is a nationality of the listed party",
            )
    for match in reading.matches:
        if match.code in linked:
            return Check(
                CheckResult.MATCH,
                f"file {given}: {match.code} ({country_name(match.code)}) is a "
                "birth place or address on the list",
            )
    if any(m.approximate for m in reading.matches) or reading.unrecognised:
        # A mismatch is what lets a reviewer clear a hit, so it must rest on
        # an exact reading of every value in the cell.
        return Check(
            CheckResult.UNKNOWN,
            f"file {given}; list: {listed}. Not a confirmed mismatch: part of the "
            "file value was read approximately or not recognised",
        )
    return Check(CheckResult.MISMATCH, f"file {given}; list: {listed}")


def check_entity_type(inputs: Mapping[str, Any], listed_type: str) -> Check:
    given = (inputs.get("entity_type") or "").strip().upper()
    source = "file"
    if given not in ("PERSON", "ENTITY") and cnp_birth_date(inputs.get("national_id")):
        given, source = "PERSON", "CNP"
    if given not in ("PERSON", "ENTITY"):
        return Check(CheckResult.UNKNOWN, f"Type not in the file; list: {listed_type}")
    if given == listed_type:
        return Check(CheckResult.MATCH, f"{source}: {given.lower()}")
    return Check(
        CheckResult.MISMATCH,
        f"{source}: {given.lower()}; list: {listed_type.lower()}",
    )


def evidence_for(
    inputs: Mapping[str, Any], listed_type: str, details: Mapping[str, Any] | None
) -> Evidence:
    """
    `inputs`: the counterparty's mapped fields (date_of_birth, national_id,
    country, entity_type as PERSON/ENTITY). `details`: the hit's list details.
    """
    return Evidence(
        date_of_birth=check_date_of_birth(inputs, details),
        country=check_country(inputs, details),
        entity_type=check_entity_type(inputs, listed_type),
    )
