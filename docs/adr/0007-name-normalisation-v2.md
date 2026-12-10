# ADR 0007: Name normalisation v2 — diacritics, dotted acronyms, legal forms

**Date:** 2026-12-10
**Status:** Proposed
**Amends:** ADR 0003 / ADR 0004 — the normalisation step only. The composite
formula and the 0.85 threshold are **unchanged** (CLAUDE.md rule 2).

## Context

Normalisation v1 (`lowercase → punctuation to spaces → collapse whitespace`)
was designed for single-name lookups. Batch screening of PADROM's portfolio
(ADR 0005) made its gaps measurable. The evaluation harness (`tests/eval`,
`--live` mode against the synced EU and UN lists, 7 451 entries) now reports
recall on deterministic samples of 400 *real* list names, transformed the way
names differ in Romanian back-office data:

| Variant of a real list name                  | v1 (engine 2.0.0) |
|----------------------------------------------|-------------------|
| typed without diacritics (`PARŠIN`→`PARSIN`) | 91.8 %            |
| legal form omitted (`LLC Foo Bar`→`Foo Bar`) | 86.8 %            |
| legal form dotted (`LLC`→`L.L.C.`)           | 94.8 %            |
| recorded Romanian-style (`S.C. Foo Bar S.R.L.`) | **2.0 %**      |

The last line is the serious one: a listed company that appears in a
Romanian client file as `S.C. <name> S.R.L.` was found 8 times out of 400.
Causes:

1. **No diacritic folding.** 6 080 of 32 268 list names (19 %) contain Latin
   diacritics; the EU file includes translations into every EU language,
   Romanian among them. `ș`/`ş`, `ț`/`ţ`, `ă`, `â`, `î` are often missing or
   mixed in client data (comma-below vs. legacy cedilla forms).
2. **Dotted acronyms fall apart.** `S.R.L.` becomes `s r l`: three one-letter
   tokens that distort both scores. 348 list names contain such acronyms.
3. **Legal forms dominate short names.** `S.C. … S.R.L.` adds four tokens of
   noise to a two- or three-word name. Entity names on the lists begin or end
   with forms in many languages (`JSC` 518, `LLC` 322, `Company` 296, `Ltd`
   119, `Rt` 201, `Kft` 96, `Co` 90, …).

## Decision

Normaliser v2, applied **identically** to queries and to list names (the
index is rebuilt with it), in this order:

1. **Fold diacritics**: Unicode NFKD, drop combining marks, lowercase, then map
   the Latin letters NFKD does not decompose (`ł ø æ œ ß đ ħ ı ə ĸ þ ð`).
   Comma-below and cedilla forms of Romanian letters therefore agree.
2. **Collapse dotted acronyms**: a run of two or more `letter.` pairs loses its
   dots (`S.R.L.`→`srl`, `L.L.C.`→`llc`, `V.V.`→`vv`).
3. Punctuation (and `_`) to spaces, collapse whitespace — as in v1.
4. **Strip legal forms at the start and end of the name only**, longest phrase
   first, repeatedly, never leaving zero tokens. The list (`LEGAL_FORMS` in
   `matcher.py`) covers Romanian (`srl`, `sa`, `sc`, `societatea pe actiuni`,
   `societate cu raspundere limitata`, …), English (`ltd`, `limited`, `llc`,
   `inc`, `corp`, `corporation`, `co`, `company`, `joint stock company`, …),
   transliterated CIS forms (`jsc`, `pjsc`, `ooo`, `ao`, `zao`, …), common
   European forms (`gmbh`, `ag`, `bv`, `kft`, `rt`, `sro`, …) and Gulf
   free-zone forms (`fze`, `fzco`). Very short tokens that are also name
   particles (`as`, `ab`, `ad`, `if`, …) are deliberately excluded.

`ENGINE_VERSION` becomes **2.1.0**, so every screening records which
normaliser produced it.

**Counterparty identity is decoupled from matching.** The subject hash used to
carry review decisions over (ADR 0006) previously reused the matching
normaliser; changing it would have silently changed every stored hash and
re-alerted every earlier clearance. `review.priors.canonical` now holds the v1
rules, frozen, with a golden-value test.

Out of scope (each needs its own ADR and harness evidence): Cyrillic/Arabic
transliteration, partial-name matching (missing middle names: corpus recall 2/5),
and word-order robustness (the known strict-xfail case), which are properties
of the scoring formula, not the normaliser.

## Evidence (harness, threshold 0.85, live lists synced 2026-12-10)

| Measure                                   | v1 2.0.0      | v2 2.1.0       |
|-------------------------------------------|---------------|----------------|
| Recall: no diacritics                     | 367/400 91.8 %| 400/400 100 %  |
| Recall: legal form omitted                | 347/400 86.8 %| 400/400 100 %  |
| Recall: legal form dotted                 | 379/400 94.8 %| 400/400 100 %  |
| Recall: `S.C. <name> S.R.L.`              | 8/400 2.0 %   | 397/400 99.2 % |
| Labelled corpus recall (all positives)    | 28/33         | 29/33          |
| Labelled corpus negatives flagged         | 3/17          | 3/17           |
| FP: 400 common Romanian person names      | 13 (3.2 %)    | 13 (3.2 %)     |
| FP: 800 generated Romanian company names  | 0 (0.0 %)     | 16 (2.0 %)     |

The 16 company false positives are 4 distinct names, each flagged in all four
legal-form spellings: `Euro Trading` → *European Trading Company LLC*,
`Dacia Transport` → *Mada Transport*, `Banat Trading` → *Rahat Trading Company*,
`Banat Service` → *Banca Finservice S.A.*. Once legal forms are gone, short
two-word company names sit closer together. These are reviewable near
misses rather than noise; the first arguably deserves review.

## Consequences

**Positive**
- A listed company is found however its legal form is written in the client
  file (99–100 % on real names, up from 2–95 %).
- The four spellings of the same company now always give the same result.
- Names typed without Romanian (or other) diacritics are found.
- EU translations that differ only in diacritics de-duplicate: 32 067 → 31 436
  indexed names. Matching cost under 2.1.0: 0.85 ms/query (1 600 company
  queries); normalising all 32 268 list names at index build takes 0.7 s, once
  per list version.

**Negative / accepted trade-offs**
- More alerts on short company names (2.0 % of generated Romanian company
  names, from 0 %). Accepted: missing a listed company is the worse failure;
  each alert is reviewable, and previously-cleared carry-over (ADR 0006)
  stops the same one recurring every month.
- Stripping applies to person names too, because the screened name's type is
  not always known; a person whose first or last token is a legal-form token
  (e.g. `Co`) is compared without it, on both sides.
- Folding conflates letters that a native reader distinguishes (`ș`/`s`). This
  is intended for matching; the original names are still shown and stored.
- Scores of existing screenings are not recomputed; each records engine
  2.0.0 or 2.1.0. A rescreen under 2.1.0 can produce different hits.
