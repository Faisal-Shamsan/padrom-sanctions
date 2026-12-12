"""
Column mapping for batch uploads (ADR 0005, ADR 0009). Pure: no DB, no settings.

The API suggests a mapping from header names (English and Romanian); the user
confirms it in the UI. Mapping values are column indexes, so duplicate or blank
headers are not a problem.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from src.batch.cells import (
    FLAG_TEXT,
    Flag,
    SubjectKind,
    cannot_screen,
    looks_like_country,
    parse_name_cell,
)
from src.batch.schemas import BatchMapping, ColumnMapping, ContextColumn, SubjectGroup
from src.screening.countries import read_countries
from src.screening.evidence import is_no_data, parse_input_date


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


# ---------------------------------------------------------------------------
# Several subjects per row (ADR 0009)
# ---------------------------------------------------------------------------


@dataclass
class SubjectDraft:
    """A subject read from one row, before screening."""

    group_index: int
    ordinal: int
    fields: dict[str, Any]
    notes: list[str] = dataclass_field(default_factory=list)
    flags: list[Flag] = dataclass_field(default_factory=list)
    skip_reason: str | None = None

    @property
    def parse(self) -> dict[str, Any]:
        return {"notes": self.notes, "flags": [f.value for f in self.flags]}


def _cell(cells: list[str], index: int | None) -> str:
    if index is None or index >= len(cells):
        return ""
    return cells[index].strip()


def _group_drafts(
    cells: list[str], group: SubjectGroup, group_index: int, context: dict[str, str]
) -> list[SubjectDraft]:
    base = extract_fields(cells, group)
    raw_name = base.pop("name")
    role_cell = _cell(cells, group.role)
    if "entity_type" not in base and group.kind != SubjectKind.ANY:
        base["entity_type"] = group.kind.value
    shared = {
        **base,
        "group": group.label,
        "kind": group.kind.value,
        "original": raw_name,
        "context": context,
    }

    attribute_flags: list[Flag] = []
    dob = base.get("date_of_birth", "")
    if dob and not is_no_data(dob) and parse_input_date(dob) is None:
        attribute_flags.append(Flag.BIRTH_DATA_UNREADABLE)
    if read_countries(base.get("country")).unrecognised:
        attribute_flags.append(Flag.COUNTRY_UNRECOGNISED)

    parsed = parse_name_cell(raw_name, group.kind)
    if not parsed:
        attributes = [base.get(f, "") for f in ("record_id", "date_of_birth",
                                                 "country", "national_id")]  # fmt: skip
        if any(v and not is_no_data(v) for v in [*attributes, role_cell]):
            return [
                SubjectDraft(
                    group_index,
                    0,
                    {**shared, "name": "", "role": role_cell or None},
                    flags=[Flag.ATTRIBUTES_WITHOUT_NAME],
                    skip_reason=FLAG_TEXT[Flag.ATTRIBUTES_WITHOUT_NAME],
                )
            ]
        return []

    drafts = []
    for ordinal, name in enumerate(parsed):
        roles = [r for r in (role_cell, name.role) if r]
        flags = [*name.flags, *attribute_flags]
        # States do hold shares, so only a person's name is suspicious
        if group.kind != SubjectKind.ENTITY and looks_like_country(name.name):
            flags.append(Flag.NAME_IS_COUNTRY)
        problem = cannot_screen(name.name)
        if problem:
            flags.append(problem)
        drafts.append(
            SubjectDraft(
                group_index,
                ordinal,
                {**shared, "name": name.name, "role": "; ".join(roles) or None},
                notes=list(name.notes),
                flags=flags,
                skip_reason=FLAG_TEXT[problem] if problem else None,
            )
        )
    return drafts


def extract_subjects(cells: list[str], mapping: BatchMapping) -> list[SubjectDraft]:
    """Every subject of a row; a row with none gives one skipped draft so that
    it is still accounted for."""
    context = {c.label: _cell(cells, c.column) for c in mapping.context}
    drafts = [
        draft
        for index, group in enumerate(mapping.groups)
        for draft in _group_drafts(cells, group, index, context)
    ]
    if drafts:
        return drafts
    reason = (
        "Blank row"
        if not any(c.strip() for c in cells)
        else ("No name in the mapped column(s)")
    )
    return [
        SubjectDraft(
            0,
            0,
            {"name": "", "group": mapping.groups[0].label, "context": context},
            skip_reason=reason,
        )
    ]


def subject_key(fields: dict[str, Any], mapping: BatchMapping) -> str | None:
    """Record id, else the key context values plus the name (ADR 0009 §5)."""
    if fields.get("record_id"):
        return str(fields["record_id"])
    from src.review.priors import canonical

    context: dict[str, str] = fields.get("context") or {}
    parts = [context.get(c.label, "") for c in mapping.context if c.part_of_key]
    if not parts or not any(parts) or not fields.get("name"):
        return None
    return "ctx:" + "|".join(canonical(p) for p in [*parts, str(fields["name"])])


# Header phrases that name a group of subjects, checked in this order; a header
# that names an attribute (nationality, birth date) is never a group.
_GROUP_HEADERS: tuple[tuple[str, SubjectKind, tuple[str, ...]], ...] = (
    ("Executive", SubjectKind.PERSON, (
        "directori executivi", "director executiv", "board of management",
        "management board", "executive board", "executives", "executive",
        "executive directors", "conducere executiva", "comitet de directie",
    )),
    ("Board member", SubjectKind.PERSON, (
        "board", "board of directors", "board of director", "board members",
        "supervisory board", "consiliu de administratie", "consiliul de administratie",
        "consiliu de supraveghere", "consiliul de supraveghere", "administratori",
        "membrii board", "directors",
    )),
    ("Beneficial owner", SubjectKind.ANY, (
        "beneficial owner", "beneficial owners", "ultimate beneficial owner", "ubo",
        "beneficiar real", "beneficiari reali", "beneficiarul real",
    )),
    ("Shareholder", SubjectKind.ENTITY, (
        "actionari", "actionariat", "shareholders", "shareholder", "asociati",
        "owners", "parent company",
    )),
)  # fmt: skip
_COMPANY_HEADERS = frozenset({
    "reasigurator", "reasiguratori", "reinsurer", "reinsurers", "asigurator",
    "insurer", "company", "company name", "denumire societate", "legal name",
    "entity name", "societate",
})  # fmt: skip
_NOT_A_NAME = frozenset({
    "share", "procent", "pondere", "percentage", "nationalitate", "nationality",
    "cetatenie", "nastere", "birth", "contact",
})  # fmt: skip
_COUNTRY_WORDS = ("nationalit", "cetatenie", "citizenship", "country", "tara")
_BIRTH_WORDS = ("nastere", "nasterii", "birth", "dob")


def _contains(header: str, phrase: str) -> bool:
    return f" {phrase} " in f" {header} "


def _attribute(header: str) -> str | None:
    tokens = header.split()
    if any(t.startswith(w) for t in tokens for w in _COUNTRY_WORDS):
        return "country"
    if any(t in _BIRTH_WORDS or t.startswith("nastere") for t in tokens):
        return "date_of_birth"
    return None


def _group_of(header: str) -> tuple[str, SubjectKind] | None:
    if _attribute(header) or set(header.split()) & _NOT_A_NAME:
        return None
    for label, kind, phrases in _GROUP_HEADERS:
        if any(_contains(header, p) for p in phrases):
            return label, kind
    return None


def suggest_batch_mapping(headers: list[str]) -> BatchMapping:
    """Groups of people (board, executives, owners) when the headers show them,
    otherwise the single-subject suggestion of ADR 0005."""
    normalised = [normalise_header(h) for h in headers]
    found = [(i, g) for i, h in enumerate(normalised) if (g := _group_of(h))]
    if not any(kind == SubjectKind.PERSON for _, (_, kind) in found):
        return BatchMapping(
            groups=[SubjectGroup(**suggest_mapping(headers).model_dump())]
        )

    company = next((i for i, h in enumerate(normalised) if h in _COMPANY_HEADERS), None)
    starts = sorted([i for i, _ in found] + ([company] if company is not None else []))
    groups: list[SubjectGroup] = []
    seen_labels: set[str] = set()
    for index, (label, kind) in found:
        if label in seen_labels:
            continue
        seen_labels.add(label)
        following = [s for s in starts if s > index]
        end = following[0] if following else len(normalised)
        attributes: dict[str, int] = {}
        for column in range(index + 1, end):
            attribute = _attribute(normalised[column])
            if attribute and attribute not in attributes:
                attributes[attribute] = column
        groups.append(
            SubjectGroup(label=label, kind=kind, full_name=index, **attributes)
        )

    order = ["Board member", "Executive", "Beneficial owner", "Shareholder"]
    groups.sort(key=lambda g: order.index(g.label))
    context: list[ContextColumn] = []
    if company is not None:
        groups.append(SubjectGroup(label="Company", kind=SubjectKind.ENTITY,
                                   full_name=company))  # fmt: skip
        context.append(
            ContextColumn(
                column=company,
                label=headers[company].strip() or "Company",
                part_of_key=True,
            )  # fmt: skip
        )
    return BatchMapping(groups=groups, context=context)
