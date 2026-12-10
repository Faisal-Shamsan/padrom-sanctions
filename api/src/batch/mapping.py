"""
Column mapping for batch uploads (ADR 0005). Pure: no DB, no settings.

The API suggests a mapping from header names (English and Romanian); the user
confirms it in the UI. Mapping values are column indexes, so duplicate or blank
headers are not a problem.
"""

import hashlib
import re
import unicodedata
from typing import Any

from src.batch.schemas import ColumnMapping


def normalise_header(header: str) -> str:
    """Lowercase, strip diacritics/punctuation: 'Data Nașterii' -> 'data nasterii'."""
    decomposed = unicodedata.normalize("NFKD", header)
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_only.lower()).strip()


def header_signature(headers: list[str]) -> str:
    """Stable fingerprint of a file layout, used to reuse a previous mapping."""
    joined = "\x1f".join(normalise_header(h) for h in headers)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


# Normalised header text -> mapping field. Order of fields matters only when a
# header would match several (it never should).
_SYNONYMS: dict[str, frozenset[str]] = {
    "full_name": frozenset({
        "name", "full name", "nume complet", "nume si prenume", "nume prenume",
        "denumire", "denumire client", "denumire firma", "denumire societate",
        "denumire partener", "client", "nume client", "asigurat", "nume asigurat",
        "contractant", "beneficiar", "counterparty", "counterparty name", "company",
        "company name", "legal name", "partener", "nume partener", "furnizor",
        "entity name", "customer name", "insured", "policyholder", "policy holder",
    }),
    "first_name": frozenset({
        "first name", "firstname", "given name", "given names", "forename",
        "prenume",
    }),
    "last_name": frozenset({
        "last name", "lastname", "surname", "family name", "nume de familie",
    }),
    "record_id": frozenset({
        "id", "cod client", "client id", "customer id", "external id", "reference",
        "ref", "nr polita", "numar polita", "policy number", "policy no", "polita",
        "cod partener", "cod", "nr crt", "record id",
    }),
    "entity_type": frozenset({
        "tip persoana", "tip client", "tip", "type", "entity type", "client type",
        "pf pj", "tip entitate", "person type",
    }),
    "date_of_birth": frozenset({
        "data nasterii", "data nastere", "data de nastere", "date of birth", "dob",
        "birth date", "birthdate",
    }),
    "country": frozenset({
        "tara", "country", "cetatenie", "nationality", "nationalitate",
        "tara rezidenta", "tara de rezidenta", "country of residence",
        "jurisdiction",
    }),
    "national_id": frozenset({
        "cnp", "cui", "cif", "cnp cui", "cui cnp", "cnp cif", "cod fiscal",
        "cod unic de inregistrare",
        "cod identificare fiscala", "national id", "tax id", "id number",
        "nr inregistrare", "numar de inregistrare", "registration number",
        "personal number", "vat number",
    }),
}  # fmt: skip


def suggest_mapping(headers: list[str]) -> ColumnMapping:
    normalised = [normalise_header(h) for h in headers]
    found: dict[str, int] = {}
    for index, header in enumerate(normalised):
        for field, synonyms in _SYNONYMS.items():
            if field not in found and header in synonyms:
                found[field] = index
                break

    # Romanian "Nume" is the surname when a "Prenume" column exists, otherwise
    # it usually holds the whole name.
    if "nume" in normalised:
        nume = normalised.index("nume")
        if "first_name" in found and "last_name" not in found:
            found["last_name"] = nume
        elif "full_name" not in found and "first_name" not in found:
            found["full_name"] = nume

    # A complete name source wins: never suggest both a full name and parts
    if "full_name" in found and ("first_name" in found or "last_name" in found):
        if "first_name" in found and "last_name" in found:
            del found["full_name"]
        else:
            found.pop("first_name", None)
            found.pop("last_name", None)
    elif ("first_name" in found) != ("last_name" in found):
        found.pop("first_name", None)
        found.pop("last_name", None)

    return ColumnMapping(**found)


_PERSON_VALUES = frozenset({
    "pf", "persoana fizica", "fizica", "person", "individual", "natural person",
    "p", "f", "i",
})  # fmt: skip
_ENTITY_VALUES = frozenset({
    "pj", "persoana juridica", "juridica", "company", "entity", "legal entity",
    "legal person", "organisation", "organization", "j", "c", "e",
})  # fmt: skip


def entity_type_from_value(value: str) -> str:
    """Map a free-text type (PF/PJ, person/company...) to PERSON, ENTITY or ''."""
    normalised = normalise_header(value)
    if normalised in _PERSON_VALUES:
        return "PERSON"
    if normalised in _ENTITY_VALUES:
        return "ENTITY"
    return ""


def extract_fields(cells: list[str], mapping: ColumnMapping) -> dict[str, Any]:
    """
    Reduce a row to its mapped fields; "name" is what gets screened.

    Only mapped columns are kept — everything else in the row is discarded
    (data minimisation, ADR 0005).
    """

    def cell(index: int | None) -> str:
        if index is None or index >= len(cells):
            return ""
        return cells[index].strip()

    if mapping.full_name is not None:
        name = cell(mapping.full_name)
    else:
        name = " ".join(
            p for p in (cell(mapping.first_name), cell(mapping.last_name)) if p
        )

    fields: dict[str, Any] = {"name": name}
    for field in ("record_id", "date_of_birth", "country", "national_id"):
        index = getattr(mapping, field)
        if index is not None:
            fields[field] = cell(index)
    if mapping.entity_type is not None:
        raw = cell(mapping.entity_type)
        fields["entity_type_raw"] = raw
        fields["entity_type"] = entity_type_from_value(raw)
    return fields
