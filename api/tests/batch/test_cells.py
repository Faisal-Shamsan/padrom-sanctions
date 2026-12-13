"""Name-cell parsing (ADR 0009). Synthetic names in the shapes real files use."""

import pytest

from src.batch.cells import (
    Flag,
    SubjectKind,
    cannot_screen,
    looks_like_country,
    parse_name_cell,
)

P, E, A = SubjectKind.PERSON, SubjectKind.ENTITY, SubjectKind.ANY


def names(cell: str, kind: SubjectKind = P) -> list[str]:
    return [p.name for p in parse_name_cell(cell, kind)]


def roles(cell: str, kind: SubjectKind = P) -> list[str | None]:
    return [p.role for p in parse_name_cell(cell, kind)]


@pytest.mark.parametrize(
    ("cell", "name", "role"),
    [
        ("Ion Exemplu - CEO", "Ion Exemplu", "CEO"),
        ("Ion Exemplu – Deputy CEO", "Ion Exemplu", "Deputy CEO"),
        ("Ion Exemplu (CUO)", "Ion Exemplu", "CUO"),
        ("Mr. Ion Exemplu, Chairman ", "Ion Exemplu", "Chairman"),
        ("Chairman of the supervisory board: Prof Ion Exemplu", "Ion Exemplu",
         "Chairman of the supervisory board"),
        ("Ana Exemplu - Member of the Executive Board for Property & Casualty",
         "Ana Exemplu", "Member of the Executive Board for Property & Casualty"),
        ("Ana Exemplu - Staff representative", "Ana Exemplu", "Staff representative"),
        ("Dr. Ana Exemplu - Independent management consultant", "Ana Exemplu",
         "Independent management consultant"),
        ("Ion Exemplu CFO", "Ion Exemplu", "CFO"),
    ],
)  # fmt: skip
def test_role_is_separated_from_a_person_name(cell: str, name: str, role: str) -> None:
    [parsed] = parse_name_cell(cell, P)
    assert (parsed.name, parsed.role) == (name, role)
    assert parsed.original == cell.strip()
    assert any("separated" in n for n in parsed.notes)


@pytest.mark.parametrize(
    ("cell", "name"),
    [
        ("Dr. Ana Exemplu", "Ana Exemplu"),
        ("Prof. Dr. Ion P. Exemplu", "Ion P. Exemplu"),
        ("Dr Ana Exemplu-Model", "Ana Exemplu-Model"),  # hyphenated surname kept
        ("Dl. Ion Exemplu", "Ion Exemplu"),
        ("Dna Ana Exemplu", "Ana Exemplu"),
        ("Mr. Ion Exemplu ", "Ion Exemplu"),
        ("Dr.", "Dr."),  # never stripped to nothing
    ],
)
def test_titles_are_removed(cell: str, name: str) -> None:
    assert names(cell) == [name]


@pytest.mark.parametrize(
    ("cell", "name"),
    [
        ("Exemplu, Ana Maria", "Ana Maria Exemplu"),
        ("Dr. Exemplu, Ion Vasile", "Ion Vasile Exemplu"),
        ("EXEMPLU-MODEL, Ion", "Ion EXEMPLU-MODEL"),
    ],
)
def test_surname_comma_given_is_one_person(cell: str, name: str) -> None:
    [parsed] = parse_name_cell(cell, P)
    assert parsed.name == name
    assert parsed.role is None
    assert any("Surname, Given" in n for n in parsed.notes)


def test_a_comma_never_splits_a_cell() -> None:
    assert len(parse_name_cell("Exemplu, Ana", P)) == 1
    assert len(parse_name_cell("Alfa Holdings, Inc., Wilmington", E)) == 1


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("Ana Exemplu & Dan Model", ["Ana Exemplu", "Dan Model"]),
        ("Ana Exemplu and Dan Model", ["Ana Exemplu", "Dan Model"]),
        ("Ana Exemplu și Dan Model", ["Ana Exemplu", "Dan Model"]),
        ("Ana Exemplu / Dan Model", ["Ana Exemplu", "Dan Model"]),
        ("Ana Exemplu; Dan Model", ["Ana Exemplu", "Dan Model"]),
        ("Ana Exemplu\nDan Model - CFO", ["Ana Exemplu", "Dan Model"]),
    ],
)
def test_several_people_in_one_cell(cell: str, expected: list[str]) -> None:
    parsed = parse_name_cell(cell, P)
    assert [p.name for p in parsed] == expected
    assert all(p.notes[0] == "One of 2 names in the cell" for p in parsed)


def test_role_belongs_to_its_own_person_only() -> None:
    assert roles("Ana Exemplu\nDan Model - CFO") == [None, "CFO"]


def test_junk_after_a_name_is_removed_and_flagged() -> None:
    [parsed] = parse_name_cell("Ion EXEMPLU 2002 Swiss Switzerland", P)
    assert parsed.name == "Ion EXEMPLU"
    assert Flag.NAME_CLEANED in parsed.flags
    assert "2002 Swiss Switzerland" in parsed.notes[-1]
    [dated] = parse_name_cell("Jean-Ion EXEMPLU Jul-20 French Switzerland", P)
    assert dated.name == "Jean-Ion EXEMPLU"


def test_country_words_stay_without_junk() -> None:
    """Some surnames are country words; they are only removed beside junk."""
    assert names("Ana Maria Jordan") == ["Ana Maria Jordan"]


@pytest.mark.parametrize(
    ("cell", "name", "role"),
    [
        ("Ultimate parent company: Alfa Holdings Limited", "Alfa Holdings Limited",
         "Ultimate parent company"),
        ("Immediate shareholder: Beta Group Ltd.", "Beta Group Ltd.",
         "Immediate shareholder"),
        ("Gamma Trust (Guernsey) Limited - is the trustee of the Delta EBT",
         "Gamma Trust (Guernsey) Limited", "is the trustee of the Delta EBT"),
        ("Delta banka d.d. - fiduciary account", "Delta banka d.d.",
         "fiduciary account"),
    ],
)  # fmt: skip
def test_entity_labels_and_descriptions(cell: str, name: str, role: str) -> None:
    [parsed] = parse_name_cell(cell, E)
    assert (parsed.name, parsed.role) == (name, role)


@pytest.mark.parametrize(
    "cell",
    [
        "Alfa - Beta SRL",  # a company name with a dash, not a role
        "Alfa Holdings (Ireland) Ltd",  # brackets are part of company names
        "Triglav Re, d.d.",  # dots of the legal form kept
        "Omega Europe SA/NV",  # a slash inside a legal form
        "Alfa and Omega Trading SRL",  # "and" inside a company name
    ],
)
def test_entity_names_are_left_intact(cell: str) -> None:
    assert names(cell, E) == [cell]


def test_former_name_is_screened_too() -> None:
    parsed = parse_name_cell("Alfa Re \n( ex Beta Re)", E)
    assert [p.name for p in parsed] == ["Alfa Re", "Beta Re"]
    assert "Former name" in parsed[1].notes[-1]


def test_any_kind_applies_only_rules_safe_for_both() -> None:
    assert names("Ion Exemplu - CEO", A) == ["Ion Exemplu"]
    assert names("Exemplu, Ana", A) == ["Exemplu, Ana"]  # no inversion
    assert names("Dr. Ana Exemplu", A) == ["Dr. Ana Exemplu"]  # left to matching
    assert names("Alfa & Beta SRL", A) == ["Alfa & Beta SRL"]  # no weak splits


def test_sentence_is_flagged_as_free_text() -> None:
    [parsed] = parse_name_cell(
        "Alfa operates on a mutual basis, meaning its shareholders are clients", E
    )
    assert Flag.FREE_TEXT in parsed.flags


@pytest.mark.parametrize("cell", ["", "   ", "N/A", "n/a", "-"])
def test_empty_cells_give_no_names(cell: str) -> None:
    assert parse_name_cell(cell, P) == []


def test_name_checks() -> None:
    assert cannot_screen("1954") == Flag.NAME_HAS_NO_LETTERS
    assert cannot_screen("Ion Exemplu") is None
    assert looks_like_country("German")
    assert looks_like_country("Cehia")
    assert not looks_like_country("Ion Exemplu")
