"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { screenEntity } from "@/lib/api";
import type { MatchedEntry, ScreenEntityResponse } from "@/lib/types";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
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
import { Input } from "@/components/ui/input";
import { PriorDecisionNote } from "@/components/review/decision-summary";
import { EvidenceChips, EvidenceDetails } from "@/components/review/evidence";
import { ReviewPanel } from "@/components/review/review-panel";

const schema = z.object({
  external_id: z.string().min(1, "External ID is required"),
  name: z.string().min(2, "Name must be at least 2 characters"),
  // Optional: compared with each hit as evidence (ADR 0008)
  date_of_birth: z.string().trim().max(40, "Use 40 characters or fewer"),
  country: z.string().trim().max(100, "Use 100 characters or fewer"),
  entity_type: z.enum(["", "PERSON", "ENTITY"]),
});

type FormValues = z.infer<typeof schema>;

export default function ScreenPage() {
  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      external_id: "",
      name: "",
      date_of_birth: "",
      country: "",
      entity_type: "",
    },
  });

  const mutation = useMutation({
    mutationFn: (values: FormValues) =>
      screenEntity({
        external_id: values.external_id,
        name: values.name,
        date_of_birth: values.date_of_birth || undefined,
        country: values.country || undefined,
        entity_type: values.entity_type || undefined,
      }),
  });

  function onSubmit(values: FormValues) {
    mutation.mutate(values);
  }

  const result = mutation.data;

  return (
    <div className="space-y-6 max-w-lg">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Screen Entity</h1>
        <p className="mt-1 text-sm text-slate-500">
          Check a counterparty name against EU and UN sanctions lists.
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Counterparty details</CardTitle>
          <CardDescription>
            Enter the external reference and the name to screen.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Form {...form}>
            <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
              <FormField
                control={form.control}
                name="external_id"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>External ID</FormLabel>
                    <FormControl>
                      <Input placeholder="POL-001" {...field} />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="name"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Name</FormLabel>
                    <FormControl>
                      <Input placeholder="Full legal name" {...field} />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <p className="pt-2 text-xs text-slate-500">
                Optional — shown next to each potential match to help review:
              </p>
              <div className="grid grid-cols-3 gap-3">
                <FormField
                  control={form.control}
                  name="date_of_birth"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Date of birth</FormLabel>
                      <FormControl>
                        <Input placeholder="17.05.1980" {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
                <FormField
                  control={form.control}
                  name="country"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Country</FormLabel>
                      <FormControl>
                        <Input placeholder="RO or România" {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
                <FormField
                  control={form.control}
                  name="entity_type"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Type</FormLabel>
                      <FormControl>
                        <select
                          className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                          {...field}
                        >
                          <option value="">Not given</option>
                          <option value="PERSON">Person</option>
                          <option value="ENTITY">Company</option>
                        </select>
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              </div>
              <Button type="submit" disabled={mutation.isPending}>
                {mutation.isPending ? "Screening…" : "Screen"}
              </Button>
            </form>
          </Form>
        </CardContent>
      </Card>

      {mutation.isError && (
        <Alert variant="destructive">
          <AlertTitle>Screening failed</AlertTitle>
          <AlertDescription>
            {mutation.error instanceof Error
              ? mutation.error.message
              : "An unexpected error occurred."}
          </AlertDescription>
        </Alert>
      )}

      {result && <ScreeningResult result={result} />}
    </div>
  );
}

function ScreeningResult({ result }: { result: ScreenEntityResponse }) {
  const isMatch = result.result === "POTENTIAL_MATCH";

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Result
          <Badge variant={isMatch ? "destructive" : "secondary"}>
            {isMatch ? "POTENTIAL MATCH" : "NO MATCH"}
          </Badge>
        </CardTitle>
        <CardDescription>
          Screened at {new Date(result.screened_at).toLocaleString()} &middot;{" "}
          {result.duration_ms} ms
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {result.stale_list_warning && (
          <Alert variant="destructive">
            <AlertTitle>Sanctions lists may be out of date</AlertTitle>
            <AlertDescription>{result.stale_list_warning}</AlertDescription>
          </Alert>
        )}
        {isMatch ? (
          <>
            <p className="text-slate-600">
              {result.hits.length === 1
                ? "1 list entry needs review."
                : `${result.hits.length} list entries need review.`}
            </p>
            {result.hits.map((hit) => (
              <HitCard key={hit.hit_id} hit={hit} />
            ))}
          </>
        ) : (
          <p className="text-slate-600">
            Closest list name scored {formatScore(result.best_score)}, below the
            match threshold.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function HitCard({ hit }: { hit: MatchedEntry }) {
  const matchedAlias = hit.matched_name_kind === "ALIAS";
  const [reviewing, setReviewing] = useState(false);

  return (
    <div className="rounded-md border bg-amber-50 p-3 space-y-1">
      <div className="flex items-start justify-between gap-2">
        <p className="font-medium text-amber-900">{hit.primary_name}</p>
        <span className="shrink-0 font-medium text-amber-900">
          {formatScore(hit.score)}
        </span>
      </div>
      {matchedAlias && (
        <p className="text-xs text-amber-800">
          Matched alias: <span className="font-medium">{hit.matched_name}</span>
        </p>
      )}
      <p className="text-xs text-amber-700">
        {hit.source_list} list &middot; reference{" "}
        {hit.list_details.reference_number ?? hit.external_id} &middot;{" "}
        {hit.entity_type.toLowerCase()}
      </p>
      <EvidenceChips evidence={hit.evidence} />
      {reviewing ? (
        <div className="mt-2 space-y-3 rounded-md border bg-white p-3">
          <EvidenceDetails details={hit.list_details} evidence={hit.evidence} />
          <ReviewPanel hitId={hit.hit_id} prior={hit.prior_decision} />
        </div>
      ) : (
        <>
          {hit.prior_decision && <PriorDecisionNote prior={hit.prior_decision} />}
          <Button
            size="sm"
            variant="outline"
            className="mt-1 bg-white"
            onClick={() => setReviewing(true)}
          >
            Review
          </Button>
        </>
      )}
    </div>
  );
}

function formatScore(score: number): string {
  return `${Math.round(score * 100)}%`;
}
