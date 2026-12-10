// TypeScript types mirroring the Pydantic schemas defined in api/src/.
// Keep these in sync manually until OpenAPI codegen is set up.

// Screening
export interface ScreenEntityRequest {
  external_id: string;
  name: string;
}

export interface MatchedEntry {
  entry_id: string;
  primary_name: string;
  source_list: string;
  score: number;
  external_id: string;
  entity_type: string;
  /** The list name (primary or alias) that scored best. */
  matched_name: string;
  matched_name_kind: "PRIMARY" | "ALIAS";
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
}

// History
export interface HistoryItem {
  screening_id: string;
  external_id: string;
  queried_name: string;
  result: "POTENTIAL_MATCH" | "NO_MATCH";
  score: number;
  screened_at: string;
  duration_ms: number;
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
