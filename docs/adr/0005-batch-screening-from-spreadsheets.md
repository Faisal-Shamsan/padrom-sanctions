# ADR 0005: Batch screening from spreadsheet uploads

**Date:** 2026-12-10
**Status:** Proposed

## Context

PADROM has asked whether a file of counterparties (policyholders, claimants,
brokers, suppliers, reinsurance partners) can be uploaded and every row screened
against the EU and UN lists. The exact file layout is not yet known, so the design
must handle arbitrary column layouts.

Compliance expectations for bulk screening (Wolfsberg sanctions screening
guidance, EBA guidelines on restrictive measures, industry practice):
- every input row is accounted for (screened, skipped with a reason, or errored);
- results state **which list versions** were used and with what settings;
- every potential match is reviewable, with the evidence to clear or escalate it;
- the portfolio can be **rescreened** when lists change.

PoC constraints (CLAUDE.md rule 5) rule out Redis, Celery, Kafka and similar.

## Decision

### Flow
1. **Upload** `POST /v1/batch` (multipart): `.xlsx` or `.csv`, optional `sheet`
   and `header_row`. The API parses the file, stores each row's cell values as
   text in a staging table, records filename, size and **SHA-256**, and **discards
   the file bytes**. The response contains the headers, sheet names, a 20-row
   preview, the row count and a **suggested column mapping**.
2. **Map and start** `POST /v1/batch/{id}/start` with the confirmed mapping.
   Mapping targets: `full_name` **or** `first_name` + `last_name` (required);
   `record_id`, `entity_type`, `date_of_birth`, `country`, `national_id`
   (optional). On start, staged rows are reduced to the mapped columns only.
3. **Run** in the background; `GET /v1/batch/{id}` reports status and progress.
4. **Results** `GET /v1/batch/{id}/rows` (filterable) and
   `GET /v1/batch/{id}/export` (Excel workbook).

Mapping suggestions are produced by the API from English and Romanian header
synonyms (e.g. `nume`, `denumire`, `prenume`, `CNP`, `CUI`, `tip persoana` with
PF/PJ → PERSON/ENTITY). The UI only presents and confirms them (CLAUDE.md rule 3).

**Re-uploads of the same layout** (same header signature) are pre-filled with the
mapping last confirmed for that layout. To tell a column the user deliberately
left unmapped from one the suggester did not recognise at the time, the
header-based suggestion is stored on the batch (`suggested_mapping`) when it
starts. On reuse, an unmapped field is filled from today's suggestion only if
that batch's stored suggestion did not already propose the same column (so it is
newly recognised), the column is free, and the field is not a name field (the
name source is never changed silently). For batches without a stored suggestion
every such gap is filled. Filled fields are returned as `mapping_additions` and
highlighted in the UI; the user confirms the mapping as always. This matters for
data minimisation: a CNP column left out on purpose is not re-proposed.

### Background execution without new infrastructure
- A **Postgres-backed job queue**: an asyncio worker started in FastAPI's
  `lifespan` claims `QUEUED` batches with `SELECT … FOR UPDATE SKIP LOCKED`.
- Rows are processed in chunks (default 500) with a commit per chunk, giving
  progress reporting and **resumability**: on restart, rows that already have a
  result are skipped. A heartbeat column lets a restarted worker re-queue a batch
  whose worker died.
- The worker uses its own `AsyncSessionLocal()` session. Scoring uses the ADR 0004
  engine in a thread; no DB access happens off the event loop (rule 4).
- The name index is **snapshotted at job start**; the batch records the list
  versions it used. A sync during a job cannot mix versions within one batch.
- Distinct normalised names are scored once and the result is fanned out to every
  row with that name. Each row still gets its own `screening_log` record.

### Data model (new tables)
- `screening_batch`: file metadata and SHA-256, `column_mapping` (JSONB), status
  (`UPLOADED`, `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`), row counters,
  list versions used, engine version, threshold used, `created_by`, timestamps,
  heartbeat, error.
- `batch_row`: batch id, original row number, values (JSONB), status
  (`PENDING`, `SCREENED`, `SKIPPED`, `ERROR`), skip reason, `screening_log_id`.
- `screening_log` gains a nullable `batch_id`.
- Status columns are `Text` validated by Python `StrEnum`s, not new Postgres enums,
  so Alembic autogenerate keeps working (it does not detect enum value changes).

### File handling
- **New dependencies:** `openpyxl` (read/write `.xlsx`) and `defusedxml` (openpyxl
  uses it automatically to harden XML parsing). No pandas.
- `.xlsx` read with `read_only=True, data_only=True`; `.csv` via stdlib `csv`
  (UTF-8 with BOM handling; `;` or `,` delimiter sniffed).
- `.xls` and `.xlsm` are rejected with a message asking for `.xlsx` or `.csv`.
- All cells are read as text. Integral floats are written without `.0`, dates as
  ISO `YYYY-MM-DD`, so IDs such as CNP/CUI are not corrupted.
- Blank rows and rows with no usable name are `SKIPPED` with a reason.
- Limits via environment: `BATCH_MAX_FILE_MB` (default 10), `BATCH_MAX_ROWS`
  (default 50 000), `BATCH_CHUNK_SIZE` (default 500).

### Export (what compliance receives)
An `.xlsx` workbook generated by the API:
- **Summary** — file name and SHA-256, who ran it, start/end time, list versions
  (sync time and entry count per list), engine version, threshold, and the
  reconciliation `total = screened + skipped + errored`, hit counts.
- **Results** — every input row: original row number, mapped values, status, hit
  count, top score, top match.
- **Hits** — one line per hit: input name, matched name, primary/alias, list,
  list reference, entity type, score (and, from Phase 2, the review decision).
- **Skipped** — row number and reason.
- Cells beginning with `=`, `+`, `-` or `@` are prefixed with `'` (formula
  injection). Header row frozen, autofilter on.

### List freshness
- If any list's last sync is older than `LIST_MAX_AGE_DAYS` (default 7) the
  batch response and export carry a visible **stale-list warning**.

### Data protection
- Uploaded files may contain personal data (e.g. CNP). Only mapped columns are
  retained after start; batches never started are purged after 24 hours. The
  long-term retention period is for PADROM's DPO to decide.
- This PoC has no authentication. **Real portfolio data must not be loaded into
  it without DPO approval**; use synthetic or anonymised files.

## Consequences

**Positive**
- Bulk screening without new infrastructure; jobs survive restarts.
- Arbitrary file layouts via mapping; repeat uploads can reuse a saved mapping.
- Output is reconcilable and states exactly what was screened against what.

**Negative / accepted trade-offs**
- Two new production dependencies (`openpyxl`, `defusedxml`).
- The in-process worker shares CPU with the API; a large batch slows interactive
  screening while it runs. Acceptable for a PoC.
- `created_by` is self-declared until authentication exists.

**Follow-up**
- Review workflow and previously-cleared suppression: ADR 0006.
- Delta rescreening (new list entries against a stored portfolio) is out of scope;
  it would need a counterparty master and its own data-protection assessment.
