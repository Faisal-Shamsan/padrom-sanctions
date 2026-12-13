"""Unit tests for the screening matcher (no DB required)."""

import random
import uuid

import pytest

from src.screening.matcher import (
    IndexedEntry,
    NameIndex,
    composite_score,
    normalise,
)
from src.screening.models import MatchedNameKind

THRESHOLD = 0.85


def _entry(
    external_id: str = "TEST-001",
    source_list: str = "EU",
    entity_type: str = "PERSON",
) -> IndexedEntry:
    return IndexedEntry(
        entry_id=uuid.uuid4(),
        source_list=source_list,
        external_id=external_id,
        entity_type=entity_type,
        primary_name="",
    )


def _index(*entries: tuple[str, list[str]]) -> NameIndex:
    return NameIndex.from_rows(
        (_entry(f"E-{i}"), primary, aliases)
        for i, (primary, aliases) in enumerate(entries)
    )


class TestNormalise:
    def test_lowercases(self) -> None:
        assert normalise("JOHN DOE") == "john doe"

    def test_strips_punctuation(self) -> None:
        # Punctuation is replaced with spaces, then whitespace is collapsed + stripped
        assert normalise("O'Brien, Jr.") == "o brien jr"

    def test_collapses_whitespace(self) -> None:
        assert normalise("  John   Doe  ") == "john doe"


class TestNameIndex:
    def test_exact_match_on_primary_name(self) -> None:
        outcome = _index(("Viktor Bout", [])).match("viktor bout", THRESHOLD)
        assert len(outcome.hits) == 1
        hit = outcome.hits[0]
        assert hit.score == 1.0
        assert hit.matched_name == "Viktor Bout"
        assert hit.matched_name_kind == MatchedNameKind.PRIMARY

    def test_exact_match_on_alias(self) -> None:
        index = _index(("Viktor Anatolyevich Bout", ["Viktor Bout", "Victor Bout"]))
        hit = index.match("victor bout", THRESHOLD).hits[0]
        assert hit.score == 1.0
        assert hit.matched_name == "Victor Bout"
        assert hit.matched_name_kind == MatchedNameKind.ALIAS

    def test_fuzzy_hit_above_threshold(self) -> None:
        outcome = _index(("Viktor Bout", [])).match("viktor baut", THRESHOLD)
        assert len(outcome.hits) == 1
        assert outcome.hits[0].score >= THRESHOLD

    def test_below_threshold_has_no_hits_but_records_best_score(self) -> None:
        outcome = _index(("Viktor Bout", [])).match("john smith", THRESHOLD)
        assert outcome.hits == []
        assert 0.0 < outcome.best_score < THRESHOLD
        assert outcome.best_score == composite_score(
            "john smith", "viktor bout", person=True
        )

    def test_empty_index_returns_no_hits(self) -> None:
        outcome = _index().match("viktor bout", THRESHOLD)
        assert outcome.hits == []
        assert outcome.best_score == 0.0

    def test_returns_every_entry_above_threshold_ranked(self) -> None:
        index = _index(
            ("John Smith", []),
            ("Viktor Bout", []),
            ("Viktor Baut", []),
        )
        outcome = index.match("viktor bout", THRESHOLD)
        assert [h.matched_name for h in outcome.hits] == ["Viktor Bout", "Viktor Baut"]
        assert outcome.hits[0].score > outcome.hits[1].score

    def test_reordered_person_name_is_a_hit(self) -> None:
        """ADR 0010: word order is ignored for persons on the list."""
        outcome = _index(("HUSSEIN Saddam", [])).match("saddam hussein", THRESHOLD)
        assert len(outcome.hits) == 1
        assert outcome.hits[0].score == 1.0

    def test_inverted_person_name_with_title_is_a_hit(self) -> None:
        index = _index(("Viktor Anatolyevich BOUT", []))
        query = normalise("Prof. Dr. BOUT, Viktor Anatolyevich")
        assert index.match(query, THRESHOLD).hits[0].score == 1.0

    def test_company_name_keeps_its_word_order(self) -> None:
        """Reordering a company name is not tolerated: order carries meaning."""
        index = NameIndex.from_rows(
            [(_entry("E-1", entity_type="ENTITY"), "Trading Euro Bank", [])]
        )
        reordered = index.match(normalise("Euro Bank Trading"), THRESHOLD)
        assert reordered.hits == []
        assert reordered.best_score == composite_score(
            "euro bank trading", "trading euro bank"
        )

    def test_alias_equal_to_primary_after_normalisation_stays_primary(self) -> None:
        index = _index(("Viktor BOUT", ["viktor bout", "V. Bout"]))
        assert index.name_count == 2
        hit = index.match("viktor bout", THRESHOLD).hits[0]
        assert hit.matched_name_kind == MatchedNameKind.PRIMARY

    def test_entry_without_usable_name_is_skipped(self) -> None:
        index = _index(("!!!", []), ("Viktor Bout", []))
        assert index.entry_count == 1
        assert len(index.match("viktor bout", THRESHOLD).hits) == 1

    def test_match_many_equals_individual_matches(self) -> None:
        index = _index(("Viktor Bout", ["Victor Bout"]), ("John Smith", []))
        queries = ["viktor bout", "jon smith", "nobody here"]
        assert index.match_many(queries, THRESHOLD) == [
            index.match(q, THRESHOLD) for q in queries
        ]


# ---------------------------------------------------------------------------
# Equivalence with the v1 scorer (ADR 0004): the vectorised engine must give
# exactly the per-pair composite, maximised per entry, for every entry.
# ---------------------------------------------------------------------------

_SYLLABLES = [
    "al", "ab", "du", "ha", "mo", "ham", "med", "vik", "tor", "ser", "gei",
    "ivan", "ov", "ich", "ra", "sha", "li", "an", "el", "ko", "zad", "rah",
    "ion", "escu", "ș", "ț", "ă", "ни", "ко", "ла",
]  # fmt: skip


def _random_name(rng: random.Random) -> str:
    return " ".join(
        "".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(1, 3)))
        for _ in range(rng.randint(1, 4))
    ).title()


def _perturb(name: str, rng: random.Random) -> str:
    chars = list(name)
    for _ in range(rng.randint(0, 2)):
        pos = rng.randrange(len(chars))
        chars[pos] = rng.choice("aeiouxyz ")
    tokens = "".join(chars).split()
    if rng.random() < 0.3:
        rng.shuffle(tokens)
    return " ".join(tokens) or name


def _reference_outcome(
    query: str, corpus: list[tuple[str, list[str]]]
) -> dict[int, float]:
    """v1 Stage B logic over all entries: per-entry max composite."""
    scores: dict[int, float] = {}
    for i, (primary, aliases) in enumerate(corpus):
        names = [normalise(n) for n in [primary, *aliases]]
        names = [n for n in names if n]
        if names:
            person = i % 2 == 0  # same assignment as the index under test
            scores[i] = max(composite_score(query, n, person=person) for n in names)
    return scores


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_vectorised_engine_matches_reference_scorer_exactly(seed: int) -> None:
    rng = random.Random(seed)
    corpus = [
        (_random_name(rng), [_random_name(rng) for _ in range(rng.randint(0, 3))])
        for _ in range(150)
    ]
    entries = [
        _entry(f"E-{i:04d}", entity_type="PERSON" if i % 2 == 0 else "ENTITY")
        for i in range(len(corpus))
    ]
    index = NameIndex.from_rows(
        (entries[i], primary, aliases) for i, (primary, aliases) in enumerate(corpus)
    )
    # Queries: perturbed list names (likely hits) and random names (likely misses)
    queries = [
        normalise(_perturb(rng.choice([p, *a]), rng)) for p, a in corpus[:100]
    ] + [normalise(_random_name(rng)) for _ in range(100)]

    for query, outcome in zip(
        queries, index.match_many(queries, THRESHOLD), strict=True
    ):
        reference = _reference_outcome(query, corpus)
        expected = {i: s for i, s in reference.items() if s >= THRESHOLD}
        actual = {int(h.entry.external_id[2:]): h.score for h in outcome.hits}
        assert actual == expected, query  # same entries, bit-identical scores
        assert outcome.best_score == max(reference.values())
