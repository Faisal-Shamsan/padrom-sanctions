"""Evidence checks: file vs list (ADR 0008)."""

from typing import Any

import pytest

from src.screening.countries import _key, _tables, country_code
from src.screening.evidence import (
    CheckResult,
    InputDate,
    check_country,
    check_date_of_birth,
    check_entity_type,
    cnp_birth_date,
    parse_input_date,
)

M, P, X, U = (
    CheckResult.MATCH,
    CheckResult.PARTIAL,
    CheckResult.MISMATCH,
    CheckResult.UNKNOWN,
)


def make_cnp(prefix12: str) -> str:
    """Append the correct check digit to 12 CNP digits."""
    total = sum(int(d) * int(w) for d, w in zip(prefix12, "279146358279", strict=True))
    check = total % 11
    return prefix12 + str(1 if check == 10 else check)


def bd(**kwargs: Any) -> dict[str, Any]:
    base = {"date": None, "year": None, "month": None, "year_from": None,
            "year_to": None, "circa": False}  # fmt: skip
    return {**base, **kwargs}


# --- input parsing -------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1980-05-17", InputDate(1980, 5, 17)),
        ("1980-05-17 00:00:00", InputDate(1980, 5, 17)),
        ("17.05.1980", InputDate(1980, 5, 17)),  # Romanian, day first
        ("17/05/1980", InputDate(1980, 5, 17)),
        ("5-1-1980", InputDate(1980, 1, 5)),
        ("1980", InputDate(1980)),
        ("31.02.1980", None),
        ("1700", None),
        ("May 1980", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_input_date(raw: str | None, expected: InputDate | None) -> None:
    assert parse_input_date(raw) == expected


def test_cnp_birth_date() -> None:
    assert cnp_birth_date(make_cnp("180051712345")) == InputDate(1980, 5, 17)
    assert cnp_birth_date(make_cnp("503021412345")) == InputDate(2003, 2, 14)
    assert cnp_birth_date(make_cnp("299123112345")) == InputDate(1999, 12, 31)
    assert cnp_birth_date(make_cnp("399123112345")) == InputDate(1899, 12, 31)
    valid = make_cnp("180051712345")
    wrong_check = valid[:12] + str((int(valid[12]) + 1) % 10)
    assert cnp_birth_date(wrong_check) is None
    assert cnp_birth_date(make_cnp("780051712345")) is None  # century not encoded
    assert cnp_birth_date(make_cnp("180023012345")) is None  # 30 February
    assert cnp_birth_date("12345678") is None  # a CUI, not a CNP


# --- date of birth ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "listed", "expected"),
    [
        ("1957-01-01", [bd(date="1957-01-01", year=1957, month=1)], M),
        ("1957-03-01", [bd(date="1957-01-01", year=1957, month=1)], P),
        ("1980-01-01", [bd(date="1957-01-01", year=1957, month=1)], X),
        ("1957", [bd(date="1957-01-01", year=1957, month=1)], M),
        ("1965-07-01", [bd(year=1963, circa=True)], M),  # within c. +/-2
        ("1966-07-01", [bd(year=1963, circa=True)], X),
        ("1963-07-01", [bd(year=1963)], M),
        ("1963-07-01", [bd(year=1963, month=3)], P),
        ("1961-01-01", [bd(year_from=1960, year_to=1962)], M),
        ("1970-01-01", [bd(year_from=1960, year_to=1962)], X),
        ("1958-01-01", [bd(year_from=1960, year_to=1962, circa=True)], M),
        # Several listed dates: the best agreement wins
        ("1963-01-01", [bd(date="1957-01-01", year=1957), bd(year=1963)], M),
    ],
)
def test_date_of_birth_rules(
    given: str, listed: list[dict[str, Any]], expected: CheckResult
) -> None:
    check = check_date_of_birth({"date_of_birth": given}, {"birth_dates": listed})
    assert check.result == expected


def test_date_of_birth_unknown_and_cnp_fallback() -> None:
    listed = {"birth_dates": [bd(date="1980-05-17", year=1980, month=5)]}
    assert check_date_of_birth({}, listed).result == U
    assert check_date_of_birth({"date_of_birth": "1980"}, None).result == U
    from_cnp = check_date_of_birth({"national_id": make_cnp("180051712345")}, listed)
    assert from_cnp.result == M
    assert "CNP 1980-05-17" in from_cnp.detail


# --- country ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("AF", M),
        ("Afganistan", M),  # Romanian
        ("PK", M),  # address/birth country
        ("România", X),
        ("Narnia", U),
        ("", U),
    ],
)
def test_country_rules(given: str, expected: CheckResult) -> None:
    details = {"nationalities": ["AF"], "countries": ["PK"]}
    assert check_country({"country": given}, details).result == expected


def test_country_unknown_when_list_has_none() -> None:
    assert check_country({"country": "RO"}, {"nationalities": []}).result == U


# --- entity type --------------------------------------------------------------------


def test_entity_type_rules() -> None:
    assert check_entity_type({"entity_type": "PERSON"}, "PERSON").result == M
    assert check_entity_type({"entity_type": "ENTITY"}, "PERSON").result == X
    assert check_entity_type({}, "PERSON").result == U
    # A valid CNP means a natural person
    by_cnp = check_entity_type({"national_id": make_cnp("180051712345")}, "ENTITY")
    assert by_cnp.result == X
    assert by_cnp.detail.startswith("CNP")


# --- countries table ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("RO", "RO"), ("rou", "RO"), ("Romania", "RO"), ("România", "RO"),
        ("ROMANIA", "RO"), ("Republica Moldova", "MD"), ("Moldova", "MD"),
        ("Iran (Islamic Republic of)", "IR"), ("IRAN (ISLAMIC REPUBLIC OF)", "IR"),
        ("Democratic People's Republic of Korea", "KP"),
        ("KOREA, DEMOCRATIC PEOPLE'S REPUBLIC OF", "KP"),
        ("Korea, Republic of", "KR"), ("Democratic Republic of the Congo", "CD"),
        ("Congo", "CG"), ("Türkiye", "TR"), ("Turcia", "TR"),
        ("United Kingdom of Great Britain and Northern Ireland", "GB"),
        ("Federația Rusă", "RU"), ("Germania", "DE"), ("XK", "XK"),
        ("Narnia", None), ("former Soviet Union", None), ("", None),
    ],
)  # fmt: skip
def test_country_code(value: str, code: str | None) -> None:
    assert country_code(value) == code


def test_country_names_are_unambiguous() -> None:
    alpha2, _, names = _tables()
    assert len(alpha2) == 250
    assert _key("Iran (Islamic Republic of)") == _key("Iran, Islamic Republic of")
    assert set(names.values()) <= set(alpha2)
