"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { batchExportUrl, getBatchRows } from "@/lib/api";
import type { BatchDetail } from "@/lib/types";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

const PAGE_SIZE = 25;

export function BatchResults({ batch }: { batch: BatchDetail }) {
  const [page, setPage] = useState(1);
  const rows = useQuery({
    queryKey: ["batch-rows", batch.batch_id, page],
    queryFn: () =>
      getBatchRows(batch.batch_id, { onlyHits: true, page, pageSize: PAGE_SIZE }),
    placeholderData: (prev) => prev,
  });
  const totalPages = rows.data ? Math.max(1, Math.ceil(rows.data.total / PAGE_SIZE)) : 1;

  const accounted =
    batch.screened_count + batch.skipped_count + batch.error_count + batch.pending_count;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-5 gap-4">
        <Stat label="Rows in file" value={batch.total_rows} />
        <Stat label="Screened" value={batch.screened_count} />
        <Stat label="Skipped" value={batch.skipped_count} />
        <Stat label="Rows with potential matches" value={batch.hit_row_count} />
        <Stat label="Potential matches" value={batch.hit_count} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Evidence</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1 text-sm text-slate-600">
          <p>
            Reconciliation: {batch.total_rows} rows = {batch.screened_count} screened +{" "}
            {batch.skipped_count} skipped + {batch.error_count} errors
            {batch.pending_count ? ` + ${batch.pending_count} not processed` : ""}{" "}
            {accounted === batch.total_rows ? "✓" : "— does not reconcile"}
          </p>
          {batch.list_versions.map((v) => (
            <p key={v.list_sync_id}>
              {v.source_list} list: synced {new Date(v.synced_at).toLocaleString()},{" "}
              {v.entry_count} entries{v.stale ? " (out of date)" : ""}
            </p>
          ))}
          <p>
            Matching engine {batch.engine_version} · threshold {batch.threshold_used}
          </p>
          <p className="font-mono text-xs text-slate-400">
            File SHA-256 {batch.file_sha256}
          </p>
          <div className="pt-3">
            <Button asChild>
              <a href={batchExportUrl(batch.batch_id)}>Download Excel report</a>
            </Button>
          </div>
        </CardContent>
      </Card>

      <div className="space-y-2">
        <h2 className="text-lg font-semibold text-slate-900">Potential matches</h2>
        <p className="text-sm text-slate-500">
          A potential match is not a confirmed match. Each one needs review against
          the list entry before any action is taken.
        </p>
        {rows.isError && (
          <Alert variant="destructive">
            <AlertTitle>Could not load results</AlertTitle>
            <AlertDescription>{rows.error.message}</AlertDescription>
          </Alert>
        )}
        <div className="rounded-md border bg-white">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-16">Row</TableHead>
                <TableHead>Name screened</TableHead>
                <TableHead>Record ID</TableHead>
                <TableHead>List entry</TableHead>
                <TableHead>List / reference</TableHead>
                <TableHead className="text-right">Score</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.isLoading &&
                Array.from({ length: 5 }).map((_, i) => (
                  <TableRow key={i}>
                    <TableCell colSpan={6}>
                      <Skeleton className="h-4 w-full" />
                    </TableCell>
                  </TableRow>
                ))}
              {rows.data?.items.flatMap((row) =>
                row.hits.map((hit, i) => (
                  <TableRow key={`${row.row_number}-${hit.rank}`}>
                    <TableCell className="align-top text-slate-500">
                      {i === 0 ? row.row_number : ""}
                    </TableCell>
                    <TableCell className="align-top font-medium">
                      {i === 0 ? row.fields.name : ""}
                    </TableCell>
                    <TableCell className="align-top text-slate-500">
                      {i === 0 ? (row.fields.record_id ?? "—") : ""}
                    </TableCell>
                    <TableCell>
                      <p>{hit.primary_name}</p>
                      {hit.matched_name_kind === "ALIAS" && (
                        <p className="text-xs text-slate-500">
                          matched alias: {hit.matched_name}
                        </p>
                      )}
                      <p className="text-xs text-slate-400">
                        {hit.entity_type.toLowerCase()}
                        {row.fields.entity_type
                          ? ` · file says ${row.fields.entity_type.toLowerCase()}`
                          : ""}
                      </p>
                    </TableCell>
                    <TableCell className="text-slate-500">
                      {hit.source_list} · {hit.list_external_id}
                    </TableCell>
                    <TableCell className="text-right">
                      {Math.round(hit.score * 100)}%
                    </TableCell>
                  </TableRow>
                )),
              )}
              {rows.data?.items.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="py-8 text-center text-slate-400">
                    No potential matches in this file.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
        {rows.data && totalPages > 1 && (
          <div className="flex items-center justify-between text-sm text-slate-600">
            <span>
              Page {page} of {totalPages} — {rows.data.total} rows with matches
            </span>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page === totalPages}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-md border bg-white p-4">
      <p className="text-xs text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold text-slate-900">{value}</p>
    </div>
  );
}
