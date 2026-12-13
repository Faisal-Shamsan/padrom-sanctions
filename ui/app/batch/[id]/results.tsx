"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState } from "react";

import { batchExportUrl, getBatchRows } from "@/lib/api";
import type { BatchDetail, BatchRow, ReviewFilter } from "@/lib/types";
import { cn } from "@/lib/utils";

import { EvidenceChips, EvidenceDetails } from "@/components/review/evidence";
import { ReviewPanel } from "@/components/review/review-panel";
import { ReviewStatusBadge } from "@/components/review/review-status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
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
const COLUMNS = 7;

type Tab = ReviewFilter | "all";

export function BatchResults({ batch }: { batch: BatchDetail }) {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>(
    batch.review.needs_review > 0 ? "needs_review" : "all",
  );
  const [page, setPage] = useState(1);
  const [openHit, setOpenHit] = useState<string | null>(null);
  const rows = useQuery({
    queryKey: ["batch-rows", batch.batch_id, tab, page],
    queryFn: () =>
      getBatchRows(batch.batch_id, {
        onlyHits: true,
        review: tab === "all" ? undefined : tab,
        page,
        pageSize: PAGE_SIZE,
      }),
    placeholderData: (prev) => prev,
  });

  const { review } = batch;
  const tabs: { key: Tab; label: string }[] = [
    { key: "needs_review", label: `Needs review (${review.needs_review})` },
    {
      key: "previously_cleared",
      label: `Previously cleared (${review.previously_cleared})`,
    },
    { key: "true_match", label: `True matches (${review.true_match})` },
    { key: "resolved", label: "Resolved" },
    { key: "all", label: `All (${batch.hit_count})` },
  ];

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ["batch-rows", batch.batch_id] });
    void queryClient.invalidateQueries({ queryKey: ["batch", batch.batch_id] });
  }
  const totalPages = rows.data ? Math.max(1, Math.ceil(rows.data.total / PAGE_SIZE)) : 1;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-5 gap-4">
        <Stat label="Rows in file" value={batch.total_rows} />
        <Stat label="Subjects screened" value={batch.screened_count} />
        <Stat label="Subjects skipped" value={batch.skipped_count} />
        <Stat label="Subjects with potential matches" value={batch.hit_row_count} />
        <Stat label="Potential matches" value={batch.hit_count} />
      </div>
      {batch.hit_count > 0 && (
        <div className="grid grid-cols-4 gap-4">
          <Stat label="Hits needing review" value={review.needs_review} />
          <Stat label="Previously cleared" value={review.previously_cleared} />
          <Stat label="Decided false positive" value={review.false_positive} />
          <Stat label="Confirmed true match" value={review.true_match} />
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Evidence</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1 text-sm text-slate-600">
          <p>
            {batch.pending_count === 0
              ? `All ${batch.total_rows} rows processed.`
              : `${batch.total_rows - batch.pending_count} of ${batch.total_rows} rows processed; ${batch.pending_count} not processed.`}{" "}
            A row can hold several subjects (for example a board member and an
            executive): {batch.screened_count} screened, {batch.skipped_count} skipped
            with a reason
            {batch.error_count ? `, ${batch.error_count} with errors` : ""}. The
            report&apos;s Summary sheet reconciles every row, and its Data quality
            sheet lists every flag.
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
          the list entry before any action is taken. Hits cleared in an earlier
          screening of the same, unchanged data are marked previously cleared; they
          stay visible.
        </p>
        <div className="flex flex-wrap gap-2">
          {tabs.map((t) => (
            <Button
              key={t.key}
              size="sm"
              variant={tab === t.key ? "default" : "outline"}
              onClick={() => {
                setTab(t.key);
                setPage(1);
                setOpenHit(null);
              }}
            >
              {t.label}
            </Button>
          ))}
        </div>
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
                <TableHead>Subject</TableHead>
                <TableHead>List entry</TableHead>
                <TableHead>List / reference</TableHead>
                <TableHead className="text-right">Score</TableHead>
                <TableHead>Review</TableHead>
                <TableHead className="w-24" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.isLoading &&
                Array.from({ length: 5 }).map((_, i) => (
                  <TableRow key={i}>
                    <TableCell colSpan={COLUMNS}>
                      <Skeleton className="h-4 w-full" />
                    </TableCell>
                  </TableRow>
                ))}
              {rows.data?.items.flatMap((row) =>
                row.hits.map((hit, i) => (
                  <Fragment key={hit.hit_id}>
                    <TableRow
                      className={cn(
                        hit.review_status === "PREVIOUSLY_CLEARED" && "text-slate-400",
                      )}
                    >
                      <TableCell className="align-top text-slate-500">
                        {i === 0 ? row.row_number : ""}
                      </TableCell>
                      <TableCell className="align-top">
                        {i === 0 && <Subject row={row} />}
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
                        {hit.source_list} ·{" "}
                        {hit.list_details.reference_number ?? hit.list_external_id}
                        <div className="mt-1">
                          <EvidenceChips evidence={hit.evidence} />
                        </div>
                      </TableCell>
                      <TableCell className="text-right">
                        {Math.round(hit.score * 100)}%
                      </TableCell>
                      <TableCell>
                        <ReviewStatusBadge status={hit.review_status} />
                        {hit.latest_decision && (
                          <p className="mt-1 text-xs text-slate-400">
                            {hit.latest_decision.decided_by}
                          </p>
                        )}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            setOpenHit(openHit === hit.hit_id ? null : hit.hit_id)
                          }
                        >
                          {openHit === hit.hit_id ? "Close" : "Review"}
                        </Button>
                      </TableCell>
                    </TableRow>
                    {openHit === hit.hit_id && (
                      <TableRow className="bg-slate-50 hover:bg-slate-50">
                        <TableCell colSpan={COLUMNS} className="p-4">
                          <div className="max-w-2xl space-y-3">
                            <EvidenceDetails
                              details={hit.list_details}
                              evidence={hit.evidence}
                            />
                            <ReviewPanel
                              hitId={hit.hit_id}
                              prior={hit.prior_decision}
                              onRecorded={refresh}
                            />
                          </div>
                        </TableCell>
                      </TableRow>
                    )}
                  </Fragment>
                )),
              )}
              {rows.data?.items.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={COLUMNS}
                    className="py-8 text-center text-slate-400"
                  >
                    {tab === "all"
                      ? "No potential matches in this file."
                      : "No potential matches in this view."}
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
        {rows.data && totalPages > 1 && (
          <div className="flex items-center justify-between text-sm text-slate-600">
            <span>
              Page {page} of {totalPages} — {rows.data.total} subjects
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

/** Who the line is about: name, group, role, context, and how the cell was read. */
function Subject({ row }: { row: BatchRow }) {
  const context = Object.entries(row.context).filter(([, v]) => v);
  const alsoRows = row.fields.also_rows ?? [];
  return (
    <div className="space-y-1">
      <p className="font-medium">{row.fields.name}</p>
      <p className="text-xs text-slate-500">
        {row.group_label}
        {row.role ? ` · ${row.role}` : ""}
        {row.fields.record_id ? ` · ID ${row.fields.record_id}` : ""}
      </p>
      {context.map(([label, value]) => (
        <p key={label} className="text-xs text-slate-500">
          {label}: {value}
        </p>
      ))}
      {row.original && row.original !== row.fields.name && (
        <p className="text-xs text-slate-400">as written: {row.original}</p>
      )}
      {row.notes.length > 0 && (
        <p className="text-xs text-slate-400">{row.notes.join("; ")}</p>
      )}
      {alsoRows.length > 0 && (
        <p className="text-xs text-slate-400">also on rows {alsoRows.join(", ")}</p>
      )}
      {row.flags.length > 0 && (
        <div className="flex flex-wrap gap-1 pt-1">
          {row.flags.map((flag) => (
            <Badge
              key={flag.code}
              variant="outline"
              className="border-amber-300 bg-amber-50 text-amber-900"
              title={flag.text}
            >
              {flag.text}
            </Badge>
          ))}
        </div>
      )}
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
