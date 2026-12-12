"""Normaliser (ADR 0007, ADR 0010): diacritics, acronyms, legal forms, titles."""

import pytest

from src.review.priors import subject_for
from src.screening.matcher import fold, normalise


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Romanian diacritics: comma-below and legacy cedilla forms agree
        ("Ștefan Țăranu", "stefan taranu"),
        ("Ştefan Ţăranu", "stefan taranu"),
        ("Andrej PARŠIN", "andrej parsin"),
        # Letters NFKD does not decompose
        ("Łukasz Øster-Straße", "lukasz oster strasse"),
        # Dotted acronyms collapse, then legal forms at either end go
        ("S.C. Petrocom Invest S.R.L.", "petrocom invest"),
        ("Petrocom Invest SRL", "petrocom invest"),
        ("NORTHERN STAR TRADING, L.L.C.", "northern star trading"),
        ("Black Sea Shipping Co.", "black sea shipping"),
        ("Black Sea Shipping Company", "black sea shipping"),
        ("Joint Stock Company Rosoboronexport", "rosoboronexport"),
        ("Societatea pe acțiuni Foo Bar", "foo bar"),
        ("V.V. Tikhomirov JSC", "vv tikhomirov"),
        # Legal forms in the middle are kept
        ("Alpha SRL Beta", "alpha srl beta"),
        # A name is never stripped to nothing
        ("SRL", "srl"),
        ("Co Ltd", "co"),
        # Honorifics and titles at the start go (ADR 0010), repeatedly
        ("Prof. Dr. Ion Exemplu", "ion exemplu"),
        ("Mr. Ion Exemplu", "ion exemplu"),
        ("Dr Ion Exemplu", "ion exemplu"),
        ("Dl. Ion Exemplu", "ion exemplu"),
        ("Dna Ana Exemplu", "ana exemplu"),
        ("Dipl.-Ing. Ana Exemplu", "ana exemplu"),
        # ...but not in the middle, and never down to nothing
        ("Ion Dr Exemplu", "ion dr exemplu"),
        ("Dr.", "dr"),
        # Formatting
        ("  Ivan   Petrovich  KOZLOV. ", "ivan petrovich kozlov"),
        ("Ivan_Kozlov", "ivan kozlov"),
        ("!!!", ""),
    ],
)
def test_normalise(raw: str, expected: str) -> None:
    assert normalise(raw) == expected


def test_fold_lowercases_and_strips_marks() -> None:
    assert fold("ÂÎȘȚĂ âîșță") == "aista aista"


def test_query_and_list_spellings_meet() -> None:
    variants = [
        "S.C. Petrocom Invest S.R.L.",
        "SC PETROCOM INVEST SRL",
        "Petrocom Invest",
    ]
    assert len({normalise(v) for v in variants}) == 1


def test_subject_identity_is_independent_of_the_matching_normaliser() -> None:
    """Changing how names match must not change who a counterparty is (ADR 0007)."""
    # The v1 canonical form keeps diacritics and legal forms; frozen on purpose
    with_form = subject_for("C-1", {"name": "Petrocom Invest SRL"})
    without_form = subject_for("C-1", {"name": "Petrocom Invest"})
    assert with_form.hash != without_form.hash
    # Golden value: the v1 canonical form of {"name": "ștefan pop"}. If this
    # changes, every stored subject_hash stops matching and all earlier
    # decisions silently stop carrying over.
    golden = "0af90ddc919f8ac3179bec585d7622cafcd79c5e2c6caee6ad66cf89d1ec789a"
    assert subject_for("C-1", {"name": "Ștefan  POP."}).hash == golden
