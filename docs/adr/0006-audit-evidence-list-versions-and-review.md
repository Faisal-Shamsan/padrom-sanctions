# ADR 0006: Audit evidence — list versions, hit snapshots and review decisions

**Date:** 2026-12-10
**Status:** Proposed

## Context

ADR 0002 refreshes each list by deleting and re-inserting all its rows, which
gives every entry a new UUID on every sync. Migration `b1c2d3e4f5a6` set
`screening_log.matched_entry_id` to `ON DELETE SET NULL` so that re-sync would not
fail. The consequence is that **every re-sync erases what past potential matches
matched against**. A reviewer cannot reconstruct why a counterparty was flagged
last month — a basic audit expectation for sanctions screening.

There is also no record of which list version a screening used, and no way to
record a reviewer's decision on a potential match. With batch screening (ADR 0005)
producing many alerts at once, both become essential.

## Decision

### List versions — `list_sync`
- A new `list_sync` row is written for each list on each successful sync:
  `id`, `source_list`, `synced_at`, `entry_count`, `content_sha256` (of the
  downloaded XML). It is written in the same transaction as the list replacement.
- ADR 0002's full-replace strategy is **kept**; `list_sync` provides the version
  identity that full replace lacks.
- The latest `list_sync` id per list is the **list fingerprint** used by the
  matching engine (ADR 0004).

### Screening metadata — `screening_log` (new nullable columns)
- `best_score` — highest composite score seen, even below threshold.
- `engine_version` — matching engine version (ADR 0004).
- `threshold_used` — the threshold in force at screening time.
- `list_sync_ids` — the list versions screened against.
- Legacy rows keep `NULL` in these columns. `matched_entry_id` is kept for
  backward compatibility (top hit) but is no longer the evidence of record.

### Hit evidence — `screening_hit` (snapshot)
- One row per hit, for single and batch screenings:
  `screening_log_id`, `rank`, `score`, `matched_name`, `matched_name_kind`
  (`PRIMARY` | `ALIAS`), and a **snapshot** of the list entry —
  `source_list`, `list_external_id`, `entity_type`, `primary_name`,
  `list_sync_id` — plus a nullable `sanction_entry_id` (`ON DELETE SET NULL`).
- Because the evidence is copied, it **survives every future re-sync**.

### Review decisions — `hit_decision` (Phase 2)
- **Append-only**: a new decision row supersedes the previous one; nothing is
  updated or deleted. Fields: `hit_id`, `decision` (`FALSE_POSITIVE`,
  `TRUE_MATCH`, `NEEDS_INFO`), `reason_code` (`DIFFERENT_DOB`,
  `DIFFERENT_NATIONALITY`, `PERSON_VS_ENTITY`, `COMMON_NAME`, `OTHER`),
  `comment`, `decided_by`, `decided_at`.
- `decided_by` is a self-declared reviewer name until authentication exists; the
  UI labels it as such.

### Previously-cleared suppression on rescreening (Phase 2)
- A new hit is labelled **previously cleared** when a `FALSE_POSITIVE` decision
  exists for the same counterparty key (record id + hash of the screened
  attributes) **and** the same list entry (`source_list`, `list_external_id`) with
  unchanged list content.
- Previously cleared hits are **shown, never hidden**.
- The label is **not applied** if the counterparty's screened attributes changed,
  the list entry changed, or the list entry is new — following OFAC guidance that
  false-hit lists must not suppress alerts from list additions or changes.

### Status columns
- New status/decision columns are `Text` validated by Python `StrEnum`s, not
  Postgres enums, so Alembic autogenerate keeps working.

## Consequences

**Positive**
- Every potential match remains explainable after any number of re-syncs.
- Each screening states which list versions, engine and threshold produced it.
- Decisions are attributable and tamper-evident by construction (append-only).

**Negative / accepted trade-offs**
- Hit data is duplicated from `sanction_entry` (small; the point is immutability).
- Screenings made before this change have already lost their match reference
  (`matched_entry_id` was nulled by earlier re-syncs); that cannot be recovered.
- Reviewer identity is not authenticated in the PoC.
