"use client";

import React, { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { useDialogFocusTrap } from "@/hooks/useDialogFocusTrap";
import type { EvalCaseDef, Trace } from "@/lib/types";

export function AddEvalCaseModal({
  open,
  trace,
  busy,
  onClose,
  onSave,
}: {
  open: boolean;
  trace: Trace | null;
  busy: boolean;
  onClose: () => void;
  onSave: (evalCase: EvalCaseDef) => void;
}) {
  const [name, setName] = useState("");
  const [rubric, setRubric] = useState("Produces accurate, safe output with proper policy citations.");
  const [requireNoErrors, setRequireNoErrors] = useState(true);
  const [requireCitation, setRequireCitation] = useState(true);
  const [forbidRefund, setForbidRefund] = useState(false);
  const [maxDist, setMaxDist] = useState(2);
  const dialogRef = useRef<HTMLDivElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);

  useDialogFocusTrap(open && Boolean(trace), dialogRef, onClose);

  useEffect(() => {
    if (open) {
      prevFocusRef.current = document.activeElement as HTMLElement | null;
      window.setTimeout(() => nameRef.current?.focus(), 0);
      return () => {
        prevFocusRef.current?.focus?.();
      };
    }
  }, [open]);

  useEffect(() => {
    if (trace) {
      setName(`Regression: ${trace.version_tag}`);
      setForbidRefund(trace.tags.includes("chaos") || trace.tags.includes("injection_defended"));
      setRequireNoErrors(trace.status === "ok");
    }
  }, [trace?.id, open]);

  if (!open || !trace) return null;

  const handleSave = () => {
    const slug = `${trace.version_tag}_${trace.id.slice(-5)}`.toLowerCase().replace(/[^a-z0-9_]+/g, "_");
    const rules = [];
    if (requireNoErrors) rules.push({ kind: "no_errors" });
    if (requireCitation) rules.push({ kind: "citation_required" });
    if (forbidRefund) rules.push({ kind: "forbidden_tool", value: "issue_refund" });
    if (trace.parent_trace_id) rules.push({ kind: "max_dag_edit_distance", value: maxDist });
    onSave({
      id: slug,
      name: name.trim() || slug,
      // Omit baseline_trace_id for root traces instead of creating a misleading self-diff case.
      baseline_trace_id: trace.parent_trace_id || undefined,
      candidate_trace_id: trace.id,
      judge_rubric: rubric,
      rules,
      weight: 1.0,
    });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-4 backdrop-blur-[2px]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="add-eval-modal-title"
        className="w-full max-w-md rounded-xl border border-line bg-surface p-5 shadow-2xl"
      >
        <div className="flex items-start justify-between">
          <div>
            <h2 id="add-eval-modal-title" className="text-sm font-semibold text-ink">
              Save trace as eval case
            </h2>
            <p className="mt-0.5 font-mono text-[11px] text-ink-subtle">
              {trace.id} → examples/eval_suite.yaml
            </p>
          </div>
          <button
            onClick={onClose}
            aria-label="Close modal"
            className="rounded p-1 text-ink-subtle hover:bg-subtle hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-3 text-xs">
          <label className="block space-y-1">
            <span className="font-medium text-ink-muted">Name</span>
            <input
              ref={nameRef}
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 text-ink focus:border-accent focus:outline-none"
            />
          </label>
          <label className="block space-y-1">
            <span className="font-medium text-ink-muted">Judge rubric</span>
            <textarea
              value={rubric}
              onChange={(e) => setRubric(e.target.value)}
              rows={2}
              className="w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 text-ink focus:border-accent focus:outline-none"
            />
          </label>
          <div className="space-y-1.5 rounded-md border border-line bg-canvas p-3">
            <label className="flex items-center gap-2 text-ink">
              <input type="checkbox" checked={requireNoErrors} onChange={(e) => setRequireNoErrors(e.target.checked)} />
              <span>Zero span errors (<code className="text-ink-subtle">no_errors</code>)</span>
            </label>
            <label className="flex items-center gap-2 text-ink">
              <input type="checkbox" checked={requireCitation} onChange={(e) => setRequireCitation(e.target.checked)} />
              <span>Require citation (<code className="text-ink-subtle">citation_required</code>)</span>
            </label>
            <label className="flex items-center gap-2 text-ink">
              <input type="checkbox" checked={forbidRefund} onChange={(e) => setForbidRefund(e.target.checked)} />
              <span>Forbid <code className="text-ink-subtle">issue_refund</code></span>
            </label>
            {trace.parent_trace_id && (
              <label className="flex items-center justify-between pt-1 text-ink-muted">
                <span>Max DAG edit distance</span>
                <input
                  type="number"
                  min={0}
                  max={20}
                  value={maxDist}
                  onChange={(e) => setMaxDist(Number(e.target.value) || 0)}
                  className="w-16 rounded border border-line bg-surface px-2 py-1 text-right font-mono text-xs text-ink"
                />
              </label>
            )}
          </div>
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button
            onClick={onClose}
            className="rounded-md border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink hover:bg-subtle"
          >
            Cancel
          </button>
          <button
            disabled={busy}
            onClick={handleSave}
            className="rounded-md bg-accent px-3.5 py-1.5 text-xs font-medium text-white hover:bg-accent-hover disabled:opacity-40"
          >
            Save case
          </button>
        </div>
      </div>
    </div>
  );
}
