"""
Ratchet on the labelled evaluation corpus (see harness.py).

BASELINE records engine 2.2.0 at threshold 0.85 (ADR 0010). A change may only
improve it: recall (found) must not drop, flagged negatives and wrong-entry hits
must not rise. When a change improves a number, update BASELINE in the same PR
and cite the harness output in the ADR that justifies the change.
"""

import pytest

from tests.eval.harness import run_corpus, summarise

THRESHOLD = 0.85

# category: (found, flagged negatives, wrong-entry hits)
BASELINE: dict[str, tuple[int, int, int]] = {
    "exact": (4, 0, 0),
    "formatting": (3, 0, 0),
    "typo": (4, 0, 0),
    "transliteration": (4, 0, 0),
    "reordered": (6, 0, 0),
    "honorific": (4, 0, 0),
    "inverted": (4, 0, 0),
    "partial": (2, 0, 0),
    "diacritics": (3, 0, 0),
    "legal_form": (4, 0, 0),
    "neg_common_name": (0, 0, 0),
    "neg_shared_token": (0, 3, 3),
    "neg_company": (0, 0, 0),
}

_STATS = {s.category: s for s in summarise(run_corpus(THRESHOLD))}


def test_every_category_has_a_baseline() -> None:
    assert set(_STATS) == set(BASELINE)


@pytest.mark.parametrize("category", sorted(BASELINE))
def test_no_regression_against_baseline(category: str) -> None:
    found, flagged, extra = BASELINE[category]
    stats = _STATS[category]
    assert stats.found >= found, "recall dropped"
    assert stats.flagged <= flagged, "more negatives flagged"
    assert stats.extra_hits <= extra, "more wrong-entry hits"
