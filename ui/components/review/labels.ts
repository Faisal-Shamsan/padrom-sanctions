import type { Decision, ReasonCode, ReviewStatus } from "@/lib/types";

export const DECISIONS: Decision[] = ["FALSE_POSITIVE", "TRUE_MATCH", "NEEDS_INFO"];

export const DECISION_LABELS: Record<Decision, string> = {
  FALSE_POSITIVE: "False positive",
  TRUE_MATCH: "True match",
  NEEDS_INFO: "Needs more information",
};

export const REASONS: ReasonCode[] = [
  "DIFFERENT_DOB",
  "DIFFERENT_NATIONALITY",
  "PERSON_VS_ENTITY",
  "COMMON_NAME",
  "OTHER",
];

export const REASON_LABELS: Record<ReasonCode, string> = {
  DIFFERENT_DOB: "Different date of birth",
  DIFFERENT_NATIONALITY: "Different nationality",
  PERSON_VS_ENTITY: "Person vs. company",
  COMMON_NAME: "Common name, no other link",
  OTHER: "Other (explain in comment)",
};

export const STATUS_LABELS: Record<ReviewStatus, string> = {
  OPEN: "Needs review",
  NEEDS_INFO: "Waiting for information",
  PREVIOUSLY_CLEARED: "Previously cleared",
  FALSE_POSITIVE: "False positive",
  TRUE_MATCH: "True match",
};
