"""
Reading names out of spreadsheet cells (ADR 0009). Pure: no DB, no settings.

A counterparty file's name cell often holds more than a name: a role
("Name - CEO"), a title ("Prof. Dr."), "SURNAME, Given names", several people,
or stray data ("Name 2002 Swiss Switzerland"). This module turns a cell into
the names to screen and records every change, so the report can show both the
original cell and exactly what was screened.

The rules are conservative: a comma never splits a cell, and a role is only
split off when the role side contains a known role word. When a rule does not
clearly apply, the text is left as it is.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum

from src.batch.lexicon import (
    HONORIFICS,
    PREFIX_WORDS,
    ROLE_ACRONYMS,
    ROLE_WORDS,
    SENTENCE_WORDS,
)
from src.screening.countries import country_code
from src.screening.evidence import is_no_data


class SubjectKind(StrEnum):
    PERSON = "PERSON"
    ENTITY = "ENTITY"
    ANY = "ANY"  # unknown: only the rules that are safe for both apply


class Flag(StrEnum):
    """Data-quality flags (ADR 0009 section 4)."""

    NAME_IS_COUNTRY = "name_is_country"
    NAME_HAS_NO_LETTERS = "name_has_no_letters"
    ATTRIBUTES_WITHOUT_NAME = "attributes_without_name"
    NAME_CLEANED = "name_cleaned"
    FREE_TEXT = "free_text"
    BIRTH_DATA_UNREADABLE = "birth_data_unreadable"
    COUNTRY_UNRECOGNISED = "country_unrecognised"
    DUPLICATE_SUBJECT = "duplicate_subject"


FLAG_TEXT: dict[Flag, str] = {
    Flag.NAME_IS_COUNTRY: (
        "The name cell holds a country or nationality only: possibly a column shift"
    ),
    Flag.NAME_HAS_NO_LETTERS: "The name cell has no letters",
    Flag.ATTRIBUTES_WITHOUT_NAME: (
        "The group's other columns have values but its name cell is empty"
    ),
    Flag.NAME_CLEANED: "Text that is not part of the name was removed",
    Flag.FREE_TEXT: "The cell reads as a sentence rather than a name",
    Flag.BIRTH_DATA_UNREADABLE: "The birth date or year was not understood",
    Flag.COUNTRY_UNRECOGNISED: "The country or nationality was not recognised",
    Flag.DUPLICATE_SUBJECT: "The same name appears more than once in the file",
}

# A cell this long that also has a sentence word is flagged as free text
FREE_TEXT_WORDS = 6
_LABEL_FILLER = frozenset({"company", "of", "the", "a", "an"})

_SPACE = re.compile(r"[ \t  -​  　]+")
_DASH = re.compile(r"\s+[-–—]\s+")  # spaces required: Karuth-Zelle stays
_TRAILING_PARENS = re.compile(r"^(?P<name>.*?)\s*\((?P<inner>[^()]*)\)\s*$")
_HAS_DIGIT = re.compile(r"\d")
_LETTER = re.compile(r"[^\W\d_]")
_EDGE_PUNCT = " \t,;:-–—"  # not ".": "d.d." must keep its dots

# Strong separators split any cell; weak ones only the name part of a person
# cell, after the role is taken off ("Board for Property & Casualty").
_SPLIT_STRONG = re.compile(r"\s*(?:\n|;)\s*")
_SPLIT_PEOPLE = re.compile(r"\s+(?:/|&|and|și|şi|si)\s+", re.I)
_FORMER = re.compile(
    r"^\(?\s*(?:ex|former(?:ly)?|f/?k/?a|fost[aă]?)[\s.:]+(?P<name>.+?)\s*\)?$", re.I
)


@dataclass(frozen=True)
class ParsedName:
    name: str  # what is screened
    original: str  # the whole cell, as in the file
    role: str | None = None
    notes: tuple[str, ...] = ()
    flags: tuple[Flag, ...] = field(default=())


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _words(text: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", _fold(text)).split()


def _has_role_word(text: str, words: frozenset[str] = ROLE_WORDS) -> bool:
    return any(w in words for w in _words(text))


def _starts_with_role(text: str) -> bool:
    found = _words(text)
    return bool(found) and found[0] in ROLE_WORDS


def _tidy(text: str) -> str:
    return _SPACE.sub(" ", text).strip(_EDGE_PUNCT + " ")


def _role_prefix(text: str) -> tuple[str, str | None]:
    """'Chairman of the board: Name' -> ('Name', 'Chairman of the board')."""
    if ":" not in text:
        return text, None
    left, right = text.split(":", 1)
    if right.strip() and _has_role_word(left, PREFIX_WORDS):
        return right, _tidy(left)
    return text, None


def _role_after_dash(text: str) -> tuple[str, str | None]:
    """'Name - CEO' -> ('Name', 'CEO'); 'Alfa - Beta SRL' is left alone."""
    parts = _DASH.split(text, maxsplit=1)
    if len(parts) != 2 or not parts[0].strip():
        return text, None
    left, right = parts[0].strip(), parts[1].strip()
    if _has_role_word(right) or right[:1].islower():
        return left, _tidy(right)
    # "Ultimate parent - Alfa Holdings": the label is on the left
    left_words = _words(left)
    if (
        right
        and left_words
        and all(w in PREFIX_WORDS or w in _LABEL_FILLER for w in left_words)
    ):
        return right, _tidy(left)
    return text, None


def _role_in_parens(text: str) -> tuple[str, str | None]:
    """'Name (CEO)' -> ('Name', 'CEO'), only when the brackets hold a role."""
    m = _TRAILING_PARENS.match(text)
    if m and m["name"].strip() and _has_role_word(m["inner"]):
        return m["name"], _tidy(m["inner"])
    return text, None


def _comma(text: str, notes: list[str]) -> tuple[str, str | None]:
    """'Name, Chairman' -> role; 'SURNAME, Given names' -> one name."""
    if "," not in text:
        return text, None
    first, *rest = [p.strip() for p in text.split(",")]
    if first and rest and all(_starts_with_role(p) for p in rest if p):
        return first, _tidy(", ".join(p for p in rest if p))
    if len(rest) == 1 and first and rest[0]:
        surname, given = first, rest[0]
        if len(surname.split()) <= 3 and len(given.split()) <= 4:
            notes.append(
                f"Written as 'Surname, Given names': read as {given} {surname}"
            )
            return f"{given} {surname}", None
    return text, None


def _honorifics(text: str, notes: list[str]) -> str:
    tokens = text.split()
    removed: list[str] = []
    while len(tokens) > 1 and _fold(tokens[0]).strip(".") in HONORIFICS:
        removed.append(tokens.pop(0))
    if removed:
        notes.append(f"Title {' '.join(removed)!r} removed")
    return " ".join(tokens)


def _trailing_role_acronym(text: str) -> tuple[str, str | None]:
    """'Name CEO' -> ('Name', 'CEO')."""
    tokens = text.split()
    if len(tokens) > 2 and _fold(tokens[-1]).strip(".") in ROLE_ACRONYMS:
        return " ".join(tokens[:-1]), tokens[-1]
    return text, None


def _junk(text: str, notes: list[str], flags: list[Flag]) -> str:
    """'Given SURNAME 2002 Swiss Switzerland' -> 'Given SURNAME'.

    Tokens with digits are removed. Trailing country words are removed only
    when such junk was found, because some surnames are country words."""
    tokens = text.split()
    kept = [t for t in tokens if not _HAS_DIGIT.search(t)]
    if len(kept) == len(tokens) or not kept:
        return text
    while len(kept) > 2 and country_code(kept[-1].strip(_EDGE_PUNCT)):
        kept.pop()
    cleaned = " ".join(kept)
    removed = " ".join(t for t in tokens if t not in cleaned.split())
    notes.append(f"Removed {removed!r}, which is not part of a name")
    flags.append(Flag.NAME_CLEANED)
    return cleaned


def _person_name(
    text: str, original: str, roles: list[str], notes: list[str]
) -> ParsedName | None:
    notes = list(notes)
    roles = list(roles)
    flags: list[Flag] = []
    text = _honorifics(_tidy(text), notes)
    text, role = _comma(text, notes)
    if role:
        roles.append(role)
    text = _honorifics(_tidy(text), notes)  # "Moresco, Chairman" after "Mr."
    text, role = _trailing_role_acronym(text)
    if role:
        roles.append(role)
    text = _tidy(_junk(text, notes, flags))
    return _finish(text, original, roles, notes, flags)


def _finish(
    text: str, original: str, roles: list[str], notes: list[str], flags: list[Flag]
) -> ParsedName | None:
    text = _tidy(text)
    if not text:
        return None
    if roles:
        notes.insert(0, f"Role {'; '.join(roles)!r} separated from the name")
    words = _words(text)
    if len(words) > FREE_TEXT_WORDS and any(w in SENTENCE_WORDS for w in words):
        flags.append(Flag.FREE_TEXT)
    return ParsedName(
        name=text,
        original=original,
        role="; ".join(roles) or None,
        notes=tuple(notes),
        flags=tuple(flags),
    )


def _parse_part(part: str, original: str, kind: SubjectKind) -> list[ParsedName]:
    notes: list[str] = []
    roles: list[str] = []
    text = _tidy(part)
    if m := _FORMER.match(text):
        text = m["name"]
        notes.append("Former name (written as 'ex ...')")
    for step in (_role_prefix, _role_after_dash):
        text, role = step(text)
        if role:
            roles.append(role)
    if kind != SubjectKind.PERSON:
        found = _finish(text, original, roles, notes, [])
        return [found] if found else []

    text, role = _role_in_parens(text)
    if role:
        roles.append(role)
    people = [p for p in _SPLIT_PEOPLE.split(text) if p.strip()]
    parsed = [_person_name(p, original, roles, notes) for p in people]
    return [p for p in parsed if p is not None]


def parse_name_cell(cell: str | None, kind: SubjectKind) -> list[ParsedName]:
    """The names in one cell, in order. Empty and "N/A" cells give none."""
    original = (cell or "").strip()
    if is_no_data(original):
        return []
    names = [
        name
        for part in _SPLIT_STRONG.split(original)
        if part.strip()
        for name in _parse_part(part, original, kind)
    ]
    if len(names) > 1:
        names = [
            ParsedName(
                name=p.name,
                original=p.original,
                role=p.role,
                notes=(f"One of {len(names)} names in the cell", *p.notes),
                flags=p.flags,
            )
            for p in names
        ]
    return names


def cannot_screen(name: str) -> Flag | None:
    """A reason not to screen a parsed name at all."""
    return None if _LETTER.search(name) else Flag.NAME_HAS_NO_LETTERS


def looks_like_country(name: str) -> bool:
    """The whole name is a country or nationality ("German"): usually a column
    shift. Still screened, because "Jordan" or "Georgia" can be a real name."""
    return len(name.split()) <= 3 and country_code(name) is not None
