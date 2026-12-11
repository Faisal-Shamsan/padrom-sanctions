"""
Secondary identifiers parsed from list entries (ADR 0008).

`details` is stored as JSONB on sanction_entry and snapshotted onto each hit:

    {
      "birth_dates": [{"date": "1957-01-01" | null, "year": 1957 | null,
                       "month": 1 | null, "year_from": null, "year_to": null,
                       "circa": false}, ...],
      "nationalities": ["AF", ...],   # ISO alpha-2, citizenship
      "countries": ["PK", ...]        # ISO alpha-2, birth place / address
    }

Only what the source states is recorded; nothing is inferred.
"""

import xml.etree.ElementTree as ET
from datetime import date
from typing import Any, TypedDict

from src.screening.countries import country_code


class BirthDate(TypedDict):
    date: str | None  # full ISO date when the source gives one
    year: int | None
    month: int | None
    year_from: int | None
    year_to: int | None
    circa: bool


class EntryDetails(TypedDict):
    birth_dates: list[BirthDate]
    nationalities: list[str]
    countries: list[str]


def _int(value: str | None) -> int | None:
    try:
        number = int((value or "").strip())
    except ValueError:
        return None
    return number or None


def _iso_date(value: str | None) -> str | None:
    try:
        return date.fromisoformat((value or "").strip()[:10]).isoformat()
    except ValueError:
        return None


def _birth_date(
    *,
    full: str | None,
    year: int | None,
    month: int | None,
    year_from: int | None,
    year_to: int | None,
    circa: bool,
) -> BirthDate | None:
    full_date = _iso_date(full)
    if full_date:
        year = year or int(full_date[:4])
        month = month or int(full_date[5:7])
    if not (full_date or year or year_from or year_to):
        return None
    return BirthDate(
        date=full_date,
        year=year,
        month=month,
        year_from=year_from,
        year_to=year_to,
        circa=circa,
    )


def _unique(values: list[str | None]) -> list[str]:
    return list(dict.fromkeys(v for v in values if v))


def eu_details(entity: ET.Element, ns: str) -> tuple[str | None, EntryDetails]:
    """(EU reference number, details) of a <sanctionEntity>."""

    def tag(name: str) -> str:
        return f"{{{ns}}}{name}" if ns else name

    birth_dates: list[BirthDate] = []
    for b in entity.iter(tag("birthdate")):
        parsed = _birth_date(
            full=b.get("birthdate"),
            year=_int(b.get("year")),
            month=_int(b.get("monthOfYear")),
            year_from=_int(b.get("yearRangeFrom")),
            year_to=_int(b.get("yearRangeTo")),
            circa=b.get("circa") == "true",
        )
        if parsed:
            birth_dates.append(parsed)

    nationalities = _unique(
        [_code(c.get("countryIso2Code")) for c in entity.iter(tag("citizenship"))]
    )
    countries = _unique(
        [_code(b.get("countryIso2Code")) for b in entity.iter(tag("birthdate"))]
        + [_code(a.get("countryIso2Code")) for a in entity.iter(tag("address"))]
    )
    reference = (entity.get("euReferenceNumber") or "").strip() or None
    return reference, EntryDetails(
        birth_dates=birth_dates, nationalities=nationalities, countries=countries
    )


def _code(value: str | None) -> str | None:
    """EU files use ISO alpha-2 ('00' = unknown)."""
    text = (value or "").strip().upper()
    return text if len(text) == 2 and text.isalpha() else None


def un_details(element: ET.Element) -> tuple[str | None, EntryDetails]:
    """(UN reference number, details) of an <INDIVIDUAL> or <ENTITY>."""
    birth_dates: list[BirthDate] = []
    for d in element.iter("INDIVIDUAL_DATE_OF_BIRTH"):
        kind = (d.findtext("TYPE_OF_DATE") or "").strip().upper()
        parsed = _birth_date(
            full=d.findtext("DATE"),
            year=_int(d.findtext("YEAR")),
            month=None,
            year_from=_int(d.findtext("FROM_YEAR")),
            year_to=_int(d.findtext("TO_YEAR")),
            circa=kind == "APPROXIMATELY",
        )
        if parsed:
            birth_dates.append(parsed)

    def names(path: str) -> list[str | None]:
        return [country_code(v.text) for v in element.findall(path) if v.text]

    nationalities = _unique(names("NATIONALITY/VALUE"))
    countries = _unique(
        names("INDIVIDUAL_PLACE_OF_BIRTH/COUNTRY")
        + names("INDIVIDUAL_ADDRESS/COUNTRY")
        + names("ENTITY_ADDRESS/COUNTRY")
    )
    reference = (element.findtext("REFERENCE_NUMBER") or "").strip() or None
    return reference, EntryDetails(
        birth_dates=birth_dates, nationalities=nationalities, countries=countries
    )


def as_json(details: EntryDetails) -> dict[str, Any]:
    return dict(details)
