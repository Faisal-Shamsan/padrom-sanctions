"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";

import { getDecisionHistory } from "@/lib/api";
import type { PriorDecision } from "@/lib/types";

import { Skeleton } from "@/components/ui/skeleton";

import { DecisionForm } from "./decision-form";
import { DecisionSummary, PriorDecisionNote } from "./decision-summary";

/**
 * Decision history and the form to add one. Decisions are append-only: a new
 * decision supersedes the previous one, which stays in the history.
 */
export function ReviewPanel({
  hitId,
  prior,
  onRecorded,
}: {
  hitId: string;
  prior: PriorDecision | null;
  onRecorded?: () => void;
}) {
  const queryClient = useQueryClient();
  const history = useQuery({
    queryKey: ["decisions", hitId],
    queryFn: () => getDecisionHistory(hitId),
  });
  const items = history.data?.items ?? [];

  return (
    <div className="space-y-3">
      {prior && <PriorDecisionNote prior={prior} />}
      {history.isLoading && <Skeleton className="h-4 w-1/2" />}
      {items.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs font-medium text-slate-500">
            Decisions on this hit (latest applies)
          </p>
          {[...items].reverse().map((d, i) => (
            <div key={d.decision_id} className={i > 0 ? "opacity-60" : undefined}>
              <DecisionSummary decision={d} />
            </div>
          ))}
        </div>
      )}
      <DecisionForm
        hitId={hitId}
        onRecorded={() => {
          void queryClient.invalidateQueries({ queryKey: ["decisions", hitId] });
          onRecorded?.();
        }}
      />
    </div>
  );
}
