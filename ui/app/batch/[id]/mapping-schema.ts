import { z } from "zod";

import type {
  BatchMapping,
  ColumnMapping,
  ContextColumn,
  SubjectGroup,
  SubjectKind,
} from "@/lib/types";

// Mapping v2 (ADR 0009) as edited in the form. A column is a string: "" means
// not mapped, otherwise the 0-based index. The rules mirror the API's so the
// user sees mistakes before submitting; the API checks them again.

export const NAME_FIELDS = [
  { key: "full_name", label: "Full name" },
  { key: "first_name", label: "First name" },
  { key: "last_name", label: "Last name" },
] as const;

export const ATTRIBUTE_FIELDS = [
  { key: "date_of_birth", label: "Birth date / year" },
  { key: "country", label: "Country / nationality" },
  { key: "role", label: "Role / function" },
  { key: "record_id", label: "Record ID" },
  { key: "entity_type", label: "Person / company (PF / PJ)" },
  { key: "national_id", label: "National ID (CNP / CUI)" },
] as const;

export const KINDS: { value: SubjectKind; label: string; hint: string }[] = [
  {
    value: "PERSON",
    label: "People",
    hint: "Titles, roles and inverted names are read out of the cell.",
  },
  {
    value: "ENTITY",
    label: "Companies / organisations",
    hint: "Names are kept as written; only line breaks and ; split a cell.",
  },
  {
    value: "ANY",
    label: "Mixed or not sure",
    hint: "Only the rules that are safe for both are applied.",
  },
];

type FieldKey =
  | (typeof NAME_FIELDS)[number]["key"]
  | (typeof ATTRIBUTE_FIELDS)[number]["key"];

export const FIELD_LABELS: Record<string, string> = Object.fromEntries(
  [...NAME_FIELDS, ...ATTRIBUTE_FIELDS].map((f) => [f.key, f.label]),
);

const column = z.string();
const label = z
  .string()
  .trim()
  .min(1, "Give the group a name")
  .max(60, "At most 60 characters");

const groupSchema = z.object({
  label,
  kind: z.enum(["PERSON", "ENTITY", "ANY"]),
  full_name: column,
  first_name: column,
  last_name: column,
  date_of_birth: column,
  country: column,
  role: column,
  record_id: column,
  entity_type: column,
  national_id: column,
});

const contextSchema = z.object({
  column: z.string().min(1, "Choose a column"),
  label: z.string().trim().min(1, "Give it a label").max(60, "At most 60 characters"),
  part_of_key: z.boolean(),
});

export const mappingSchema = z
  .object({
    groups: z
      .array(groupSchema)
      .min(1, "Add at least one group")
      .max(10, "At most 10 groups"),
    context: z.array(contextSchema).max(10, "At most 10 context columns"),
  })
  .superRefine((v, ctx) => {
    const issue = (path: (string | number)[], message: string) =>
      ctx.addIssue({ code: z.ZodIssueCode.custom, path, message });

    const labels = new Map<string, number>();
    const nameOwner = new Map<string, number>();
    v.groups.forEach((g, i) => {
      const key = g.label.trim().toLowerCase();
      if (labels.has(key)) {
        issue(["groups", i, "label"], "Each group needs its own name");
      }
      labels.set(key, i);

      const hasParts = g.first_name !== "" || g.last_name !== "";
      if (g.full_name === "" && !hasParts) {
        issue(
          ["groups", i, "full_name"],
          "Choose a full-name column, or first-name and last-name columns",
        );
      }
      if (g.full_name !== "" && hasParts) {
        issue(["groups", i, "full_name"], "Use a full-name column or name parts, not both");
      }
      if (hasParts && (g.first_name === "" || g.last_name === "")) {
        issue(
          ["groups", i, g.first_name === "" ? "first_name" : "last_name"],
          "Choose both the first-name and last-name columns",
        );
      }

      const used = new Set<string>();
      for (const { key } of [...NAME_FIELDS, ...ATTRIBUTE_FIELDS]) {
        const col = g[key];
        if (col === "") continue;
        if (used.has(col)) {
          issue(["groups", i, key], "Already used for another field of this group");
        }
        used.add(col);
      }

      for (const { key } of NAME_FIELDS) {
        const col = g[key];
        if (col === "") continue;
        const owner = nameOwner.get(col);
        if (owner !== undefined && owner !== i) {
          issue(["groups", i, key], "Already the name column of another group");
        }
        nameOwner.set(col, i);
      }
    });

    const contextColumns = new Set<string>();
    v.context.forEach((c, i) => {
      if (c.column !== "" && contextColumns.has(c.column)) {
        issue(["context", i, "column"], "This column is already a context column");
      }
      contextColumns.add(c.column);
    });
  });

export type MappingValues = z.infer<typeof mappingSchema>;
export type GroupValues = MappingValues["groups"][number];
export type ContextValues = MappingValues["context"][number];

const toText = (col: number | null | undefined): string =>
  col === null || col === undefined ? "" : String(col);
const toColumn = (text: string): number | null => (text === "" ? null : Number(text));

export function emptyGroup(label: string): GroupValues {
  return {
    label,
    kind: "PERSON",
    full_name: "",
    first_name: "",
    last_name: "",
    date_of_birth: "",
    country: "",
    role: "",
    record_id: "",
    entity_type: "",
    national_id: "",
  };
}

export function toFormValues(mapping: BatchMapping | null): MappingValues {
  if (!mapping || mapping.groups.length === 0) {
    return { groups: [{ ...emptyGroup("Counterparty"), kind: "ANY" }], context: [] };
  }
  return {
    groups: mapping.groups.map((g) => {
      const values: GroupValues = { ...emptyGroup(g.label), kind: g.kind };
      for (const { key } of [...NAME_FIELDS, ...ATTRIBUTE_FIELDS]) {
        values[key] = toText(g[key]);
      }
      return values;
    }),
    context: mapping.context.map((c) => ({
      column: String(c.column),
      label: c.label,
      part_of_key: c.part_of_key,
    })),
  };
}

export function toMapping(values: MappingValues): BatchMapping {
  const groups: SubjectGroup[] = values.groups.map((g) => {
    const columns = {} as ColumnMapping & { role: number | null };
    for (const { key } of [...NAME_FIELDS, ...ATTRIBUTE_FIELDS]) {
      columns[key as FieldKey] = toColumn(g[key]);
    }
    return { ...columns, label: g.label.trim(), kind: g.kind };
  });
  const context: ContextColumn[] = values.context.map((c) => ({
    column: Number(c.column),
    label: c.label.trim(),
    part_of_key: c.part_of_key,
  }));
  return { groups, context };
}
