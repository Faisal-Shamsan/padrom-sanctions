import { Badge } from "@/components/ui/badge";
import type { BatchStatus } from "@/lib/types";

const LABELS: Record<BatchStatus, string> = {
  UPLOADED: "Needs mapping",
  QUEUED: "Queued",
  RUNNING: "Screening",
  COMPLETED: "Completed",
  FAILED: "Failed",
};

export function BatchStatusBadge({ status }: { status: BatchStatus }) {
  const variant =
    status === "FAILED"
      ? "destructive"
      : status === "COMPLETED"
        ? "default"
        : "secondary";
  return <Badge variant={variant}>{LABELS[status]}</Badge>;
}
