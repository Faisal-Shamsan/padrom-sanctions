// TypeScript types mirroring the Pydantic schemas defined in api/src/.
// Keep these in sync manually until OpenAPI codegen is set up.

// Screening
export interface ScreenEntityRequest {
  external_id: string;
  name: string;
  /** Optional secondary identifiers, compared with each hit (ADR 0008). */
  date_of_birth?: string;
  country?: string;
  entity_type?: "PERSON" | "ENTITY";
}

/** What the list says about an entry (ADR 0008). */
export interface ListDetails {
  /** Public reference, e.g. EU.320.35 or QDi.014. */
  reference_number: string | null;
  /** As listed: "1957-01-01", "c. 1963", "1960–1962". */
  birth_dates: string[];
  /** ISO alpha-2 codes. */
  nationalities: string[];
  /** Birth place / address countries, ISO alpha-2. */
  countries: string[];
}

export type CheckResult = "MATCH" | "PARTIAL" | "MISMATCH" | "UNKNOWN";

export interface EvidenceCheck {
  result: CheckResult;
  detail: string;
}

/** File vs list. Informs review; never changes the result. */
export interface Evidence {
  date_of_birth: EvidenceCheck;
  country: EvidenceCheck;
  entity_type: EvidenceCheck;
}

export interface MatchedEntry {
  /** Use with /v1/review/hits/{hit_id}/decisions. */
  hit_id: string;
  /** Latest decision on an equivalent earlier hit; null if none or anything changed. */
  prior_decision: PriorDecision | null;
  entry_id: string;
  primary_name: string;
  source_list: string;
  score: number;
  external_id: string;
  entity_type: string;
  /** The list name (primary or alias) that scored best. */
  matched_name: string;
  matched_name_kind: "PRIMARY" | "ALIAS";
  list_details: ListDetails;
  evidence: Evidence;
}

export interface ScreenEntityResponse {
  screening_id: string;
  external_id: string;
  result: "POTENTIAL_MATCH" | "NO_MATCH";
  /** Top hit score; 0 when there is no hit. */
  score: number;
  /** Highest score seen, even below the threshold. */
  best_score: number;
  /** Top hit, kept for compatibility — prefer `hits`. */
  matched_entry: MatchedEntry | null;
  /** Every hit at or above the threshold, ranked by score. */
  hits: MatchedEntry[];
  screened_at: string;
  duration_ms: number;
  /** List versions this screening was checked against. */
  list_versions: ListVersion[];
  /** Set when a list is older than LIST_MAX_AGE_DAYS or none is recorded. */
  stale_list_warning: string | null;
}

// Review (ADR 0006)
export type Decision = "FALSE_POSITIVE" | "TRUE_MATCH" | "NEEDS_INFO";

export type ReasonCode =
  | "DIFFERENT_DOB"
  | "DIFFERENT_NATIONALITY"
  | "PERSON_VS_ENTITY"
  | "COMMON_NAME"
  | "OTHER";

/** Derived by the API from the hit's own decision and any carried-over one. */
export type ReviewStatus =
  | "OPEN"
  | "PREVIOUSLY_CLEARED"
  | "NEEDS_INFO"
  | "FALSE_POSITIVE"
  | "TRUE_MATCH";

export type ReviewFilter =
  | "needs_review"
  | "previously_cleared"
  | "true_match"
  | "resolved";

export interface PriorDecision {
  decision_id: string;
  decision: Decision;
  reason_code: ReasonCode | null;
  comment: string | null;
  decided_by: string;
  decided_at: string;
}

export interface DecisionRecord extends PriorDecision {
  hit_id: string;
}

export interface DecisionRequest {
  decision: Decision;
  reason_code: ReasonCode | null;
  comment: string | null;
  decided_by: string;
}

export interface DecisionHistoryResponse {
  /** Oldest first. */
  items: DecisionRecord[];
}

// History
export type HistorySource = "single" | "batch" | "all";

export interface HistoryItem {
  screening_id: string;
  external_id: string;
  queried_name: string;
  result: "POTENTIAL_MATCH" | "NO_MATCH";
  score: number;
  screened_at: string;
  duration_ms: number;
  /** Set when the screening came from a batch. */
  batch_id: string | null;
}

export interface HistoryResponse {
  items: HistoryItem[];
  total: number;
  page: number;
  page_size: number;
}

// Ingest
export interface ListSyncResult {
  source_list: string;
  inserted: number;
  duration_seconds: number;
  list_sync_id: string;
}

export interface SyncResponse {
  results: ListSyncResult[];
  total_inserted: number;
}

export interface ListStatus {
  source_list: string;
  entry_count: number;
  last_synced_at: string | null;
}

export interface StatusResponse {
  lists: ListStatus[];
}

// Batch screening (ADR 0005)
export type BatchStatus =
  | "UPLOADED"
  | "QUEUED"
  | "RUNNING"
  | "COMPLETED"
  | "FAILED";

export type RowStatus = "PENDING" | "SCREENED" | "SKIPPED" | "ERROR";

/** Column indexes (0-based) per field; null = not in the file. */
export interface ColumnMapping {
  full_name: number | null;
  first_name: number | null;
  last_name: number | null;
  record_id: number | null;
  entity_type: number | null;
  date_of_birth: number | null;
  country: number | null;
  national_id: number | null;
}

/** How a group's name cells are read (ADR 0009). ANY: only rules safe for both. */
export type SubjectKind = "PERSON" | "ENTITY" | "ANY";

/** One kind of subject in each row, such as board members (ADR 0009). */
export interface SubjectGroup extends ColumnMapping {
  label: string;
  kind: SubjectKind;
  /** A column holding the function; null = not in the file. */
  role: number | null;
}

/** A column shown beside every subject of its row ("Company"). */
export interface ContextColumn {
  column: number;
  label: string;
  /** Identifies the subject, with its name, when no record ID is mapped. */
  part_of_key: boolean;
}

/** Mapping v2 (ADR 0009). The API still accepts a flat ColumnMapping. */
export interface BatchMapping {
  groups: SubjectGroup[];
  context: ContextColumn[];
}

export interface ListVersion {
  list_sync_id: string;
  source_list: string;
  synced_at: string;
  entry_count: number;
  stale: boolean;
}

export interface BatchSummary {
  batch_id: string;
  status: BatchStatus;
  filename: string;
  sheet_name: string | null;
  total_rows: number;
  screened_count: number;
  skipped_count: number;
  error_count: number;
  /** Counts subjects (ADR 0009), not rows. */
  hit_row_count: number;
  hit_count: number;
  created_by: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface BatchListResponse {
  items: BatchSummary[];
}

export interface BatchDetail extends BatchSummary {
  file_sha256: string;
  file_size_bytes: number;
  sheet_names: string[];
  header_row: number;
  headers: string[];
  column_mapping: BatchMapping | null;
  suggested_mapping: BatchMapping | null;
  mapping_reused_from: string | null;
  /** Fields added to a reused mapping because their column is newly recognised. */
  mapping_additions: string[];
  preview_rows: string[][];
  /** Rows not processed yet. */
  pending_count: number;
  list_versions: ListVersion[];
  stale_list_warning: string | null;
  engine_version: string | null;
  threshold_used: number | null;
  queued_at: string | null;
  started_at: string | null;
  error: string | null;
  review: ReviewCounts;
}

/** Hits per review status. */
export interface ReviewCounts {
  open: number;
  needs_info: number;
  previously_cleared: number;
  false_positive: number;
  true_match: number;
  /** open + needs_info */
  needs_review: number;
  rows_needing_review: number;
}

export interface BatchHit {
  hit_id: string;
  rank: number;
  score: number;
  matched_name: string;
  matched_name_kind: "PRIMARY" | "ALIAS";
  source_list: string;
  list_external_id: string;
  entity_type: string;
  primary_name: string;
  list_details: ListDetails;
  evidence: Evidence;
  review_status: ReviewStatus;
  /** The decision in force on this hit. */
  latest_decision: DecisionRecord | null;
  /** Carried over from an earlier screening of the same, unchanged data. */
  prior_decision: PriorDecision | null;
}

export interface DataQualityFlag {
  code: string;
  text: string;
}

/** Mapped values of one subject. */
export interface SubjectFields {
  name?: string;
  record_id?: string;
  entity_type?: string;
  date_of_birth?: string;
  country?: string;
  national_id?: string;
  /** Later rows holding the same subject, screened once (ADR 0009). */
  also_rows?: number[];
}

/** One subject of a row (ADR 0009); single-subject files have one per row. */
export interface BatchRow {
  row_number: number;
  group_index: number;
  group_label: string;
  /** Position among the names found in the same cell. */
  ordinal: number;
  status: RowStatus;
  skip_reason: string | null;
  fields: SubjectFields;
  /** Taken off the name cell, or from the group's role column. */
  role: string | null;
  /** The name cell as in the file. */
  original: string | null;
  /** Context column label -> value. */
  context: Record<string, string>;
  /** What the system did to read the name. */
  notes: string[];
  flags: DataQualityFlag[];
  result: "POTENTIAL_MATCH" | "NO_MATCH" | null;
  best_score: number | null;
  hits: BatchHit[];
}

export interface BatchRowsResponse {
  items: BatchRow[];
  total: number;
  page: number;
  page_size: number;
}
