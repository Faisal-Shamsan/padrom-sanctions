import type { PriorDecision } from "@/lib/types";

import { DECISION_LABELS, REASON_LABELS } from "./labels";

/** One decision as a short line: what, why, who, when. */
export function DecisionSummary({
  decision,
  prefix,
}: {
  decision: PriorDecision;
  prefix?: string;
}) {
  return (
    <p className="text-xs text-slate-600">
      {prefix ? `${prefix} ` : ""}
      <span className="font-medium">{DECISION_LABELS[decision.decision]}</span>
      {decision.reason_code ? ` — ${REASON_LABELS[decision.reason_code]}` : ""}
      {" · "}
      {decision.decided_by}, {new Date(decision.decided_at).toLocaleString()}
      {decision.comment ? (
        <span className="block italic text-slate-500">“{decision.comment}”</span>
      ) : null}
    </p>
  );
}

/** Explains a decision carried over from an earlier screening. */
export function PriorDecisionNote({ prior }: { prior: PriorDecision }) {
  const isClearance = prior.decision === "FALSE_POSITIVE";
  return (
    <div
      className={
        isClearance
          ? "rounded border border-slate-200 bg-slate-50 p-2"
          : "rounded border border-red-200 bg-red-50 p-2"
      }
    >
      <DecisionSummary decision={prior} prefix="Earlier screening of the same data:" />
      <p className="mt-1 text-xs text-slate-500">
        {isClearance
          ? "Counterparty data and list entry are unchanged since then. No new decision is required, but you can record one."
          : "This was not cleared before. Review it again."}
      </p>
    </div>
  );
}
