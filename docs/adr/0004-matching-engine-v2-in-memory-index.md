# ADR 0004: Matching engine v2 — in-memory name index, all hits, EU name fix

**Date:** 2026-12-10
**Status:** Proposed
**Supersedes (in part):** ADR 0003 — Stage A (SQL trigram pre-filter) and the
"single highest-scoring entry" result rule. The composite formula and the 0.85
threshold from ADR 0003 are **kept unchanged**.

## Context

PADROM has asked whether the service can screen a whole spreadsheet of
counterparties (see ADR 0005). Reviewing the screening path for bulk use exposed
problems that are tolerable for one name at a time but not for thousands:

1. **EU parser drops names.** `_parse_eu_xml` assigns every `nameAlias` with
   `strong="true"` to `primary_name`, overwriting the previous one, and never adds
   the overwritten names to `aliases`. In the EU Financial Sanctions File almost
   every name variant is `strong="true"`, so for multi-name entities only the
   *last* name survives. Measured on the live feed (2026-12-10): **6 443 names
   kept out of 31 260** (5 666 of 6 443 entries lost names), and **1 752** kept
   primaries were in a non-Latin script, unreachable from a Latin-script query.
2. **Stage A recall gap.** ADR 0003 pre-filters candidates with
   `similarity(primary_name, q) > 0.3` and does not consider aliases. Once (1) is
   fixed, many entries are reachable only through an alias, so the gap widens.
3. **Stage A does not use the index.** pg_trgm indexes support the `%` operator,
   not a bare `similarity()` call in `WHERE`. ADR 0003's statement that the GIN
   trigram index "makes this an index scan" is incorrect: every screen is a
   sequential scan. For batch screening this means one sequential scan and one
   round trip per row.
4. **Only one hit is returned.** A common name can legitimately match several
   list entries. A reviewer must see all of them to clear the alert.
5. **Near misses are not recorded.** `NO_MATCH` records `score = 0.0`, so there is
   no data to evaluate the threshold later (ADR 0001 / CLAUDE.md rule 2 require
   evidence for threshold changes).

The combined EU + UN lists are small — a few thousand entries and tens of
thousands of name variants (a few MB of strings) — so holding them in memory is
cheap.

## Decision

### Ingestion (EU parser fix)
- **Every name is kept and matched.** `primary_name` is only the label shown to
  reviewers: the first strong name with `nameLanguage="EN"`, else the first
  strong name with no language, else the first strong name, else the first name.
  (In the live feed of 2026-12-10, 6 396 of 6 443 entries have a strong EN or
  unmarked name.)
- **Every other name — strong or weak — is stored in `aliases`**, de-duplicated,
  order preserved.
- When `wholeName` is empty the name is composed from `firstName`, `middleName`
  and `lastName` (previously `middleName` was ignored).
- `entity_type` is read from `subjectType` accepting both `code="person"` /
  `classificationCode="P"` (the real EU format) and `code="P"`. Previously only
  `code="P"` was recognised, so every real EU person was stored as `ENTITY`.
- **UN alias fix (amended 2026-12-10).** The UN parser kept only aliases whose
  `QUALITY` was `Good quality`, a value that appears only in our test fixture.
  The real feed uses `Good`, `Low`, `a.k.a.` and `f.k.a.` (live counts: 1 530,
  620, 587, 17), so **no UN entry had any alias** (0 of 1 008). Aliases with
  quality `Good`, `a.k.a.` or `f.k.a.` are now kept (case-insensitive,
  de-duplicated). `Low` aliases remain excluded, consistent with OFAC's position
  on weak AKAs; this is a conscious decision, not an accident.
  Evidence (engine 2.1.0, threshold 0.85): screening each of the 2 134 kept
  aliases as a query finds its own UN entry **2 134/2 134 (100 %)**, up from
  426/2 134 (20.0 %). Indexed names 31 436 → 33 518. False positives in the
  harness are unchanged (400 Romanian person names: 13; 800 generated Romanian
  company names: 16). Fixtures now use the real quality values.

### One engine for single and batch screening
- A process-local **`NameIndex`** is built from all `sanction_entry` rows: each
  entry's primary name and aliases are normalised **once** with the existing
  `matcher.normalise()` and de-duplicated.
- The index is keyed by a **list fingerprint** (the latest `list_sync` id per
  list, see ADR 0006). Before screening, the service reads the current
  fingerprint (one cheap query) and rebuilds the index if it changed.
- `POST /v1/screen/entity` and batch jobs both use this engine. The same input
  must always give the same result regardless of path.

### Scoring (unchanged)
- `composite = (JaroWinkler.similarity(q, n) + fuzz.token_sort_ratio(q, n) / 100) / 2`
  on normalised strings, maximised over an entry's names.
- Threshold: **`settings.screening_threshold = 0.85` — unchanged.**
- An exact normalised-name match scores 1.0, as before (the composite of two
  identical strings is exactly 1.0, so no separate exact-match stage is needed).

### Vectorised evaluation (new dependency: numpy)
- `token_sort_ratio(a, b)` is by definition `ratio` on the token-sorted strings.
  The index stores each name's token-sorted form once, so both components are
  computed for **every** (query, name) pair with
  `rapidfuzz.process.cdist(..., dtype=float64, workers=-1)`, in query chunks to
  bound memory.
- The resulting composite is **bit-identical** to the per-pair Python formula
  (verified: max absolute difference 0.0 over 40 000 names; `token_sort_ratio`
  equals `ratio` on pre-sorted strings for 200 000 random pairs). Tests enforce
  this against a reference implementation of the v1 scorer.
- `cdist` returns numpy arrays, so **`numpy` becomes a production dependency**.
- Benchmark (16 cores, 40 000 synthetic names): **~1.3 ms per query**, about
  13 s for 10 000 rows. The no-numpy alternative (`process.extract` per query)
  measured ~6.7 ms per query and could only report a lower bound for
  `best_score`.
- An earlier draft of this ADR proposed a JaroWinkler pre-filter at `2·t − 1`.
  Full evaluation is fast enough and makes every score exact, so **there is no
  pre-filter** and no derived cut-off of any kind.

### Results
- **All** entries whose best name scores ≥ threshold are returned, ranked by
  score (descending), each with the name that matched and whether it was the
  primary name or an alias.
- `best_score` (the highest composite seen, even below threshold) is recorded on
  every screening.
- Result tiers are unchanged: any hit → `POTENTIAL_MATCH`; no hit → `NO_MATCH`.
  There is still no automatic confirmation (ADR 0003 rationale stands).

### Stage A removed
- The SQL `similarity() > 0.3` pre-filter is **removed**. Under CLAUDE.md rule 2
  this counts as a change to a matching threshold, which is why it is recorded
  here before implementation. The GIN trigram index
  `ix_sanction_entry_primary_name_trgm` is **dropped**: nothing uses it (the
  `similarity()` call never could), and it was never declared on the model, so
  every autogenerate tried to drop it anyway. The `pg_trgm` extension is left
  installed.

### Execution
- CPU-bound scoring runs via `asyncio.to_thread`. The scoring code never touches
  the database; all DB I/O stays in async code (CLAUDE.md rule 4).
- The engine carries a version string (`ENGINE_VERSION = "2.0.0"`) recorded on
  each screening (ADR 0006).

### API contract (additive)
- `ScreeningResponse` gains `hits: list[MatchedEntry]` and `best_score: float`.
- `MatchedEntry` gains `external_id`, `entity_type`, `matched_name`,
  `matched_name_kind` (`PRIMARY` | `ALIAS`).
- Existing fields keep their meaning: `score` and `matched_entry` describe the
  **top** hit (`score = 0.0` and `matched_entry = null` when there is no hit).

## Consequences

**Positive**
- Recall improves: restored EU names and alias-only matches are now found.
- Reviewers see every candidate match, not just the top one.
- Bulk screening becomes practical: one in-memory pass instead of one SQL scan
  per row; scoring is vectorised and multi-core.
- `best_score` is exact for every screening, giving reliable near-miss data.
- Near-miss scores are recorded, enabling evidence-based threshold work.

**Negative / accepted trade-offs**
- New production dependency: `numpy` (required by `rapidfuzz.process.cdist`).
- **Results change** for some inputs: more `POTENTIAL_MATCH` outcomes (more
  names screened) and multiple hits per screening. This is the intended effect of
  fixing a recall bug, but alert volume will rise; the evaluation harness
  measures it.
- Each API worker process holds its own copy of the index (a few MB) and rebuilds
  it after a sync. Acceptable at PoC scale.
- A re-sync is required after deployment for the EU parser fix to take effect.

**Follow-up**
- ADR 0005 (batch screening) and ADR 0006 (audit evidence) build on this engine.
- Normalisation improvements (diacritic folding, Romanian legal forms) and use of
  secondary identifiers (DOB, nationality) are deliberately **out of scope** and
  will need their own ADRs with evaluation-harness evidence.
