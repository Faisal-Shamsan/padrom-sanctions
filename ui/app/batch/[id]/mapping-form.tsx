"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useFieldArray, useForm, type Control } from "react-hook-form";

import { startBatch } from "@/lib/api";
import type { BatchDetail } from "@/lib/types";
import { cn, columnLabel } from "@/lib/utils";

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
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import {
  ATTRIBUTE_FIELDS,
  FIELD_LABELS,
  KINDS,
  NAME_FIELDS,
  emptyGroup,
  mappingSchema,
  toFormValues,
  toMapping,
  type MappingValues,
} from "./mapping-schema";

const SELECT_CLASS =
  "flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

export function MappingForm({ batch }: { batch: BatchDetail }) {
  const queryClient = useQueryClient();
  const form = useForm<MappingValues>({
    resolver: zodResolver(mappingSchema),
    defaultValues: toFormValues(batch.suggested_mapping),
  });
  const groups = useFieldArray({ control: form.control, name: "groups" });
  const context = useFieldArray({ control: form.control, name: "context" });

  const start = useMutation({
    mutationFn: (values: MappingValues) =>
      startBatch(batch.batch_id, toMapping(values)),
    onSuccess: (updated) => {
      queryClient.setQueryData(["batch", batch.batch_id], updated);
      void queryClient.invalidateQueries({ queryKey: ["batches"] });
    },
  });

  // Which group screens each column, for the preview's header
  const watched = form.watch("groups");
  const nameColumnOwner = new Map<number, string>();
  watched.forEach((g) => {
    for (const { key } of NAME_FIELDS) {
      if (g[key] !== "") nameColumnOwner.set(Number(g[key]), g.label);
    }
  });
  const contextColumns = new Set(form.watch("context").map((c) => c.column));

  const groupsError = form.formState.errors.groups?.root?.message;

  return (
    <div className="space-y-6">
      <Card className="max-w-4xl">
        <CardHeader>
          <CardTitle>Choose what to screen</CardTitle>
          <CardDescription>
            {batch.mapping_reused_from
              ? "Pre-filled from the last file with the same columns. Check it before starting."
              : "Pre-filled from the column headers. Check it before starting."}{" "}
            Each group is a kind of subject found in every row, such as board members
            or executives; every name in its name column is screened. Only the columns
            you choose are kept once screening starts.
            {batch.mapping_additions.length > 0 && (
              <span className="mt-2 block rounded border border-amber-200 bg-amber-50 p-2 text-amber-900">
                Newly recognised and added:{" "}
                {batch.mapping_additions
                  .map((key) => FIELD_LABELS[key] ?? key)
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
              className="space-y-6"
            >
              <section className="space-y-3">
                <h3 className="text-sm font-semibold text-slate-900">Subject groups</h3>
                {groups.fields.map((field, index) => (
                  <GroupCard
                    key={field.id}
                    index={index}
                    control={form.control}
                    headers={batch.headers}
                    onRemove={groups.fields.length > 1 ? () => groups.remove(index) : null}
                  />
                ))}
                {groupsError && <p className="text-sm text-red-600">{groupsError}</p>}
                {groups.fields.length < 10 && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      groups.append(emptyGroup(`Group ${groups.fields.length + 1}`))
                    }
                  >
                    Add a group
                  </Button>
                )}
              </section>

              <section className="space-y-3">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">
                    Context columns
                  </h3>
                  <p className="text-sm text-slate-500">
                    Shown beside every subject of the row, such as the company a
                    person belongs to. Merged cells are filled for every row they
                    cover.
                  </p>
                </div>
                {context.fields.map((field, index) => (
                  <div
                    key={field.id}
                    className="grid grid-cols-[1fr_1fr_auto] items-start gap-3 rounded-md border p-3"
                  >
                    <FormField
                      control={form.control}
                      name={`context.${index}.column`}
                      render={({ field: f }) => (
                        <FormItem>
                          <FormLabel>Column</FormLabel>
                          <FormControl>
                            <select
                              className={SELECT_CLASS}
                              {...f}
                              onChange={(e) => {
                                f.onChange(e);
                                const header = batch.headers[Number(e.target.value)];
                                if (
                                  header &&
                                  !form.getValues(`context.${index}.label`).trim()
                                ) {
                                  form.setValue(`context.${index}.label`, header);
                                }
                              }}
                            >
                              <option value="">— Choose a column —</option>
                              {batch.headers.map((header, i) => (
                                <option key={i} value={String(i)}>
                                  {columnLabel(i, header)}
                                </option>
                              ))}
                            </select>
                          </FormControl>
                          <FormMessage />
                        </FormItem>
                      )}
                    />
                    <FormField
                      control={form.control}
                      name={`context.${index}.label`}
                      render={({ field: f }) => (
                        <FormItem>
                          <FormLabel>Label on results</FormLabel>
                          <FormControl>
                            <Input placeholder="Company" {...f} />
                          </FormControl>
                          <FormMessage />
                        </FormItem>
                      )}
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="mt-6"
                      onClick={() => context.remove(index)}
                    >
                      Remove
                    </Button>
                    <FormField
                      control={form.control}
                      name={`context.${index}.part_of_key`}
                      render={({ field: f }) => (
                        <FormItem className="col-span-3">
                          <label className="flex items-start gap-2 text-sm text-slate-700">
                            <input
                              type="checkbox"
                              className="mt-1"
                              checked={f.value}
                              onChange={(e) => f.onChange(e.target.checked)}
                              onBlur={f.onBlur}
                              ref={f.ref}
                            />
                            <span>
                              Identifies the subject, together with the name
                              <FormDescription>
                                Used when the file has no record ID: a decision on a
                                namesake carries over to the next screening only for
                                the same name in the same, for example, company. Any
                                change to the person&apos;s data still raises a new
                                alert.
                              </FormDescription>
                            </span>
                          </label>
                        </FormItem>
                      )}
                    />
                  </div>
                ))}
                {context.fields.length < 10 && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      context.append({ column: "", label: "", part_of_key: false })
                    }
                  >
                    Add a context column
                  </Button>
                )}
              </section>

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
                  <TableHead key={i} className="whitespace-nowrap align-top">
                    <span
                      className={cn(
                        (nameColumnOwner.has(i) || contextColumns.has(String(i))) &&
                          "font-semibold text-slate-900",
                      )}
                    >
                      {columnLabel(i, h)}
                    </span>
                    {nameColumnOwner.has(i) && (
                      <span className="block text-xs font-normal text-slate-500">
                        screened: {nameColumnOwner.get(i)}
                      </span>
                    )}
                    {contextColumns.has(String(i)) && (
                      <span className="block text-xs font-normal text-slate-500">
                        context
                      </span>
                    )}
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

function GroupCard({
  index,
  control,
  headers,
  onRemove,
}: {
  index: number;
  control: Control<MappingValues>;
  headers: string[];
  onRemove: (() => void) | null;
}) {
  return (
    <div className="space-y-4 rounded-md border p-4">
      <div className="grid grid-cols-[1fr_1fr_auto] items-start gap-3">
        <FormField
          control={control}
          name={`groups.${index}.label`}
          render={({ field }) => (
            <FormItem>
              <FormLabel>Group name</FormLabel>
              <FormControl>
                <Input placeholder="Board member" {...field} />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={control}
          name={`groups.${index}.kind`}
          render={({ field }) => (
            <FormItem>
              <FormLabel>The names are</FormLabel>
              <FormControl>
                <select className={SELECT_CLASS} {...field}>
                  {KINDS.map((k) => (
                    <option key={k.value} value={k.value}>
                      {k.label}
                    </option>
                  ))}
                </select>
              </FormControl>
              <FormDescription>
                {KINDS.find((k) => k.value === field.value)?.hint}
              </FormDescription>
              <FormMessage />
            </FormItem>
          )}
        />
        {onRemove ? (
          <Button type="button" variant="ghost" size="sm" className="mt-6" onClick={onRemove}>
            Remove
          </Button>
        ) : (
          <span />
        )}
      </div>
      <div className="grid grid-cols-3 gap-3">
        {[...NAME_FIELDS, ...ATTRIBUTE_FIELDS].map(({ key, label }) => (
          <FormField
            key={key}
            control={control}
            name={`groups.${index}.${key}`}
            render={({ field }) => (
              <FormItem>
                <FormLabel>{label}</FormLabel>
                <FormControl>
                  <select className={SELECT_CLASS} {...field}>
                    <option value="">— Not in this file —</option>
                    {headers.map((header, i) => (
                      <option key={i} value={String(i)}>
                        {columnLabel(i, header)}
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
    </div>
  );
}
