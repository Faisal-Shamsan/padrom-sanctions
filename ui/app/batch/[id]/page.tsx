"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";

import { getBatch } from "@/lib/api";
import type { BatchDetail } from "@/lib/types";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";

import { BatchStatusBadge } from "../status-badge";
import { BatchResults } from "./results";
import { MappingForm } from "./mapping-form";

const ACTIVE: BatchDetail["status"][] = ["QUEUED", "RUNNING"];

export default function BatchDetailPage() {
  const { id } = useParams<{ id: string }>();

  const { data: batch, isLoading, isError, error } = useQuery({
    queryKey: ["batch", id],
    queryFn: () => getBatch(id),
    // Poll while the worker is screening
    refetchInterval: (query) =>
      query.state.data && ACTIVE.includes(query.state.data.status) ? 1500 : false,
  });

  return (
    <div className="space-y-6">
      <Link href="/batch" className="text-xs text-slate-500 hover:text-slate-900">
        ← All batches
      </Link>

      {isLoading && <Skeleton className="h-8 w-64" />}
      {isError && (
        <Alert variant="destructive">
          <AlertTitle>Could not load the batch</AlertTitle>
          <AlertDescription>{error.message}</AlertDescription>
        </Alert>
      )}

      {batch && (
        <>
          <div>
            <h1 className="flex items-center gap-3 text-2xl font-bold text-slate-900">
              {batch.filename}
              <BatchStatusBadge status={batch.status} />
            </h1>
            <p className="mt-1 text-sm text-slate-500">
              {batch.total_rows} rows
              {batch.sheet_name ? ` · sheet "${batch.sheet_name}"` : ""} ·
              uploaded {new Date(batch.created_at).toLocaleString()}
              {batch.created_by ? ` by ${batch.created_by}` : ""}
            </p>
          </div>

          {batch.stale_list_warning && (
            <Alert variant="destructive">
              <AlertTitle>Sanctions lists may be out of date</AlertTitle>
              <AlertDescription>{batch.stale_list_warning}</AlertDescription>
            </Alert>
          )}

          {batch.status === "UPLOADED" && <MappingForm batch={batch} />}
          {ACTIVE.includes(batch.status) && <Progress batch={batch} />}
          {batch.status === "FAILED" && (
            <Alert variant="destructive">
              <AlertTitle>Screening failed</AlertTitle>
              <AlertDescription>
                {batch.error ?? "An unexpected error occurred."} Rows screened
                before the failure are shown below.
              </AlertDescription>
            </Alert>
          )}
          {(batch.status === "COMPLETED" || batch.status === "FAILED") && (
            <BatchResults batch={batch} />
          )}
        </>
      )}
    </div>
  );
}

function Progress({ batch }: { batch: BatchDetail }) {
  // Progress counts rows; the screened and skipped counters count subjects
  const done = batch.total_rows - batch.pending_count;
  const percent = batch.total_rows ? Math.round((done / batch.total_rows) * 100) : 0;
  return (
    <div className="max-w-xl space-y-2">
      <div className="flex justify-between text-sm text-slate-600">
        <span>{batch.status === "QUEUED" ? "Waiting to start…" : "Screening…"}</span>
        <span>
          {done} / {batch.total_rows} rows
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
        <div
          className="h-full bg-slate-900 transition-all"
          style={{ width: `${percent}%` }}
        />
      </div>
    </div>
  );
}
