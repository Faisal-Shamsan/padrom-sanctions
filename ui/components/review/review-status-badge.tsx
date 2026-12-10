import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { ReviewStatus } from "@/lib/types";

import { STATUS_LABELS } from "./labels";

const STYLES: Record<ReviewStatus, string> = {
  OPEN: "border-amber-300 bg-amber-50 text-amber-900",
  NEEDS_INFO: "border-sky-300 bg-sky-50 text-sky-900",
  PREVIOUSLY_CLEARED: "border-slate-200 bg-slate-50 text-slate-500",
  FALSE_POSITIVE: "border-slate-300 bg-white text-slate-700",
  TRUE_MATCH: "border-red-300 bg-red-50 text-red-800",
};

export function ReviewStatusBadge({ status }: { status: ReviewStatus }) {
  return (
    <Badge variant="outline" className={cn("whitespace-nowrap", STYLES[status])}>
      {STATUS_LABELS[status]}
    </Badge>
  );
}
