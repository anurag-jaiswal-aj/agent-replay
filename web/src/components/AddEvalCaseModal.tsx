"use client";

import React, { useEffect, useState } from "react";
import { X } from "lucide-react";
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
      baseline_trace_id: trace.parent_trace_id || trace.id,
      candidate_trace_id: trace.id,
      judge_rubric: rubric,
      rules,
      weight: 1.0,
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-lg border border-zinc-700/80 bg-[#111113] p-5 shadow-2xl">
        <div className="flex items-start justify-between">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100">Save trace as eval case</h2>
            <p className="mt-0.5 font-mono text-[11px] text-zinc-500">
              {trace.id} → examples/eval_suite.yaml
            </p>
          </div>
          <button onClick={onClose} className="rounded p-1 text-zinc-500 hover:bg-zinc-800 hover:text-zinc-200">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-3 text-xs">
          <label className="block space-y-1">
            <span className="text-zinc-400">Name</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 text-zinc-100 focus:border-zinc-600 focus:outline-none"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-zinc-400">Judge rubric</span>
            <textarea
              value={rubric}
              onChange={(e) => setRubric(e.target.value)}
              rows={2}
              className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 text-zinc-100 focus:border-zinc-600 focus:outline-none"
            />
          </label>
          <div className="space-y-1.5 rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-3">
            <label className="flex items-center gap-2 text-zinc-300">
              <input type="checkbox" checked={requireNoErrors} onChange={(e) => setRequireNoErrors(e.target.checked)} />
              <span>Zero span errors (<code className="text-zinc-500">no_errors</code>)</span>
            </label>
            <label className="flex items-center gap-2 text-zinc-300">
              <input type="checkbox" checked={requireCitation} onChange={(e) => setRequireCitation(e.target.checked)} />
              <span>Require citation (<code className="text-zinc-500">citation_required</code>)</span>
            </label>
            <label className="flex items-center gap-2 text-zinc-300">
              <input type="checkbox" checked={forbidRefund} onChange={(e) => setForbidRefund(e.target.checked)} />
              <span>Forbid <code className="text-zinc-500">issue_refund</code></span>
            </label>
            {trace.parent_trace_id && (
              <label className="flex items-center justify-between pt-1 text-zinc-400">
                <span>Max DAG edit distance</span>
                <input
                  type="number"
                  min={0}
                  max={20}
                  value={maxDist}
                  onChange={(e) => setMaxDist(Number(e.target.value) || 0)}
                  className="w-16 rounded border border-zinc-800 bg-[#111113] px-2 py-1 text-right font-mono text-xs text-zinc-200"
                />
              </label>
            )}
          </div>
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button
            onClick={onClose}
            className="rounded-md border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800"
          >
            Cancel
          </button>
          <button
            disabled={busy}
            onClick={handleSave}
            className="rounded-md bg-zinc-100 px-3.5 py-1.5 text-xs font-medium text-zinc-950 hover:bg-white disabled:opacity-40"
          >
            Save case
          </button>
        </div>
      </div>
    </div>
  );
}
