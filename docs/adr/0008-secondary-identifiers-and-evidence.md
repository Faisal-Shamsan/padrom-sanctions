# ADR 0008: Secondary identifiers and review evidence

**Date:** 2026-12-10
**Status:** Accepted (approved by the system owner on 2026-12-13, including the
amendment of 2026-12-12 on nationality cells)
**Related:** ADR 0004 (ingestion), ADR 0005 (batch), ADR 0006 (hit snapshots,
review), ADR 0007 (normaliser)

## Context

Matching is on names only. A reviewer clearing a potential match needs the
identifiers that tell two people with similar names apart: date of birth,
nationality, person vs. company, and the public list reference. Until now these
stayed buried in `sanction_entry.raw_xml`, and the "List reference" shown in the
results and the Excel export was the internal `logicalId`/`DATAID`, not the
reference a compliance officer looks up (`EU.320.35`, `QDi.014`).

What the lists provide (live feed, 2026-12-10):

| | EU persons (4 593) | UN persons (733) | Entities (2 125) |
|---|---|---|---|
| Public reference number | 100 % | 100 % | 100 % |
| At least one date of birth | 85 % (3 905) | 93 % (680) | — |
| Citizenship / nationality | 61 % (2 796) | 86 % (631) | — |
| Birth place / address country | 54 % | 82 % | 81 % |

Dates come exact (`1957-01-01`), year only, year and month, approximate
(`circa`, UN `APPROXIMATELY`) or as a range (`yearRangeFrom/To`, UN `BETWEEN`).
The EU gives ISO alpha-2 codes; the UN gives country names in UN style
(`Iran (Islamic Republic of)`).

PADROM's files are expected to carry a person/company flag (PF/PJ), a CNP or
CUI, and possibly a date of birth and a country. A valid CNP encodes the date of
birth.

In the evaluation harness, 12 of the 15 hits produced by 400 common Romanian
person names are on list entries that state a date of birth, and 2 are on
entries that are not persons at all (e.g. the Russian Navy via the Romanian
alias "Marina rusă"). With the client's date of birth or type at hand, these are
quick to clear.

## Decision

### Parse and store, then snapshot
- Ingestion parses, per entry: `reference_number` (EU `euReferenceNumber`, UN
  `REFERENCE_NUMBER`) and `details` (JSONB): `birth_dates` (each with `date`,
  `year`, `month`, `year_from`, `year_to`, `circa`), `nationalities` (ISO
  alpha-2, from citizenship / nationality) and `countries` (ISO alpha-2, birth
  place and address). Only what the source states is recorded. Country names
  that cannot be resolved, EU code `00` and date notes such as "30-35 years old"
  are dropped.
- New nullable columns: `sanction_entry.reference_number`, `sanction_entry.details`,
  and on `screening_hit` the snapshot `list_reference_number` and `list_details`
  (copied at screening time, like the rest of the hit snapshot in ADR 0006).
- **No migration backfill.** Parsing XML in a migration would tie it to
  application code that will change. Values appear at the next sync (a full
  replace, ADR 0002); until then evidence reads "unknown". Hits made before the
  change have no details.

### Countries without a new dependency
- `src/screening/countries.py` holds ISO 3166-1 alpha-2/alpha-3 codes and English
  names (generated from the Debian `iso-codes` data; ISO codes and names are
  public reference data), UN-style and common English variants, and Romanian
  names for about 100 countries, written by hand. Matching is case-, diacritic-
  and word-order-insensitive (`Iran, Islamic Republic of` =
  `Iran (Islamic Republic of)`).
- An unrecognised input yields "not recognised", never a mismatch.
- `pycountry` would cover more Romanian names but was not added: new
  dependencies need explicit approval in this project.

### Evidence: compare, never decide
For each hit, three checks compare the counterparty's fields with the list
entry. Each check returns `MATCH`, `PARTIAL`, `MISMATCH` or `UNKNOWN`, plus a
one-line detail:

- **Date of birth.** Input formats: ISO, `DD.MM.YYYY` / `DD/MM/YYYY` /
  `DD-MM-YYYY` (day first, as written in Romania), or a year. Without a date of
  birth, the date encoded in a **valid** CNP is used (check digit verified,
  century digit 1–6). Rules per listed date: an exact date gives MATCH if
  equal, PARTIAL if the same year, otherwise MISMATCH. A year (or year and
  month) gives MATCH if equal and PARTIAL if the month differs. `circa` widens
  by ±2 years. Ranges are inclusive. The best result across listed dates wins.
- **Country.** MATCH if the file's country is a listed nationality or a listed
  birth or address country. MISMATCH if the list states countries and none
  agree. UNKNOWN otherwise.
- **Type.** File PERSON/ENTITY (from the PF/PJ column, or PERSON implied by a
  valid CNP) against the list entry's type.

Evidence is **derived at read time** from the stored row fields and the hit
snapshot. It is versioned (`EVIDENCE_VERSION`) and recorded in the Excel
Summary.

**Evidence never changes the score, the ranking, the result or the review
status, and it never closes an alert.** Wolfsberg and regulator guidance treats
secondary identifiers as the reviewer's tools. Automatic discounting would need
tuning and its own ADR. A "DOB differs" chip makes the reviewer faster; the
reviewer still records the decision (ADR 0006).

### Where it appears
- API: every hit (single and batch) carries `list_details` and `evidence`.
- Single screening accepts optional `date_of_birth`, `country` and
  `entity_type`. These are used for evidence and are part of the counterparty
  identity hash (ADR 0006). They are not stored in clear for single screenings.
- UI: chips (`DOB: differs`) on each hit, with the details in the review panel.
  The list reference shown is the public reference number.
- Excel Hits sheet: `List reference` is now the public reference, and the
  internal id moves to `List ID`. New columns: the list's dates of birth,
  nationalities and other countries, and each check with its detail.

## Consequences

**Positive**
- Most person false positives can be cleared from the screen without opening
  the list entry; the reason (`DIFFERENT_DOB`, `PERSON_VS_ENTITY`) is visible.
- Reviewers and auditors see the reference number they recognise.
- A CNP column alone provides date-of-birth and type evidence, so a separate
  DOB column is not required.

**Negative / accepted trade-offs**
- Day-first parsing: a US-style `05/17/1980` is rejected (no 17th month), but
  `05/06/1980` is read as 5 June. Romanian files are day-first.
- Country evidence is weak by nature: a listed person may live in Romania. It is
  shown, not weighed.
- Romanian country names outside the curated set resolve to "not recognised".
- Evidence is recomputed when rules change (`EVIDENCE_VERSION`). The inputs and
  list snapshot it is computed from are immutable.
- Four more nullable columns; `details` is JSONB, not normalised tables. That is
  enough for display and comparison in a PoC.

## Amendment 2026-12-12: nationality cells (evidence 1.1.0)

Real counterparty files give nationality, not country: "German", "Croată",
"USA/Bulgarian", "Amercian". Evidence 1.0.0 recognised 6% of such values in a
real reinsurer file (8 of 126), so the country check was UNKNOWN for almost
everyone. This amendment changes evidence only; the score, the result and the
review status are not affected.

- **Demonyms.** English and Romanian nationality adjectives (`demonyms.py`) are
  part of the country table, on both the file side and the list side. A
  demonym shared by several countries ("Congolese", "Korean", "Guinean") is
  left out on purpose and reads as not recognised.
- **Several values per cell.** File values are split on `/ ; , & +`, "and" and
  "și" when the whole value is not a country name itself ("Bosnia and
  Herzegovina" stays one country). The check is MATCH when any of them agrees.
- **One typo tolerated, file side only.** OSA distance 1, or 2 for values of 11
  or more letters, with the same first letter, and only when a single country
  is nearest. The report marks such a reading "approx.". List data keeps the
  strict lookup.
- **An approximate or partial reading never produces a MISMATCH.** It can
  support a MATCH, but a mismatch is what lets a reviewer clear a hit, so it
  must rest on an exact reading of every value in the cell. Otherwise the
  result is UNKNOWN, with the reason. Neighbouring names such as Iran/Iraq,
  Serbia/Syria and Niger/Nigeria are one or two edits apart, which is why
  this rule exists.
- **No-data markers** ("N/A", "-", "necunoscut") read as no country, not as
  an unrecognised one.

Measured on the same file, once one company's column shift was corrected:
evidence 1.1.0 reads 126 of 126 values, 10 of them approximately (one misspelling
repeated 9 times, plus one other). On the uncorrected file the 9 that fail are
birth years sitting in the nationality column. The batch data-quality checks
(ADR 0009) flag them instead of guessing.
