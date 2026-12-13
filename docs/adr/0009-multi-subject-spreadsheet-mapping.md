# ADR 0009: Several subjects per row, context columns and name-cell parsing

**Date:** 2026-12-12
**Status:** Accepted (approved by the system owner on 2026-12-13, after the
revision of the same day that brought it in line with the implementation)
**Amends:** ADR 0005 (mapping model, what is kept after start); ADR 0006 (the
subject key when a file has no ID column)

## Context

ADR 0005 maps one name per row: one row is one counterparty. The first real file
PADROM sent, a list of reinsurers with their governance, breaks that model in
several ways. It is a common shape for due-diligence files on corporate
counterparties.

- **Two groups of people per row.** Board members (name, nationality, birth
  year) and executives (name, nationality, birth year) sit side by side in one
  row, each group with its own columns. Both birth-year columns share the same
  header.
- **Context the reviewer needs.** The company each person belongs to is in a
  merged cell beside its people. ADR 0005 keeps only mapped identity fields, so
  the result line cannot say which reinsurer a person belongs to. Merged cells
  are now filled across their range by the parser (commit 1d9be82).
- **What a cell holds is not just a name.** Examples:
  - `Name - CEO`, `Name (CEO)` and `Mr. Name, Chairman`;
  - `Chairman of the supervisory board: Prof Name`;
  - `SURNAME, Given names`;
  - a name followed by a date and a country;
  - in the shareholder column, `Ultimate parent company: Name Ltd`, and
    sometimes two companies in one cell.
- **Data-quality problems must be visible.** One company's rows are shifted
  one column left, so a nationality ("German") sits in the name column. Some
  rows have a nationality but no name. Some people appear twice: the chairman
  is also listed as an executive.

Without a mapping that matches the file, a user has to upload the same file
once per group and lose the company on every row. A one-off script per file is
not acceptable for a compliance control: it would bypass the recorded mapping,
the list versions and the review workflow.

## Decision

### 1. Mapping v2: subject groups and context columns
```
BatchMapping
  groups:   1..10 SubjectGroup
  context:  0..10 ContextColumn
SubjectGroup
  label              "Board member", "Executive", "Company", "Shareholder"
  kind               PERSON | ENTITY | ANY       (how cells are parsed; type evidence)
  full_name | first_name + last_name            (as in ADR 0005)
  record_id, entity_type, date_of_birth, country, national_id, role   (optional)
ContextColumn
  column, label      shown on every result line of the row ("Company")
  part_of_key        used to identify the subject when no record id is mapped
```
- A column may serve as context and also as a group's name. For example, the
  company column is both context for the people and the name of a "Company"
  group. Name columns cannot be shared between groups. Within a group, each
  column is used once.
- The ADR 0005 flat mapping remains valid input. It is read as one group of
  kind ANY with no context, so stored batches and existing API clients keep
  working.
- Suggestions extend the ADR 0005 synonym table:
  - board, executive, shareholder and beneficial-owner headers in English and
    Romanian, plus company and nationality headers;
  - each name column becomes its own group;
  - each group takes the nearest unclaimed attribute columns to the right of
    its name column.

  The suggestion is still only a proposal: the user confirms it (rule 3).

### 2. One record per subject: `batch_subject`
- A row yields zero or more subjects: group × the names found in the group's
  name cell. Each subject has its own screening log, hits, review and carry-over.
- `batch_subject` columns: `batch_id`, `row_number`, `group_index`,
  `ordinal`, `fields` (JSONB), `parse` (JSONB), `status`, `skip_reason` and
  `screening_log_id`. They are unique on
  (`batch_id`, `row_number`, `group_index`, `ordinal`).
- `batch_row` stays the raw staging table. Its cells are cleared once the row
  is processed, which keeps ADR 0005's data minimisation. Rows already
  processed under ADR 0005 are migrated as subject 0 of group 0, so their
  results, review and export are unchanged.
- Batch counters: `screened_count` and `skipped_count` now count subjects.
  `hit_row_count` counts subjects with at least one hit. `total_rows` and
  progress still count rows.

### 3. Name-cell parsing (input side only, recorded)
A pure function turns a cell into one or more names. It records, for each name,
the original cell, the role it removed and a note of every change. The screened
name and the original cell both appear in the report, so an auditor can see
exactly what was screened.

| Rule | PERSON | ENTITY | ANY |
|---|---|---|---|
| Role after ` - ` / ` – ` (spaces required; `Karuth-Zelle` is a surname) | yes | yes | yes |
| Role prefix `Role: Name` | yes | yes | yes |
| Trailing `(…)` as role | yes | no (part of names: `Holdings (Ireland) Ltd`) | no |
| `Name, Role` when the part after the comma is a known role word | yes | no | no |
| Trailing role abbreviation (`Name CEO`; only when 3+ words remain, from a fixed list: CEO, CFO, COO, CUO, CRO…) | yes | no | no |
| Former name: a part written `(ex Name)`, `former Name`, `f/k/a Name` or `fosta Name`, usually on its own line | screened as a separate name; a note | same | same |
| `SURNAME, Given` (one comma, the other part not a role) | read as one name; a note | no | no |
| Honorific prefixes (`Mr`, `Dr`, `Prof`, `Dl`, `Dna`…) | removed; a note | no | no |
| Split into several names on newline, `;`, ` / `, ` and `, ` & `, ` și ` | yes | newline and `;` only | newline and `;` only |
| A comma never splits | yes | yes | yes |
| Junk tokens (numbers, `Jul-20`); trailing country words only alongside junk | removed; a flag | no | no |

A former name is screened because a listed entity may appear on a sanctions
list under its old name. In the first real file this gave 21 company names for
20 reinsurers.

The role lexicon and honorific list live in one data module, extendable without
code changes. Matching itself also strips leading honorifics (ADR 0010). The
cell parser handles everything else, which is input-specific.

### 4. Data-quality flags
Each subject may carry flags. The report has a Data quality sheet listing every
flag with its row, cell and what the system did.

| Flag | Effect |
|---|---|
| `name_is_country` (the name is a country or nationality only, at most 3 words) | screened and flagged "possible column shift": not skipped, because "Jordan" or "Georgia" can be a real name. PERSON and ANY groups only: in an ENTITY group a state can be a real shareholder ("Republic of …") |
| `name_has_no_letters` | subject skipped |
| `attributes_without_name` (the group's other columns have values, the name is empty) | subject skipped, so it is accounted for |
| `name_cleaned` (junk removed) | screened; the original is shown |
| `free_text` (more than 6 words, at least one of them a word typical of a sentence, such as "is", "which", "including" or "este" (the list is in `lexicon.py`): a sentence, not a name) | screened as written; a reviewer should check it. Word count alone is not used, because long insurer names are common |
| `birth_data_unreadable`, `country_unrecognised` | screened; evidence shows UNKNOWN |
| `duplicate_subject` (the same name and context in two different groups, e.g. a chairman who is also listed as an executive) | screened in each group; each line names the other ("Also Executive (row 12)"). Worked out when the report is built and shown in the report only; it is not stored and the API's subject list does not show it |

### 4a. Repeats within a group are screened once
A merged cell repeats the same value on every row of its block, so the company
(or a shareholder) of a 7-row block would be screened 7 times. Within one batch,
a subject identical to one already recorded in the same group (same name, date
of birth, country, national id, type, record id and context values, compared
canonically) is not screened again. The first occurrence lists the other rows
in `also_rows`, and the report shows them in an "Also on rows" column. Every row
is still accounted for. Subjects in different groups are never merged: that is
the `duplicate_subject` case above.

### 5. Subject key without an ID column (amends ADR 0006)
ADR 0006 gives a row with no mapped record id no key, so it never inherits a
decision. For counterparty files without IDs, that would mean re-reviewing every
cleared namesake on every rescreening. Now, when no record id is mapped and
context columns are marked `part_of_key`, the key is the canonical text
(`review.priors.canonical`) of those context values plus the subject's name:
for example `company + name`. The subject hash is unchanged (name, date of
birth, national id, country, type), so any change to the person's data still
re-alerts. With no key columns marked, the ADR 0006 behaviour is unchanged.

### 6. What is kept (amends ADR 0005 data minimisation)
After a row is processed, only the mapped fields of each subject are kept:
- the group's mapped columns;
- the role and the original name cell;
- the values of the mapped context columns.

Unmapped columns are discarded as before. Context columns are kept only because
the user mapped them.

## Consequences

**Positive**
- A due-diligence file of the shape above screens in one upload, with each
  person's group, role and company on the result line.
- Every cell is accounted for: screened, skipped with a reason, flagged, or
  listed under the subject it repeats.
- Rescreening the same counterparty list next year carries cleared namesakes
  over, unless their data or the list entry changed.

**Negative / accepted trade-offs**
- The parsing rules are heuristics. They are deliberately conservative (no comma
  splitting, entity names left intact) and fully visible in the report. A name
  that is parsed wrongly is visible to the reviewer. It is not silently dropped.
- `hit_row_count` keeps its name for API compatibility but now counts subjects.
- One more table, plus a data migration for batches processed before this
  change.
- A shifted column block cannot be repaired by mapping. It is detected and
  flagged, and the source file must be corrected.
