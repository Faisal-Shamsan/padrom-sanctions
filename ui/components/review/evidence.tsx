import { cn } from "@/lib/utils";
import type { CheckResult, Evidence, ListDetails } from "@/lib/types";

const RESULT_TEXT: Record<CheckResult, string> = {
  MATCH: "matches",
  PARTIAL: "same year",
  MISMATCH: "differs",
  UNKNOWN: "unknown",
};

// A match on a secondary identifier makes a true match more likely; a
// difference supports clearing it. Neither decides anything by itself.
const RESULT_STYLE: Record<CheckResult, string> = {
  MATCH: "border-red-200 bg-red-50 text-red-800",
  PARTIAL: "border-amber-200 bg-amber-50 text-amber-900",
  MISMATCH: "border-emerald-200 bg-emerald-50 text-emerald-800",
  UNKNOWN: "border-slate-200 bg-white text-slate-400",
};

const LABELS: { key: keyof Evidence; label: string }[] = [
  { key: "date_of_birth", label: "DOB" },
  { key: "country", label: "Country" },
  { key: "entity_type", label: "Type" },
];

/** Compact file-vs-list checks; hover for the detail. */
export function EvidenceChips({ evidence }: { evidence: Evidence }) {
  return (
    <div className="flex flex-wrap gap-1">
      {LABELS.map(({ key, label }) => {
        const check = evidence[key];
        return (
          <span
            key={key}
            title={check.detail}
            className={cn(
              "rounded border px-1.5 py-0.5 text-[11px] font-medium",
              RESULT_STYLE[check.result],
            )}
          >
            {label}: {RESULT_TEXT[check.result]}
          </span>
        );
      })}
    </div>
  );
}

/** The list entry's identifiers next to the file-vs-list comparison. */
export function EvidenceDetails({
  details,
  evidence,
}: {
  details: ListDetails;
  evidence: Evidence;
}) {
  return (
    <div className="space-y-1 text-xs text-slate-600">
      <p>
        <span className="text-slate-400">List reference:</span>{" "}
        {details.reference_number ?? "—"}
        {details.birth_dates.length > 0 && (
          <>
            {" · "}
            <span className="text-slate-400">born</span>{" "}
            {details.birth_dates.join(", ")}
          </>
        )}
        {details.nationalities.length > 0 && (
          <>
            {" · "}
            <span className="text-slate-400">nationality</span>{" "}
            {details.nationalities.join(", ")}
          </>
        )}
        {details.countries.length > 0 && (
          <>
            {" · "}
            <span className="text-slate-400">linked countries</span>{" "}
            {details.countries.join(", ")}
          </>
        )}
      </p>
      <ul className="space-y-0.5">
        {LABELS.map(({ key, label }) => (
          <li key={key}>
            <span className="font-medium">{label}</span>{" "}
            {RESULT_TEXT[evidence[key].result]} — {evidence[key].detail}
          </li>
        ))}
      </ul>
      <p className="text-slate-400">
        These checks help the review; they never change the result.
      </p>
    </div>
  );
}
