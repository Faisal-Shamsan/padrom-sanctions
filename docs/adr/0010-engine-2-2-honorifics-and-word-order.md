# ADR 0010: Engine 2.2: honorifics and word order for persons

**Date:** 2026-12-12
**Status:** Accepted (approved by the system owner on 2026-12-12, after review of
the measurements below)
**Amends:** ADR 0003 / ADR 0004 (the composite formula, for person entries) and
ADR 0007 (normalisation: honorifics). The 0.85 threshold is **unchanged**.

## Context

People's names in counterparty files often differ from how the sanctions lists
write them, in two ways that engine 2.1.0 handles badly.

- **Word order.** Board members and executives appear surname-first
  (`Exemplu Ion`) or as `SURNAME, Given names`. The list writes
  `Ion EXEMPLU`. The composite is the mean of Jaro-Winkler and
  `token_sort_ratio`. `token_sort_ratio` ignores order, but Jaro-Winkler does
  not, so a fully reordered name scored about 0.70–0.75 and was **missed**.
  A strict `xfail` test had recorded this gap since engine 1.
- **Titles.** `Prof. Dr.`, `Mr.`, `Dr`, `Dl.` stay in the name. Each adds a
  token to one side only. Measured on one name: `Prof. Dr. X Y` 0.72,
  `Mr. X Y` 0.83, `Dr. X Y` 0.84 against the bare list name, all below 0.85.

A real reinsurer file sent by PADROM contains both patterns. 8 executives are
written `Surname, Given` and 24 names carry a title.

The evaluation harness (`tests/eval`, `--live`) now measures these patterns on
deterministic samples of 400 **real** person names from the synced lists
(EU 6 443 + UN 1 008 entries, synced 2026-12-12). It also measures false
positives on synthetic international names in both word orders. Those
measurements were added in a separate commit, before this change.

## Decision

1. **Honorifics are stripped at the start of a name** by the normaliser, on
   both the query side and the list side, repeatedly, and never down to an
   empty name. This is the same pattern as legal forms (ADR 0007). The set is
   `mr mrs ms miss mx dr prof sir dame ing dipl mag mgr dl dna dnul dra`. A
   title in the middle of a name is kept.
2. **Word order is ignored for persons on the list.** For a list name whose
   entry is a `PERSON`, the score is the higher of:
   - the 2.1 composite on the names as written, and
   - the same composite with Jaro-Winkler computed on token-sorted strings.

   `token_sort_ratio` is already order-free and is unchanged.
3. **Company names keep their word order.** Order carries meaning in company
   names, and counterparty files do not reverse them. In a first version,
   order-insensitivity was applied to every entry. False positives on 800
   synthetic Romanian companies then rose from 2.0% to 6.0%: sorting tokens
   puts shared prefixes side by side (`Agro Agricultura` next to
   `Agricultural Bank`). Limiting the change to persons removed that increase
   completely.
4. `ENGINE_VERSION = "2.2.0"`. Every screening records the engine version, so
   earlier results stay explainable under their own rules.

## Evidence

Live lists, threshold 0.85, recall over 400 real person names per variant:

| Variant of a real list name | 2.1.0 | 2.2.0 |
|---|---|---|
| Surname first (`EXEMPLU Ion`) | 74.2% | **100.0%** |
| Inverted (`EXEMPLU, Ion`) | 74.8% | **100.0%** |
| Title added (`Dr. Ion Exemplu`) | 94.8% | **100.0%** |
| Middle names omitted (known limit, see below) | 29.0% | 32.8% |
| No diacritics / legal form omitted / dotted / `S.C. … S.R.L.` | 100 / 100 / 100 / 99.2% | unchanged |

False positives: synthetic innocent names, of which any hit is false:

| Set (400 each; companies 800) | 2.1.0 | 2.2.0 |
|---|---|---|
| Romanian people | 3.2% (13) | 4.0% (16) |
| Romanian people, surname first | 0.0% | 3.5% (14) |
| International people | 1.8% (7) | 2.0% (8) |
| International people, surname first | 0.5% (2) | 1.5% (6) |
| Romanian companies (generated) | 2.0% | 2.0% |

The surname-first rows under 2.1.0 look low for the wrong reason. The same
order-sensitivity that hid false positives also hid true matches. Under 2.2.0,
both orders behave the same.

Labelled corpus (ratchet, `test_eval.py`), changes only:

| Category | 2.1.0 | 2.2.0 |
|---|---|---|
| reordered | 5/6 | 6/6 |
| honorific (new) | 2/4 | 4/4 |
| inverted (new) | 3/4 | 4/4 |
| negatives flagged | 3/17 | 3/17 |

Speed: 1 600 queries against 33 510 names take 2.25 s, against 1.31 s before
(1.4 ms against 0.8 ms per query). A 50 000-row batch spends about 70 s scoring.

## Consequences

**Positive**
- A listed person written surname-first, inverted or with a title is now found.
  Before, one in four such names was missed.
- The corpus ratchet now covers titles and inverted names, so a later change
  cannot silently lose them.

**Negative / accepted trade-offs**
- Person false positives rise slightly: 3 more of 400 Romanian names, 1 more
  of 400 international names. They are weak namesakes in the 0.85–0.87 band
  that review clears from the date-of-birth and nationality evidence
  (ADR 0008). The owner accepted this for the recall gained.
- Scoring time per query rises by about 70%, which is still well within batch
  needs.
- **Middle names omitted remains a known limit (32.8%).** A file that gives
  only `Ion Exemplu` for a listed `Ion Vasile EXEMPLU` is often missed. A fix
  needs a subset-aware scorer, which ADR 0003 rejected for its false
  positives (`token_set_ratio`). It needs its own measurement and ADR, and
  is documented as a limit for users.
- The honorific set is Western and Romanian. Titles common on the lists
  themselves (`Sheikh`, `Haji`, `Mullah`) are not stripped. They are part of
  how those names are published, and stripping them is a separate decision.
