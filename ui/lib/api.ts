import type {
  BatchDetail,
  BatchListResponse,
  BatchRowsResponse,
  ColumnMapping,
  DecisionHistoryResponse,
  DecisionRecord,
  DecisionRequest,
  HistoryResponse,
  HistorySource,
  ReviewFilter,
  ScreenEntityRequest,
  ScreenEntityResponse,
  StatusResponse,
  SyncResponse,
} from "./types";

// The API is reached on the UI's own origin under /api: the reverse proxy
// (production) or the Next.js rewrite in next.config.ts (dev, compose) forwards
// it. NEXT_PUBLIC_API_URL can still point the browser at another origin; that
// needs CORS on the API and is baked in at build time.
const API_BASE = process.env.NEXT_PUBLIC_API_URL || "/api";

// ---------------------------------------------------------------------------
// Internal helper — centralises error handling and JSON parsing
// ---------------------------------------------------------------------------
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  // Multipart bodies must not get a JSON content type: the browser sets the
  // multipart boundary itself.
  const isForm = init?.body instanceof FormData;
  const res = await fetch(`${API_BASE}${path}`, {
    headers: isForm ? undefined : { "Content-Type": "application/json" },
    ...init,
  });

  if (!res.ok) {
    // Surface the API error body if available, otherwise fall back to status text
    let message = `API error ${res.status}: ${res.statusText}`;
    try {
      const body = (await res.json()) as {
        detail?: string | { msg?: string }[];
      };
      if (typeof body.detail === "string") {
        message = body.detail;
      } else if (Array.isArray(body.detail)) {
        // FastAPI validation errors: a list of {loc, msg, ...}
        const messages = body.detail.map((d) => d.msg).filter(Boolean);
        if (messages.length) message = messages.join(" ");
      }
    } catch {
      // ignore JSON parse failure
    }
    throw new Error(message);
  }

  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------------------
// Public API functions — one per endpoint
// ---------------------------------------------------------------------------

/** GET /health — used by the home page to show API reachability. */
export async function getHealth(): Promise<{ status: string }> {
  return request<{ status: string }>("/health");
}

/** POST /v1/screen/entity — submit a counterparty for sanctions screening. */
export async function screenEntity(
  payload: ScreenEntityRequest,
): Promise<ScreenEntityResponse> {
  return request<ScreenEntityResponse>("/v1/screen/entity", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** GET /v1/screen/history — paginated audit log of screening results. */
export async function getHistory(
  page: number,
  pageSize: number,
  source: HistorySource = "single",
): Promise<HistoryResponse> {
  return request<HistoryResponse>(
    `/v1/screen/history?page=${page}&page_size=${pageSize}&source=${source}`,
  );
}

/** POST /v1/ingest/sync — trigger a full re-sync of sanctions lists. */
export async function triggerSync(): Promise<SyncResponse> {
  return request<SyncResponse>("/v1/ingest/sync", { method: "POST" });
}

/** GET /v1/ingest/status — current entry counts and last sync times. */
export async function getIngestStatus(): Promise<StatusResponse> {
  return request<StatusResponse>("/v1/ingest/status");
}

// ---------------------------------------------------------------------------
// Batch screening
// ---------------------------------------------------------------------------

export interface UploadBatchInput {
  file: File;
  createdBy?: string;
  sheet?: string;
  headerRow?: number;
}

/** POST /v1/batch — upload an .xlsx/.csv; returns preview + suggested mapping. */
export async function uploadBatch(input: UploadBatchInput): Promise<BatchDetail> {
  const body = new FormData();
  body.append("file", input.file);
  if (input.createdBy) body.append("created_by", input.createdBy);
  if (input.sheet) body.append("sheet", input.sheet);
  if (input.headerRow) body.append("header_row", String(input.headerRow));
  return request<BatchDetail>("/v1/batch", { method: "POST", body });
}

/** GET /v1/batch — most recent batches first. */
export async function listBatches(): Promise<BatchListResponse> {
  return request<BatchListResponse>("/v1/batch");
}

/** GET /v1/batch/{id} — status, reconciliation and list versions. */
export async function getBatch(batchId: string): Promise<BatchDetail> {
  return request<BatchDetail>(`/v1/batch/${batchId}`);
}

/** POST /v1/batch/{id}/start — confirm the mapping and queue screening. */
export async function startBatch(
  batchId: string,
  mapping: ColumnMapping,
): Promise<BatchDetail> {
  return request<BatchDetail>(`/v1/batch/${batchId}/start`, {
    method: "POST",
    body: JSON.stringify({ mapping }),
  });
}

/** GET /v1/batch/{id}/rows — screened rows with their hits. */
export async function getBatchRows(
  batchId: string,
  options: {
    onlyHits: boolean;
    review?: ReviewFilter;
    page: number;
    pageSize: number;
  },
): Promise<BatchRowsResponse> {
  const params = new URLSearchParams({
    only_hits: String(options.onlyHits),
    page: String(options.page),
    page_size: String(options.pageSize),
  });
  if (options.review) params.set("review", options.review);
  return request<BatchRowsResponse>(`/v1/batch/${batchId}/rows?${params}`);
}

/** URL of the Excel export (a plain download link). */
export function batchExportUrl(batchId: string): string {
  return `${API_BASE}/v1/batch/${batchId}/export`;
}

// ---------------------------------------------------------------------------
// Review decisions (ADR 0006)
// ---------------------------------------------------------------------------

/** POST /v1/review/hits/{id}/decisions — append a decision to a hit. */
export async function recordDecision(
  hitId: string,
  body: DecisionRequest,
): Promise<DecisionRecord> {
  return request<DecisionRecord>(`/v1/review/hits/${hitId}/decisions`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** GET /v1/review/hits/{id}/decisions — every decision on a hit, oldest first. */
export async function getDecisionHistory(
  hitId: string,
): Promise<DecisionHistoryResponse> {
  return request<DecisionHistoryResponse>(`/v1/review/hits/${hitId}/decisions`);
}
