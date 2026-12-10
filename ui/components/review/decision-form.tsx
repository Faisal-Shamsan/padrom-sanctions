"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useEffect } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { recordDecision } from "@/lib/api";
import type { DecisionRecord } from "@/lib/types";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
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

import { DECISIONS, DECISION_LABELS, REASONS, REASON_LABELS } from "./labels";

const REVIEWER_KEY = "padrom.reviewerName";

const SELECT_CLASS =
  "flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

// Mirrors the API's rules (ADR 0006) for quick feedback; the API remains
// authoritative.
const schema = z
  .object({
    decision: z.enum(["FALSE_POSITIVE", "TRUE_MATCH", "NEEDS_INFO"], {
      message: "Choose a decision",
    }),
    reason_code: z.enum([
      "",
      "DIFFERENT_DOB",
      "DIFFERENT_NATIONALITY",
      "PERSON_VS_ENTITY",
      "COMMON_NAME",
      "OTHER",
    ]),
    comment: z.string().trim().max(4000, "Keep the comment under 4000 characters"),
    decided_by: z
      .string()
      .trim()
      .min(1, "Enter your name")
      .max(200, "Use 200 characters or fewer"),
  })
  .superRefine((v, ctx) => {
    if (v.decision === "FALSE_POSITIVE" && !v.reason_code) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["reason_code"],
        message: "Choose why this is a false positive",
      });
    }
    const needsComment =
      v.decision === "TRUE_MATCH" ||
      v.decision === "NEEDS_INFO" ||
      (v.decision === "FALSE_POSITIVE" && v.reason_code === "OTHER");
    if (needsComment && !v.comment) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["comment"],
        message: "Explain this decision",
      });
    }
  });

type FormInput = z.input<typeof schema>;
type FormValues = z.output<typeof schema>;

export function DecisionForm({
  hitId,
  onRecorded,
}: {
  hitId: string;
  onRecorded: (decision: DecisionRecord) => void;
}) {
  const form = useForm<FormInput, unknown, FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      decision: undefined,
      reason_code: "",
      comment: "",
      decided_by: "",
    },
  });

  // Remember the reviewer between decisions (this browser only)
  useEffect(() => {
    const saved = window.localStorage.getItem(REVIEWER_KEY);
    if (saved) form.setValue("decided_by", saved);
  }, [form]);

  const decision = form.watch("decision");

  const mutation = useMutation({
    mutationFn: (values: FormValues) =>
      recordDecision(hitId, {
        decision: values.decision,
        reason_code:
          values.decision === "FALSE_POSITIVE" && values.reason_code
            ? values.reason_code
            : null,
        comment: values.comment || null,
        decided_by: values.decided_by,
      }),
    onSuccess: (record, values) => {
      window.localStorage.setItem(REVIEWER_KEY, values.decided_by);
      form.reset({
        decision: undefined,
        reason_code: "",
        comment: "",
        decided_by: values.decided_by,
      });
      onRecorded(record);
    },
  });

  return (
    <Form {...form}>
      <form
        onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
        className="space-y-3"
      >
        <div className="grid grid-cols-2 gap-3">
          <FormField
            control={form.control}
            name="decision"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Decision</FormLabel>
                <FormControl>
                  <select
                    className={SELECT_CLASS}
                    {...field}
                    value={field.value ?? ""}
                  >
                    <option value="" disabled>
                      Choose…
                    </option>
                    {DECISIONS.map((d) => (
                      <option key={d} value={d}>
                        {DECISION_LABELS[d]}
                      </option>
                    ))}
                  </select>
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          {decision === "FALSE_POSITIVE" && (
            <FormField
              control={form.control}
              name="reason_code"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Reason</FormLabel>
                  <FormControl>
                    <select className={SELECT_CLASS} {...field}>
                      <option value="" disabled>
                        Choose…
                      </option>
                      {REASONS.map((r) => (
                        <option key={r} value={r}>
                          {REASON_LABELS[r]}
                        </option>
                      ))}
                    </select>
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          )}
        </div>
        <FormField
          control={form.control}
          name="comment"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Comment</FormLabel>
              <FormControl>
                <textarea
                  rows={2}
                  className="flex w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  placeholder="What you checked, e.g. DOB 1980 vs 1967 on the list"
                  {...field}
                />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={form.control}
          name="decided_by"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Reviewer</FormLabel>
              <FormControl>
                <Input placeholder="Your name" {...field} />
              </FormControl>
              <FormDescription>
                Not verified: this proof of concept has no sign-in.
              </FormDescription>
              <FormMessage />
            </FormItem>
          )}
        />
        {mutation.isError && (
          <Alert variant="destructive">
            <AlertDescription>{mutation.error.message}</AlertDescription>
          </Alert>
        )}
        <Button type="submit" size="sm" disabled={mutation.isPending}>
          {mutation.isPending ? "Saving…" : "Record decision"}
        </Button>
      </form>
    </Form>
  );
}
