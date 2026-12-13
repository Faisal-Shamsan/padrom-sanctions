"""
Evaluation harness: measures recall and false positives of the screening engine.

    uv run python -m tests.eval.harness            # labelled fictional corpus
    uv run python -m tests.eval.harness --live     # + FP rate on the real list

--live reads the synced lists from DATABASE_URL and screens synthetic common
Romanian names and companies against them. Nothing is written to the database.

Use it to produce the evidence an ADR needs before any change to normalisation,
scoring or thresholds (CLAUDE.md rule 2).
"""

import argparse
import asyncio
import hashlib
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from src.config import settings
from src.screening.matcher import IndexedEntry, NameIndex, normalise
from tests.eval.corpus import (
    CASES,
    INTL_FIRST_NAMES,
    INTL_SURNAMES,
    LIST,
    RO_COMPANIES,
    RO_COMPANY_ACTIVITIES,
    RO_COMPANY_STEMS,
    RO_FIRST_NAMES,
    RO_LEGAL_FORM_SPELLINGS,
    RO_SURNAMES,
    Case,
)


@dataclass(frozen=True)
class CaseResult:
    case: Case
    found: bool  # positive: expected entry among the hits
    hit_ids: tuple[str, ...]
    best_score: float

    @property
    def false_positive_hits(self) -> int:
        """Hits on entries other than the expected one."""
        return sum(1 for h in self.hit_ids if h != self.case.expected)


@dataclass(frozen=True)
class CategoryStats:
    category: str
    total: int
    found: int  # positives only
    flagged: int  # negatives with >= 1 hit
    extra_hits: int  # wrong-entry hits across all cases


def corpus_index() -> NameIndex:
    return NameIndex.from_rows(
        (
            IndexedEntry(
                entry_id=uuid.uuid5(uuid.NAMESPACE_OID, e.list_id),
                source_list="EVAL",
                external_id=e.list_id,
                entity_type=e.entity_type,
                primary_name=e.primary_name,
            ),
            e.primary_name,
            list(e.aliases),
        )
        for e in LIST
    )


def run_corpus(threshold: float) -> list[CaseResult]:
    index = corpus_index()
    outcomes = index.match_many([normalise(c.query) for c in CASES], threshold)
    return [
        CaseResult(
            case=case,
            found=case.expected in {h.entry.external_id for h in outcome.hits},
            hit_ids=tuple(h.entry.external_id for h in outcome.hits),
            best_score=outcome.best_score,
        )
        for case, outcome in zip(CASES, outcomes, strict=True)
    ]


def summarise(results: list[CaseResult]) -> list[CategoryStats]:
    grouped: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        grouped[r.case.category].append(r)
    return [
        CategoryStats(
            category=category,
            total=len(rs),
            found=sum(1 for r in rs if r.case.expected and r.found),
            flagged=sum(1 for r in rs if r.case.expected is None and r.hit_ids),
            extra_hits=sum(r.false_positive_hits for r in rs),
        )
        for category, rs in grouped.items()
    ]


def _print_corpus_report(results: list[CaseResult], threshold: float) -> None:
    print(f"Labelled corpus — threshold {threshold}\n")
    header = ("category", "cases", "recall", "neg flagged", "wrong hits")
    print(f"{header[0]:<18}{header[1]:>6}{header[2]:>10}{header[3]:>13}{header[4]:>12}")
    for s in summarise(results):
        positives = s.total if not s.category.startswith("neg_") else 0
        recall = f"{s.found}/{positives}" if positives else "-"
        flagged = f"{s.flagged}/{s.total}" if not positives else "-"
        print(
            f"{s.category:<18}{s.total:>6}{recall:>10}{flagged:>13}{s.extra_hits:>12}"
        )

    misses = [r for r in results if r.case.expected and not r.found]
    if misses:
        print("\nMissed positives:")
        for r in misses:
            print(f"  [{r.case.category}] {r.case.query!r}: best {r.best_score:.3f}")
    flagged = [r for r in results if r.case.expected is None and r.hit_ids]
    if flagged:
        print("\nFlagged negatives:")
        for r in flagged:
            print(f"  [{r.case.category}] {r.case.query!r} -> {', '.join(r.hit_ids)}")


# ---------------------------------------------------------------------------
# Live mode: real list, synthetic queries
# ---------------------------------------------------------------------------

# Abbreviated legal forms seen at the start or end of real list entity names;
# used to build "same company, different legal-form spelling" variants.
_LIVE_FORMS = ("llc", "jsc", "ltd", "sa", "pjsc", "ojsc", "cjsc", "ooo", "ao", "co")
_SAMPLE = 400


def _ascii_fold(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
    )


def _is_latin_with_diacritics(text: str) -> bool:
    return text != _ascii_fold(text) and all(
        "LATIN" in unicodedata.name(c, "") for c in text if c.isalpha()
    )


def _sample(
    items: Sequence[tuple[str, str]], n: int = _SAMPLE
) -> list[tuple[str, str]]:
    """Deterministic sample (stable across runs and engine versions)."""
    ranked = sorted(set(items), key=lambda i: hashlib.sha256(i[1].encode()).digest())
    return ranked[:n]


def _strip_form(name: str) -> str | None:
    """The name without a leading/trailing abbreviated legal form, if it has one."""
    tokens = name.split()
    if len(tokens) < 3:
        return None
    bare = [t.strip(".,\"“”'").lower() for t in tokens]
    if bare[0] in _LIVE_FORMS:
        return " ".join(tokens[1:])
    if bare[-1] in _LIVE_FORMS:
        return " ".join(tokens[:-1])
    return None


def _dotted_form(name: str) -> str | None:
    """LLC -> L.L.C. style spelling of the legal form, if the name has one."""
    tokens = name.split()
    for i in (0, len(tokens) - 1):
        bare = tokens[i].strip(".,").lower()
        if len(tokens) >= 3 and bare in _LIVE_FORMS and len(bare) > 1:
            dotted = ".".join(bare.upper()) + "."
            return " ".join(tokens[:i] + [dotted] + tokens[i + 1 :])
    return None


def _person_tokens(entity_type: str, name: str) -> list[str] | None:
    """Tokens of a plain Latin-script person name of 2-4 words, else None."""
    tokens = name.split()
    if entity_type != "PERSON" or not 2 <= len(tokens) <= 4:
        return None
    if not all(
        t.isalpha() and all("LATIN" in unicodedata.name(c, "") for c in t)
        for t in tokens
    ):
        return None
    return tokens


def _surname_first(t: str, n: str) -> str | None:
    tokens = _person_tokens(t, n)
    return " ".join([tokens[-1], *tokens[:-1]]) if tokens else None


def _inverted_comma(t: str, n: str) -> str | None:
    tokens = _person_tokens(t, n)
    return f"{tokens[-1].upper()}, {' '.join(tokens[:-1])}" if tokens else None


def _with_honorific(t: str, n: str) -> str | None:
    return f"Dr. {n}" if _person_tokens(t, n) else None


def _middle_omitted(t: str, n: str) -> str | None:
    tokens = _person_tokens(t, n)
    return f"{tokens[0]} {tokens[-1]}" if tokens and len(tokens) >= 3 else None


def live_variants(
    names: Sequence[tuple[str, str, str]],
) -> dict[str, list[tuple[str, str]]]:
    """
    (expected external id, query) pairs derived from real list names.

    `names` holds (external_id, entity_type, name) for every list name.
    """
    variants: dict[str, Callable[[str, str], str | None]] = {
        # Back-office data typed without diacritics
        "no_diacritics": lambda t, n: (
            _ascii_fold(n) if _is_latin_with_diacritics(n) else None
        ),
        # Same company, legal form omitted or spelled with dots
        "legal_form_omitted": lambda t, n: _strip_form(n) if t == "ENTITY" else None,
        "legal_form_dotted": lambda t, n: _dotted_form(n) if t == "ENTITY" else None,
        # Romanian record of a listed company: "S.C. <name> S.R.L."
        "ro_legal_form_added": lambda t, n: (
            f"S.C. {n} S.R.L."
            if t == "ENTITY"
            and _strip_form(n) is None
            and n.isascii()
            and 2 <= len(n.split()) <= 4
            else None
        ),
        # How counterparty files write people's names
        "person_surname_first": _surname_first,
        "person_inverted_comma": _inverted_comma,
        "person_honorific": _with_honorific,
        # Known limit, measured: only first and last name given
        "person_middle_omitted": _middle_omitted,
    }
    out: dict[str, list[tuple[str, str]]] = {}
    for label, make in variants.items():
        pairs = []
        for external_id, entity_type, name in names:
            query = make(entity_type, name)
            if query and query != name:
                pairs.append((external_id, query))
        out[label] = _sample(pairs)
    return out


def ro_company_queries() -> list[str]:
    return [
        spelling.format(f"{stem} {activity}")
        for stem in RO_COMPANY_STEMS
        for activity in RO_COMPANY_ACTIVITIES
        for spelling in RO_LEGAL_FORM_SPELLINGS
    ]


async def _load_live() -> tuple[NameIndex, list[tuple[str, str, str]]]:
    from sqlalchemy import select

    from src.database import AsyncSessionLocal, engine
    from src.ingestion.models import SanctionEntry
    from src.screening.service import get_name_index

    async with AsyncSessionLocal() as session:
        index = await get_name_index(session)
        rows = (
            await session.execute(
                select(
                    SanctionEntry.external_id,
                    SanctionEntry.entity_type,
                    SanctionEntry.primary_name,
                    SanctionEntry.aliases,
                )
            )
        ).all()
    await engine.dispose()
    names = [
        (external_id, entity_type, name)
        for external_id, entity_type, primary, aliases in rows
        for name in [primary, *(aliases or [])]
    ]
    return index, names


async def _run_live(threshold: float) -> None:
    index, names = await _load_live()
    print(
        f"\nLive list — {index.entry_count} entries, {index.name_count} names, "
        f"threshold {threshold}\n"
    )

    print("Recall on variants of real list names (expected entry among hits):")
    for label, pairs in live_variants(names).items():
        outcomes = index.match_many([normalise(q) for _, q in pairs], threshold)
        found = sum(
            1
            for (expected, _), o in zip(pairs, outcomes, strict=True)
            if expected in {h.entry.external_id for h in o.hits}
        )
        rate = found / len(pairs) if pairs else 0.0
        print(f"  {label:<22}{found:>4}/{len(pairs):<4} ({rate:.1%})")

    people = [f"{f} {s}" for f in RO_FIRST_NAMES for s in RO_SURNAMES]
    intl = [f"{f} {s}" for f in INTL_FIRST_NAMES for s in INTL_SURNAMES]
    groups = {
        "people": people,
        "people_surname_first": [
            f"{s} {f}" for f in RO_FIRST_NAMES for s in RO_SURNAMES
        ],
        "people_international": intl,
        "people_international_surname_first": [
            f"{s} {f}" for f in INTL_FIRST_NAMES for s in INTL_SURNAMES
        ],
        "companies": list(RO_COMPANIES),
        "companies_generated": ro_company_queries(),
    }
    print("\nFalse positives on synthetic counterparties (Romanian and international):")
    for label, queries in groups.items():
        outcomes = index.match_many([normalise(q) for q in queries], threshold)
        flagged = [(q, o) for q, o in zip(queries, outcomes, strict=True) if o.hits]
        rate = len(flagged) / len(queries)
        print(f"  {label}: {len(flagged)}/{len(queries)} flagged ({rate:.1%})")
        for q, o in flagged[:10]:
            top = o.hits[0]
            print(
                f"    {q!r} -> {top.entry.primary_name!r} via {top.matched_name!r} "
                f"({top.score:.3f}, {len(o.hits)} hit(s))"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="also screen the real list")
    parser.add_argument("--threshold", type=float, default=settings.screening_threshold)
    args = parser.parse_args()

    _print_corpus_report(run_corpus(args.threshold), args.threshold)
    if args.live:
        asyncio.run(_run_live(args.threshold))


if __name__ == "__main__":
    main()
