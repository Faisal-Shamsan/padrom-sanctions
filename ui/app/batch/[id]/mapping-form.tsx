"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { startBatch } from "@/lib/api";
import type { BatchDetail, ColumnMapping } from "@/lib/types";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

const FIELDS: { key: keyof ColumnMapping; label: string }[] = [
  { key: "full_name", label: "Full name (person or company)" },
  { key: "first_name", label: "First name" },
  { key: "last_name", label: "Last name" },
  { key: "record_id", label: "Record ID" },
  { key: "entity_type", label: "Person / company (PF / PJ)" },
  { key: "date_of_birth", label: "Date of birth" },
  { key: "country", label: "Country / nationality" },
  { key: "national_id", label: "National ID (CNP / CUI)" },
];

// "" = not mapped. Mirrors the API's rules for quick feedback.
const column = z.string();
const schema = z
  .object({
    full_name: column,
    first_name: column,
    last_name: column,
    record_id: column,
    entity_type: column,
    date_of_birth: column,
    country: column,
    national_id: column,
  })
  .superRefine((v, ctx) => {
    const hasParts = v.first_name !== "" || v.last_name !== "";
    if (v.full_name === "" && !hasParts) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["full_name"],
        message: "Choose a full-name column, or first-name and last-name columns",
      });
    }
    if (v.full_name !== "" && hasParts) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["full_name"],
        message: "Use either a full-name column or name parts, not both",
      });
    }
    if (hasParts && (v.first_name === "" || v.last_name === "")) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: [v.first_name === "" ? "first_name" : "last_name"],
        message: "Choose both the first-name and last-name columns",
      });
    }
    const used = Object.entries(v).filter(([, col]) => col !== "");
    const seen = new Map<string, string>();
    for (const [key, col] of used) {
      if (seen.has(col)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: [key],
          message: "This column is already used for another field",
        });
      }
      seen.set(col, key);
    }
  });

type FormValues = z.infer<typeof schema>;

function toFormValues(mapping: ColumnMapping | null): FormValues {
  const values = {} as FormValues;
  for (const { key } of FIELDS) {
    const col = mapping?.[key];
    values[key] = col === null || col === undefined ? "" : String(col);
  }
  return values;
}

function toMapping(values: FormValues): ColumnMapping {
  const mapping = {} as ColumnMapping;
  for (const { key } of FIELDS) {
    mapping[key] = values[key] === "" ? null : Number(values[key]);
  }
  return mapping;
}

export function MappingForm({ batch }: { batch: BatchDetail }) {
  const queryClient = useQueryClient();
  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: toFormValues(batch.suggested_mapping),
  });

  const start = useMutation({
    mutationFn: (values: FormValues) => startBatch(batch.batch_id, toMapping(values)),
    onSuccess: (updated) => {
      queryClient.setQueryData(["batch", batch.batch_id], updated);
      void queryClient.invalidateQueries({ queryKey: ["batches"] });
    },
  });

  return (
    <div className="space-y-6">
      <Card className="max-w-3xl">
        <CardHeader>
          <CardTitle>Choose the columns to screen</CardTitle>
          <CardDescription>
            {batch.mapping_reused_from
              ? "Pre-filled from the last file with the same columns. Check it before starting."
              : "Pre-filled from the column headers. Check it before starting."}{" "}
            Only the columns you map are kept once screening starts.
            {batch.mapping_additions.length > 0 && (
              <span className="mt-2 block rounded border border-amber-200 bg-amber-50 p-2 text-amber-900">
                Newly recognised and added:{" "}
                {batch.mapping_additions
                  .map((key) => FIELDS.find((f) => f.key === key)?.label ?? key)
                  .join(", ")}
                . Clear the field if this column should not be screened.
              </span>
            )}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Form {...form}>
            <form
              onSubmit={form.handleSubmit((values) => start.mutate(values))}
              className="space-y-4"
            >
              <div className="grid grid-cols-2 gap-4">
                {FIELDS.map(({ key, label }) => (
                  <FormField
                    key={key}
                    control={form.control}
                    name={key}
                    render={({ field }) => (
                      <FormItem>
                        <FormLabel>{label}</FormLabel>
                        <FormControl>
                          <select
                            className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                            {...field}
                          >
                            <option value="">— Not in this file —</option>
                            {batch.headers.map((header, i) => (
                              <option key={i} value={String(i)}>
                                {header}
                              </option>
                            ))}
                          </select>
                        </FormControl>
                        <FormMessage />
                      </FormItem>
                    )}
                  />
                ))}
              </div>
              <Button type="submit" disabled={start.isPending}>
                {start.isPending ? "Starting…" : `Screen ${batch.total_rows} rows`}
              </Button>
            </form>
          </Form>
          {start.isError && (
            <Alert variant="destructive" className="mt-4">
              <AlertTitle>Could not start screening</AlertTitle>
              <AlertDescription>{start.error.message}</AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      <div className="space-y-2">
        <h2 className="text-lg font-semibold text-slate-900">
          Preview (first {batch.preview_rows.length} rows)
        </h2>
        <div className="overflow-x-auto rounded-md border bg-white">
          <Table>
            <TableHeader>
              <TableRow>
                {batch.headers.map((h, i) => (
                  <TableHead key={i} className="whitespace-nowrap">
                    {h}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {batch.preview_rows.map((row, r) => (
                <TableRow key={r}>
                  {batch.headers.map((_, c) => (
                    <TableCell key={c} className="whitespace-nowrap text-xs">
                      {row[c] ?? ""}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </div>
    </div>
  );
}
