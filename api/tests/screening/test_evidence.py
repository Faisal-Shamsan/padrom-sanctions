"""Evidence checks: file vs list (ADR 0008)."""

from typing import Any

import pytest

from src.screening.countries import _key, _tables, country_code, read_countries
from src.screening.demonyms import AMBIGUOUS_DEMONYMS, DEMONYMS_EN, DEMONYMS_RO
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
        # month and year
        ("May 1980", InputDate(1980, 5)),
        ("jan 1975", InputDate(1975, 1)),
        ("Jan-1975", InputDate(1975, 1)),
        ("ianuarie 1975", InputDate(1975, 1)),
        ("Sept. 1975", InputDate(1975, 9)),
        ("01/1975", InputDate(1975, 1)),
        ("1975-01", InputDate(1975, 1)),
        ("3.01.1975", InputDate(1975, 1, 3)),
        ("13/1975", None),
        ("Foo 1975", None),
        # not dates: never guessed
        ("44 ani", None),  # an age, not a birth year
        ("N/A", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_input_date(raw: str | None, expected: InputDate | None) -> None:
    assert parse_input_date(raw) == expected


def test_month_and_year_against_a_full_listed_date() -> None:
    listed = {"birth_dates": [bd(date="1975-01-20")]}
    assert check_date_of_birth({"date_of_birth": "jan 1975"}, listed).result == M
    assert check_date_of_birth({"date_of_birth": "mar 1975"}, listed).result == P
    assert check_date_of_birth({"date_of_birth": "jan 1976"}, listed).result == X


def test_unreadable_birth_data_is_reported_not_hidden() -> None:
    listed = {"birth_dates": [bd(year=1980)]}
    unreadable = check_date_of_birth({"date_of_birth": "44 ani"}, listed)
    assert unreadable.result == U
    assert "'44 ani'" in unreadable.detail and "not understood" in unreadable.detail
    missing = check_date_of_birth({"date_of_birth": "N/A"}, listed)
    assert missing.detail.startswith("No date of birth in the file")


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


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("Afghan", M),  # demonym
        ("Pakistani/British", M),  # any of several nationalities
        ("British, Irish", X),
        ("Afgan", M),  # one typo, read approximately, may support a match
        ("Romanain", U),  # approximate only: never a confirmed mismatch
        ("British/Narnian", U),  # part unrecognised: never a confirmed mismatch
        ("N/A", U),
    ],
)
def test_country_rules_for_nationality_cells(given: str, expected: CheckResult) -> None:
    details = {"nationalities": ["AF"], "countries": ["PK"]}
    assert check_country({"country": given}, details).result == expected


def test_country_detail_says_when_reading_is_approximate() -> None:
    detail = check_country({"country": "Afgan"}, {"nationalities": ["AF"]}).detail
    assert "approx." in detail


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


@pytest.mark.parametrize(
    ("value", "codes"),
    [
        ("German", ["DE"]), ("GERMAN", ["DE"]), ("Swiss", ["CH"]), ("Croat", ["HR"]),
        ("Croata", ["HR"]), ("Croată", ["HR"]), ("Cehia", ["CZ"]), ("Elvetia", ["CH"]),
        ("Chinez", ["CN"]), ("Macedonian", ["MK"]), ("Bermudian", ["BM"]),
        ("UK", ["GB"]), ("Japan", ["JP"]), ("Canada", ["CA"]), ("român", ["RO"]),
        ("USA/Bulgarian", ["US", "BG"]), ("Bermudian/British", ["BM", "GB"]),
        ("British/Irish", ["GB", "IE"]), ("Romanian si Moldovan", ["RO", "MD"]),
        ("Bosnia and Herzegovina", ["BA"]), ("Trinidad and Tobago", ["TT"]),
        ("Palestine, State of", ["PS"]),
        ("Amercian", ["US"]), ("American/Hyngarian", ["US", "HU"]),
        ("Austrain", ["AT"]),  # transposition: Austrian, not Australian
        ("N/A", []), ("n.a.", []), ("-", []), ("", []),
        ("Korean", []), ("Congolese", []), ("Guinean", []),  # ambiguous: never guessed
        ("Narnia", []),
    ],
)  # fmt: skip
def test_read_countries(value: str, codes: list[str]) -> None:
    assert read_countries(value).codes == codes


def test_read_countries_separates_no_data_from_unrecognised() -> None:
    assert read_countries("N/A").empty
    assert read_countries("Narnia").unrecognised == ("Narnia",)
    reading = read_countries("Amercian")
    assert reading.matches[0].approximate
    assert not read_countries("American").matches[0].approximate


def test_demonyms_never_collide_with_another_country() -> None:
    """A demonym must not be the key of a different country's name."""
    _, _, names = _tables()
    for table in (DEMONYMS_EN, DEMONYMS_RO):
        for code, variants in table.items():
            for variant in variants:
                assert names[_key(variant)] == code, variant


def test_ambiguous_demonyms_are_not_in_the_tables() -> None:
    _, _, names = _tables()
    for value in AMBIGUOUS_DEMONYMS:
        assert frozenset(value.split()) not in names, value
