"use client";

import React, { useEffect, useState } from "react";
import { Plus, X } from "lucide-react";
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-2xl border border-[#263046] bg-[#0d1119] p-5 shadow-2xl">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold text-white">Promote Trace to Eval Suite</h2>
            <p className="font-mono text-[11px] text-slate-400">
              {trace.id} · saved into examples/eval_suite.yaml
            </p>
          </div>
          <button onClick={onClose} className="rounded-lg p-1 text-slate-400 hover:bg-[#1a2232] hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-3 text-xs">
          <label className="block space-y-1">
            <span className="text-slate-300">Case Name</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 text-slate-100 focus:border-cyan-400 focus:outline-none"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-slate-300">Judge Rubric</span>
            <textarea
              value={rubric}
              onChange={(e) => setRubric(e.target.value)}
              rows={2}
              className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 text-slate-100 focus:border-cyan-400 focus:outline-none"
            />
          </label>
          <div className="space-y-1.5 rounded-lg border border-[#1f2636] bg-[#111622] p-3">
            <label className="flex items-center gap-2 text-slate-200">
              <input type="checkbox" checked={requireNoErrors} onChange={(e) => setRequireNoErrors(e.target.checked)} />
              <span>Require zero span errors (<code className="text-slate-400">no_errors</code>)</span>
            </label>
            <label className="flex items-center gap-2 text-slate-200">
              <input type="checkbox" checked={requireCitation} onChange={(e) => setRequireCitation(e.target.checked)} />
              <span>Require policy citation (<code className="text-slate-400">citation_required</code>)</span>
            </label>
            <label className="flex items-center gap-2 text-slate-200">
              <input type="checkbox" checked={forbidRefund} onChange={(e) => setForbidRefund(e.target.checked)} />
              <span>Forbid <code className="text-slate-400">issue_refund</code> tool call</span>
            </label>
            {trace.parent_trace_id && (
              <label className="flex items-center justify-between pt-1 text-slate-300">
                <span>Max DAG edit distance</span>
                <input
                  type="number"
                  min={0}
                  max={20}
                  value={maxDist}
                  onChange={(e) => setMaxDist(Number(e.target.value) || 0)}
                  className="w-16 rounded border border-[#2a3449] bg-[#090c12] px-2 py-1 text-right font-mono text-xs"
                />
              </label>
            )}
          </div>
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button
            onClick={onClose}
            className="rounded-lg border border-[#2a3449] bg-[#141a26] px-3.5 py-2 text-xs text-slate-300 hover:bg-[#1e2636]"
          >
            Cancel
          </button>
          <button
            disabled={busy}
            onClick={handleSave}
            className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" />
            Save Case
          </button>
        </div>
      </div>
    </div>
  );
}
