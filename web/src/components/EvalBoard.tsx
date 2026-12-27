"use client";

import React, { useState } from "react";
import { Check, CheckCircle2, Copy, Play, ThumbsDown, ThumbsUp, Trash2, XCircle } from "lucide-react";
import type { EvalRun, EvalSuiteDef } from "@/lib/types";

export function EvalBoard({
  runs,
  suite,
  busy,
  onRunEval,
  onFeedback,
  onDeleteCase,
}: {
  runs: EvalRun[];
  suite: EvalSuiteDef | null;
  busy: boolean;
  onRunEval: () => void;
  onFeedback: (runId: string, caseId: string, judgePassed: boolean, humanPassed: boolean) => void;
  onDeleteCase: (caseId: string) => void;
}) {
  const latest = runs[0] || null;
  const [copied, setCopied] = useState(false);

  const copyPrMarkdown = () => {
    if (!latest) return;
    const lines = [
      `## AgentReplay Eval Gate: **${latest.passed_gate ? "PASS" : "FAIL"}** (${(latest.overall_score * 100).toFixed(1)}%)`,
      `- Deterministic: ${(latest.deterministic_pass_rate * 100).toFixed(0)}% | DAG Similarity: ${(latest.avg_trajectory_similarity * 100).toFixed(0)}% | Judge: ${latest.avg_judge_score !== null ? `${(latest.avg_judge_score * 100).toFixed(0)}%` : "n/a"}`,
      "",
      "| Case | Status | Det | DAG Sim | Judge |",
      "|---|---|---:|---:|---:|",
      ...latest.results.map(
        (c) =>
          `| ${c.case_name} | ${c.passed ? "PASS" : "FAIL"} | ${c.deterministic_score.toFixed(2)} | ${c.trajectory_score.toFixed(2)} | ${c.judge_score !== null ? c.judge_score.toFixed(2) : "-"} |`
      ),
    ];
    navigator.clipboard.writeText(lines.join("\n")).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#1f2636] bg-[#0d1119] p-4">
        <div>
          <h2 className="text-sm font-semibold text-white">3-Tier Regression Eval Pyramid</h2>
          <p className="text-xs text-slate-400">
            Deterministic assertions (0 API calls) → DAG trajectory edit distance → Cached Gemini judge + human calibration.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {latest && (
            <button
              onClick={copyPrMarkdown}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a3449] bg-[#131823] px-3 py-2 text-xs text-slate-200 hover:bg-[#1c2333]"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-300" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? "Copied PR Markdown" : "Copy PR Report"}
            </button>
          )}
          <button
            onClick={onRunEval}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3.5 py-2 text-xs font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {busy ? "Running Suite..." : "Run Eval Suite"}
          </button>
        </div>
      </div>

      {!latest ? (
        <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-8 text-center text-sm text-slate-400">
          No eval runs recorded yet. Click <span className="text-emerald-300">Run Eval Suite</span> to evaluate your traces.
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-3">
              <div className="text-[10px] uppercase text-slate-400">CI Gate</div>
              <div className={`mt-1 font-mono text-lg font-bold ${latest.passed_gate ? "text-emerald-400" : "text-red-400"}`}>
                {latest.passed_gate ? "PASS" : "FAIL"} ({(latest.overall_score * 100).toFixed(0)}%)
              </div>
            </div>
            <Stat label="Deterministic" value={`${(latest.deterministic_pass_rate * 100).toFixed(0)}%`} />
            <Stat label="DAG Similarity" value={`${(latest.avg_trajectory_similarity * 100).toFixed(0)}%`} />
            <Stat
              label="Judge Score"
              value={latest.avg_judge_score !== null ? `${(latest.avg_judge_score * 100).toFixed(0)}%` : "n/a"}
            />
            <Stat
              label="Judge ↔ Human"
              value={
                latest.judge_human_agreement !== null ? `${(latest.judge_human_agreement * 100).toFixed(0)}%` : "uncalibrated"
              }
            />
          </div>

          <div className="space-y-3">
            {latest.results.map((c) => (
              <div key={c.case_id} className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {c.passed ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    ) : (
                      <XCircle className="h-4 w-4 text-red-400" />
                    )}
                    <span className="text-sm font-semibold text-white">{c.case_name}</span>
                    <span className="font-mono text-[11px] text-slate-400">
                      det:{c.deterministic_score.toFixed(2)} · traj:{c.trajectory_score.toFixed(2)}
                      {c.judge_score !== null ? ` · judge:${c.judge_score.toFixed(2)}` : ""}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[11px]">
                    <span className="text-slate-400">Human calibrate:</span>
                    <button
                      onClick={() => onFeedback(latest.id, c.case_id, c.judge_verdict?.passed ?? c.passed, true)}
                      className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-emerald-300 hover:bg-emerald-500/20"
                    >
                      <ThumbsUp className="h-3 w-3" /> Pass
                    </button>
                    <button
                      onClick={() => onFeedback(latest.id, c.case_id, c.judge_verdict?.passed ?? c.passed, false)}
                      className="inline-flex items-center gap-1 rounded border border-red-500/30 bg-red-500/10 px-2 py-1 text-red-300 hover:bg-red-500/20"
                    >
                      <ThumbsDown className="h-3 w-3" /> Fail
                    </button>
                  </div>
                </div>

                {c.judge_verdict && (
                  <div className="mt-2 rounded-lg border border-[#1f2636] bg-[#111622] px-3 py-2 text-xs text-slate-300">
                    <span className="mr-2 rounded bg-violet-500/20 px-1.5 py-0.5 font-mono text-[10px] text-violet-200">
                      {c.judge_verdict.mode}
                      {c.judge_verdict.cached ? " · cached" : ""}
                      {c.judge_verdict.position_bias_checked ? " · A/B checked" : ""}
                    </span>
                    {c.judge_verdict.reasoning}
                  </div>
                )}

                <div className="mt-3 flex flex-wrap gap-1.5">
                  {c.assertions.map((a, idx) => (
                    <span
                      key={idx}
                      title={a.message}
                      className={`rounded-md border px-2 py-0.5 font-mono text-[10px] ${
                        a.passed
                          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                          : "border-red-500/35 bg-red-500/15 text-red-300"
                      }`}
                    >
                      {a.passed ? "✓" : "✗"} {a.kind}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>

          {runs.length > 1 && (
            <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-4">
              <div className="mb-2 text-xs font-semibold text-slate-300">Run History ({runs.length})</div>
              <div className="flex flex-wrap gap-2">
                {runs.slice(0, 12).map((r) => (
                  <div
                    key={r.id}
                    className={`rounded-lg border px-2.5 py-1.5 font-mono text-[11px] ${
                      r.passed_gate
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                        : "border-red-500/30 bg-red-500/10 text-red-300"
                    }`}
                  >
                    {(r.overall_score * 100).toFixed(0)}% · {r.id.slice(-5)}
                  </div>
                ))}
              </div>
            </div>
          )}

          {suite && (
            <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-4">
              <div className="mb-2 flex items-center justify-between">
                <div className="text-xs font-semibold text-slate-300">
                  Configured Suite Cases (<code className="text-cyan-300">{suite.name}</code>, {suite.cases.length})
                </div>
                <span className="font-mono text-[10px] text-slate-500">gate ≥ {(suite.fail_below * 100).toFixed(0)}%</span>
              </div>
              <div className="space-y-2">
                {suite.cases.map((sc) => (
                  <div key={sc.id} className="flex items-center justify-between gap-3 rounded-lg border border-[#1f2636] bg-[#111622] px-3 py-2 text-xs">
                    <div className="min-w-0">
                      <div className="truncate font-medium text-white">{sc.name}</div>
                      <div className="font-mono text-[10px] text-slate-500">
                        {sc.id} · {sc.rules.length} rules
                        {sc.candidate_trace_id ? ` · cand:${sc.candidate_trace_id}` : sc.candidate_tag ? ` · tag:${sc.candidate_tag}` : ""}
                      </div>
                    </div>
                    <button
                      onClick={() => onDeleteCase(sc.id)}
                      disabled={busy}
                      title="Remove case from eval_suite.yaml"
                      className="rounded border border-red-500/30 bg-red-500/10 p-1.5 text-red-300 hover:bg-red-500/20 disabled:opacity-50"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-3">
      <div className="text-[10px] uppercase text-slate-400">{label}</div>
      <div className="mt-1 font-mono text-lg font-semibold text-white">{value}</div>
    </div>
  );
}
