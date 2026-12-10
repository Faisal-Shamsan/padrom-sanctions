"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { listBatches, uploadBatch } from "@/lib/api";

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

import { BatchStatusBadge } from "./status-badge";

const MAX_FILE_MB = 10;

// Mirrors the API's limits for quick feedback; the API remains authoritative.
const schema = z.object({
  file: z
    .instanceof(File, { message: "Choose a file to upload" })
    .refine((f) => /\.(xlsx|csv)$/i.test(f.name), {
      message: "Upload an Excel workbook (.xlsx) or a CSV file",
    })
    .refine((f) => f.size <= MAX_FILE_MB * 1024 * 1024, {
      message: `The file must be ${MAX_FILE_MB} MB or smaller`,
    }),
  createdBy: z.string().max(200).optional(),
  sheet: z.string().max(200).optional(),
  headerRow: z.coerce.number().int().min(1).max(1000),
});

type FormValues = z.infer<typeof schema>;

export default function BatchPage() {
  const router = useRouter();
  const queryClient = useQueryClient();

  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { createdBy: "", sheet: "", headerRow: 1 },
  });

  const upload = useMutation({
    mutationFn: (values: FormValues) =>
      uploadBatch({
        file: values.file,
        createdBy: values.createdBy || undefined,
        sheet: values.sheet || undefined,
        headerRow: values.headerRow,
      }),
    onSuccess: (batch) => {
      void queryClient.invalidateQueries({ queryKey: ["batches"] });
      router.push(`/batch/${batch.batch_id}`);
    },
  });

  const batches = useQuery({
    queryKey: ["batches"],
    queryFn: listBatches,
    refetchInterval: 5000,
  });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Batch Screening</h1>
        <p className="mt-1 text-sm text-slate-500">
          Upload a file of counterparties and screen every row against the EU
          and UN sanctions lists.
        </p>
      </div>

      <Alert>
        <AlertTitle>Proof of concept</AlertTitle>
        <AlertDescription>
          This system has no login. Do not upload real personal data (such as
          CNPs) unless your data protection officer has approved it. Use
          synthetic or anonymised files for testing.
        </AlertDescription>
      </Alert>

      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>Upload a file</CardTitle>
          <CardDescription>
            Excel (.xlsx) or CSV, up to {MAX_FILE_MB} MB. You will choose which
            columns to screen on the next step.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Form {...form}>
            <form
              onSubmit={form.handleSubmit((values) => upload.mutate(values))}
              className="space-y-4"
            >
              <FormField
                control={form.control}
                name="file"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>File</FormLabel>
                    <FormControl>
                      <Input
                        type="file"
                        accept=".xlsx,.csv"
                        name={field.name}
                        ref={field.ref}
                        onBlur={field.onBlur}
                        disabled={field.disabled}
                        onChange={(e) => field.onChange(e.target.files?.[0])}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="createdBy"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Your name</FormLabel>
                    <FormControl>
                      <Input placeholder="Recorded in the audit trail" {...field} />
                    </FormControl>
                    <FormDescription>
                      Self-declared — there is no login in this proof of concept.
                    </FormDescription>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <div className="grid grid-cols-2 gap-4">
                <FormField
                  control={form.control}
                  name="sheet"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Sheet (optional)</FormLabel>
                      <FormControl>
                        <Input placeholder="First sheet" {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
                <FormField
                  control={form.control}
                  name="headerRow"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Header row</FormLabel>
                      <FormControl>
                        <Input type="number" min={1} {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              </div>
              <Button type="submit" disabled={upload.isPending}>
                {upload.isPending ? "Uploading…" : "Upload"}
              </Button>
            </form>
          </Form>
          {upload.isError && (
            <Alert variant="destructive" className="mt-4">
              <AlertTitle>Upload failed</AlertTitle>
              <AlertDescription>{upload.error.message}</AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      <div className="space-y-2">
        <h2 className="text-lg font-semibold text-slate-900">Recent batches</h2>
        {batches.isError && (
          <Alert variant="destructive">
            <AlertTitle>Could not load batches</AlertTitle>
            <AlertDescription>{batches.error.message}</AlertDescription>
          </Alert>
        )}
        <div className="rounded-md border bg-white">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>File</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Rows</TableHead>
                <TableHead className="text-right">Rows with hits</TableHead>
                <TableHead>Uploaded by</TableHead>
                <TableHead>Uploaded</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {batches.data?.items.map((b) => (
                <TableRow key={b.batch_id}>
                  <TableCell className="font-medium">
                    <Link
                      href={`/batch/${b.batch_id}`}
                      className="text-slate-900 underline-offset-2 hover:underline"
                    >
                      {b.filename}
                    </Link>
                  </TableCell>
                  <TableCell>
                    <BatchStatusBadge status={b.status} />
                  </TableCell>
                  <TableCell className="text-right">{b.total_rows}</TableCell>
                  <TableCell className="text-right">
                    {b.status === "COMPLETED" ? b.hit_row_count : "—"}
                  </TableCell>
                  <TableCell className="text-slate-500">
                    {b.created_by ?? "—"}
                  </TableCell>
                  <TableCell className="text-xs text-slate-500">
                    {new Date(b.created_at).toLocaleString()}
                  </TableCell>
                </TableRow>
              ))}
              {batches.data?.items.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="py-8 text-center text-slate-400">
                    No batches yet.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      </div>
    </div>
  );
}
