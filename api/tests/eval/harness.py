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
import uuid
from collections import defaultdict
from dataclasses import dataclass

from src.config import settings
from src.screening.matcher import IndexedEntry, NameIndex, normalise
from tests.eval.corpus import (
    CASES,
    LIST,
    RO_COMPANIES,
    RO_FIRST_NAMES,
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


async def _run_live(threshold: float) -> None:
    from src.database import AsyncSessionLocal, engine
    from src.screening.service import get_name_index

    async with AsyncSessionLocal() as session:
        index = await get_name_index(session)
    await engine.dispose()

    people = [f"{f} {s}" for f in RO_FIRST_NAMES for s in RO_SURNAMES]
    groups = {"people": people, "companies": list(RO_COMPANIES)}
    print(
        f"\nLive list — {index.entry_count} entries, {index.name_count} names, "
        f"threshold {threshold}\n"
    )
    for label, queries in groups.items():
        outcomes = index.match_many([normalise(q) for q in queries], threshold)
        flagged = [(q, o) for q, o in zip(queries, outcomes, strict=True) if o.hits]
        rate = len(flagged) / len(queries)
        print(f"{label}: {len(flagged)}/{len(queries)} flagged ({rate:.1%})")
        for q, o in flagged[:10]:
            top = o.hits[0]
            print(
                f"  {q!r} -> {top.entry.primary_name!r} via {top.matched_name!r} "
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
