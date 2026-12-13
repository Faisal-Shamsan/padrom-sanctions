"""
Name normalisation and the in-memory matching engine (ADR 0004).

Scoring (unchanged from ADR 0003):
    composite = (JaroWinkler.similarity(q, n) + token_sort_ratio(q, n) / 100) / 2
over normalised strings, maximised across an entry's primary name and aliases.
Every entry whose best composite is >= threshold is a hit.

Evaluation is vectorised with rapidfuzz.process.cdist. token_sort_ratio(a, b) is
by definition fuzz.ratio on the token-sorted strings, so the index stores each
name's sorted form once and scores every (query, name) pair exactly — the
result is bit-identical to calling `composite_score` per pair.

This module is pure: no database access, no settings. Callers pass the threshold.
"""

import re
import unicodedata
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
from rapidfuzz import fuzz, process
from rapidfuzz.distance import JaroWinkler

from src.screening.models import MatchedNameKind

ENGINE_VERSION = "2.2.0"  # 2.2: honorifics, order-insensitive (ADR 0010)

# Queries scored per cdist call. Each call allocates a few float64 matrices of
# shape (chunk, n_names); 100 x 40k names is ~32 MB per matrix.
_QUERY_CHUNK = 100


# Latin letters that Unicode decomposition does not reduce to ASCII
_FOLD_EXTRA = str.maketrans(
    {
        "ł": "l", "ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "đ": "d", "ħ": "h",
        "ı": "i", "ə": "e", "ĸ": "k", "þ": "th", "ð": "d",
    }
)  # fmt: skip

# Dotted acronyms (S.R.L., L.L.C., V.V.) collapse to one token before
# punctuation is removed, so "S.R.L." and "SRL" normalise the same.
_ACRONYM = re.compile(r"\b(?:\w\.){2,}")

# Legal forms removed from the START or END of a name (never the middle), as
# token sequences after folding. Kept deliberately conservative: very short
# tokens that are also common name particles (as, ab, ad, if, ...) are excluded.
LEGAL_FORMS: tuple[tuple[str, ...], ...] = tuple(
    sorted(
        (
            tuple(form.split())
            for form in (
                # Romanian
                "srl", "sa", "sc", "sca", "scs", "snc", "pfa", "regia autonoma",
                "societatea comerciala", "societate comerciala",
                "societatea pe actiuni", "societate pe actiuni",
                "societatea cu raspundere limitata",
                "societate cu raspundere limitata",
                # English
                "ltd", "limited", "llc", "llp", "inc", "incorporated", "corp",
                "corporation", "co", "company", "plc", "company limited",
                "co ltd", "joint stock company", "public joint stock company",
                "open joint stock company", "closed joint stock company",
                "limited liability company",
                # Russian / CIS (transliterated)
                "jsc", "ojsc", "cjsc", "pjsc", "ooo", "oao", "zao", "pao", "ao",
                "tov",
                # Other European
                "gmbh", "ag", "bv", "nv", "spa", "sarl", "sas", "kft", "rt", "zrt",
                "nyrt", "doo", "sro",
                # Gulf free zones
                "fze", "fzco", "fzc", "fz llc",
            )
        ),
        key=len,
        reverse=True,  # longest first: "joint stock company" before "company"
    )
)  # fmt: skip


# Honorifics and academic titles removed from the START of a name, as tokens
# after folding and punctuation removal ("Prof. Dr." -> "prof dr").
HONORIFICS: frozenset[str] = frozenset(
    {
        "mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sir", "dame",
        "ing", "dipl", "mag", "mgr",  # continental engineering/academic titles
        "dl", "dna", "dnul", "dra",  # Romanian: domnul, doamna, domnișoara
    }
)  # fmt: skip


def fold(text: str) -> str:
    """Remove diacritics: Ș/Ş -> S, ă -> a, ł -> l, ß -> ss, ..."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.lower().translate(_FOLD_EXTRA)


def _strip_legal_forms(tokens: list[str]) -> list[str]:
    """Drop legal forms at either end; at least one token always remains."""
    changed = True
    while changed:
        changed = False
        for form in LEGAL_FORMS:
            n = len(form)
            if len(tokens) > n and tuple(tokens[:n]) == form:
                tokens = tokens[n:]
                changed = True
            if len(tokens) > n and tuple(tokens[-n:]) == form:
                tokens = tokens[:-n]
                changed = True
    return tokens


def _strip_honorifics(tokens: list[str]) -> list[str]:
    """Drop leading honorifics ("prof dr"); at least one token always remains."""
    while len(tokens) > 1 and tokens[0] in HONORIFICS:
        tokens = tokens[1:]
    return tokens


def normalise(name: str) -> str:
    """
    Normaliser (ADR 0007, ADR 0010), applied identically to queries and list
    names: fold diacritics, lowercase, collapse dotted acronyms, replace
    punctuation with spaces, collapse whitespace, strip legal forms at the start
    and end, and strip honorifics at the start.
    """
    folded = fold(name)
    collapsed = _ACRONYM.sub(lambda m: m.group(0).replace(".", ""), folded)
    stripped = re.sub(r"[^\w\s]|_", " ", collapsed)
    return " ".join(_strip_honorifics(_strip_legal_forms(stripped.split())))


def _sort_tokens(normalised: str) -> str:
    return " ".join(sorted(normalised.split()))


def composite_score(query: str, candidate: str, *, person: bool = False) -> float:
    """Reference per-pair scorer; the vectorised path must agree with it exactly.

    For a person on the list, word order is ignored (ADR 0010): files write
    people surname-first or "SURNAME, Given" as often as not. Company names keep
    their order, which carries meaning.
    """
    jaro = JaroWinkler.similarity(query, candidate)
    tsort = fuzz.token_sort_ratio(query, candidate) / 100.0
    as_written = (jaro + tsort) / 2.0
    if not person:
        return as_written
    jaro_sorted = JaroWinkler.similarity(_sort_tokens(query), _sort_tokens(candidate))
    return max(as_written, (jaro_sorted + tsort) / 2.0)


@dataclass(frozen=True)
class IndexedEntry:
    """The list-entry fields a hit needs, copied out of the ORM row."""

    entry_id: uuid.UUID
    source_list: str
    external_id: str
    entity_type: str
    primary_name: str
    content_sha256: str | None = None  # detects list-entry changes (ADR 0006)
    reference_number: str | None = None  # public list reference (ADR 0008)
    details: Mapping[str, Any] | None = None  # birth dates, countries (ADR 0008)


@dataclass(frozen=True)
class Hit:
    entry: IndexedEntry
    score: float
    matched_name: str  # original (un-normalised) list name that scored best
    matched_name_kind: MatchedNameKind


@dataclass(frozen=True)
class MatchOutcome:
    hits: list[Hit]  # ranked: score desc, then source_list, external_id
    best_score: float  # highest composite seen, even below threshold


class NameIndex:
    """
    Immutable in-memory index of every list name, normalised once.

    Names are stored contiguously per entry (primary first), so per-entry maxima
    are a single `np.maximum.reduceat` over the name axis.
    """

    def __init__(
        self,
        entries: Sequence[tuple[IndexedEntry, Sequence[str]]],
        list_sync_ids: dict[str, uuid.UUID] | None = None,
    ) -> None:
        """
        `entries` pairs each entry with its names: primary name first, then
        aliases. Names that normalise to the same string are de-duplicated
        (the first occurrence wins, so the primary name keeps PRIMARY).
        """
        self.list_sync_ids: dict[str, uuid.UUID] = dict(list_sync_ids or {})
        self.entries: list[IndexedEntry] = []
        self._original: list[str] = []
        self._kind: list[MatchedNameKind] = []
        self._norm: list[str] = []
        self._sorted: list[str] = []
        person_names: list[bool] = []
        starts: list[int] = []

        for entry, names in entries:
            seen: set[str] = set()
            first = len(self._norm)
            for position, original in enumerate(names):
                norm = normalise(original)
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                self._original.append(original)
                self._kind.append(
                    MatchedNameKind.PRIMARY if position == 0 else MatchedNameKind.ALIAS
                )
                self._norm.append(norm)
                self._sorted.append(_sort_tokens(norm))
                person_names.append(entry.entity_type == "PERSON")
            if len(self._norm) > first:  # skip entries with no usable name
                starts.append(first)
                self.entries.append(entry)

        self._starts = np.asarray(starts, dtype=np.intp)
        self._person = np.asarray(person_names, dtype=bool)

    @classmethod
    def from_rows(
        cls,
        rows: Iterable[tuple[IndexedEntry, str, Sequence[str]]],
        list_sync_ids: dict[str, uuid.UUID] | None = None,
    ) -> "NameIndex":
        """Build from (entry, primary_name, aliases) triples."""
        return cls(
            [(entry, [primary, *aliases]) for entry, primary, aliases in rows],
            list_sync_ids,
        )

    @property
    def entry_count(self) -> int:
        return len(self.entries)

    @property
    def name_count(self) -> int:
        return len(self._norm)

    def match(self, normalised_query: str, threshold: float) -> MatchOutcome:
        return self.match_many([normalised_query], threshold)[0]

    def match_many(
        self, normalised_queries: Sequence[str], threshold: float
    ) -> list[MatchOutcome]:
        """
        Score every query against every indexed name.

        CPU-bound and GIL-releasing; call via asyncio.to_thread from async code.
        """
        if not self._norm:
            return [MatchOutcome(hits=[], best_score=0.0) for _ in normalised_queries]

        outcomes: list[MatchOutcome] = []
        for i in range(0, len(normalised_queries), _QUERY_CHUNK):
            chunk = normalised_queries[i : i + _QUERY_CHUNK]
            composite = self._composite_matrix(chunk)
            # Per-entry best score: max over each entry's contiguous name block
            entry_scores = np.maximum.reduceat(composite, self._starts, axis=1)
            for row in range(len(chunk)):
                outcomes.append(
                    self._outcome(composite[row], entry_scores[row], threshold)
                )
        return outcomes

    def _composite_matrix(self, queries: Sequence[str]) -> npt.NDArray[np.float64]:
        jaro = process.cdist(
            queries,
            self._norm,
            scorer=JaroWinkler.similarity,
            dtype=np.float64,
            workers=-1,
        )
        sorted_queries = [_sort_tokens(q) for q in queries]
        jaro_sorted = process.cdist(
            sorted_queries,
            self._sorted,
            scorer=JaroWinkler.similarity,
            dtype=np.float64,
            workers=-1,
        )
        tsort = process.cdist(
            sorted_queries,
            self._sorted,
            scorer=fuzz.ratio,
            dtype=np.float64,
            workers=-1,
        )
        # Same operation order as composite_score -> identical float results
        tsort /= 100.0
        as_written = (jaro + tsort) / 2.0
        result: npt.NDArray[np.float64] = np.where(
            self._person,
            np.maximum(as_written, (jaro_sorted + tsort) / 2.0),
            as_written,
        )
        return result

    def _outcome(
        self,
        name_scores: npt.NDArray[np.float64],
        entry_scores: npt.NDArray[np.float64],
        threshold: float,
    ) -> MatchOutcome:
        best_score = float(entry_scores.max())
        hits: list[Hit] = []
        for e in np.flatnonzero(entry_scores >= threshold):
            start = int(self._starts[e])
            end = (
                int(self._starts[e + 1])
                if e + 1 < len(self._starts)
                else self.name_count
            )
            # argmax returns the first maximum, so ties prefer the primary name
            best = start + int(np.argmax(name_scores[start:end]))
            hits.append(
                Hit(
                    entry=self.entries[e],
                    score=float(entry_scores[e]),
                    matched_name=self._original[best],
                    matched_name_kind=self._kind[best],
                )
            )
        hits.sort(key=lambda h: (-h.score, h.entry.source_list, h.entry.external_id))
        return MatchOutcome(hits=hits, best_score=best_score)
