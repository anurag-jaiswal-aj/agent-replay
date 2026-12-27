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
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
        <div>
          <h2 className="text-sm font-semibold tracking-[-0.01em] text-zinc-100">Regression Evals</h2>
          <p className="mt-0.5 text-xs text-zinc-500">
            Deterministic rules, DAG edit distance, and cached A/B-swapped Gemini judge with human calibration.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {latest && (
            <button
              onClick={copyPrMarkdown}
              className="inline-flex items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? "Copied" : "Copy report"}
            </button>
          )}
          <button
            onClick={onRunEval}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-md bg-zinc-100 px-3.5 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white disabled:opacity-40"
          >
            <Play className="h-3 w-3 fill-current" />
            {busy ? "Running…" : "Run suite"}
          </button>
        </div>
      </div>

      {!latest ? (
        <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-8 text-center text-xs text-zinc-500">
          No eval runs yet. Click <span className="text-zinc-200">Run suite</span> to evaluate traces.
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2.5 md:grid-cols-5">
            <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-3">
              <div className="text-[10px] uppercase tracking-wide text-zinc-500">Gate</div>
              <div className={`mt-1 font-mono text-base font-semibold tabular-nums ${latest.passed_gate ? "text-emerald-400" : "text-red-400"}`}>
                {latest.passed_gate ? "PASS" : "FAIL"} {(latest.overall_score * 100).toFixed(0)}%
              </div>
            </div>
            <Stat label="Deterministic" value={`${(latest.deterministic_pass_rate * 100).toFixed(0)}%`} />
            <Stat label="DAG sim" value={`${(latest.avg_trajectory_similarity * 100).toFixed(0)}%`} />
            <Stat
              label="Judge"
              value={latest.avg_judge_score !== null ? `${(latest.avg_judge_score * 100).toFixed(0)}%` : "n/a"}
            />
            <Stat
              label="Human agree"
              value={
                latest.judge_human_agreement !== null ? `${(latest.judge_human_agreement * 100).toFixed(0)}%` : "—"
              }
            />
          </div>

          <div className="space-y-2.5">
            {latest.results.map((c) => (
              <div key={c.case_id} className="rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {c.passed ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                    ) : (
                      <XCircle className="h-4 w-4 text-red-500" />
                    )}
                    <span className="text-[13px] font-medium text-zinc-100">{c.case_name}</span>
                    <span className="font-mono text-[10px] text-zinc-500 tabular-nums">
                      det {c.deterministic_score.toFixed(2)} · traj {c.trajectory_score.toFixed(2)}
                      {c.judge_score !== null ? ` · judge ${c.judge_score.toFixed(2)}` : ""}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[11px]">
                    <span className="text-zinc-500">Calibrate:</span>
                    <button
                      onClick={() => onFeedback(latest.id, c.case_id, c.judge_verdict?.passed ?? c.passed, true)}
                      className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 text-zinc-300 hover:border-emerald-500/40 hover:text-emerald-400"
                    >
                      <ThumbsUp className="h-3 w-3" /> Pass
                    </button>
                    <button
                      onClick={() => onFeedback(latest.id, c.case_id, c.judge_verdict?.passed ?? c.passed, false)}
                      className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 text-zinc-300 hover:border-red-500/40 hover:text-red-400"
                    >
                      <ThumbsDown className="h-3 w-3" /> Fail
                    </button>
                  </div>
                </div>

                {c.judge_verdict && (
                  <div className="mt-2.5 rounded-md border border-zinc-800/80 bg-[#0c0c0e] px-3 py-2 text-xs text-zinc-400">
                    <span className="mr-2 rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-[10px] text-zinc-300">
                      {c.judge_verdict.mode}
                      {c.judge_verdict.cached ? " · cached" : ""}
                      {c.judge_verdict.position_bias_checked ? " · A/B" : ""}
                    </span>
                    {c.judge_verdict.reasoning}
                  </div>
                )}

                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  {c.assertions.map((a, idx) => (
                    <span
                      key={idx}
                      title={a.message}
                      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                        a.passed
                          ? "border-zinc-800 bg-[#0c0c0e] text-emerald-400"
                          : "border-red-500/30 bg-red-500/10 text-red-400"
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
            <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
              <div className="mb-2 text-[11px] font-medium text-zinc-400">History ({runs.length})</div>
              <div className="flex flex-wrap gap-1.5">
                {runs.slice(0, 12).map((r) => (
                  <div
                    key={r.id}
                    className={`rounded border px-2 py-1 font-mono text-[10px] tabular-nums ${
                      r.passed_gate
                        ? "border-zinc-800 bg-[#0c0c0e] text-emerald-400"
                        : "border-red-500/30 bg-red-500/10 text-red-400"
                    }`}
                  >
                    {(r.overall_score * 100).toFixed(0)}% · {r.id.slice(-5)}
                  </div>
                ))}
              </div>
            </div>
          )}

          {suite && (
            <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
              <div className="mb-2.5 flex items-center justify-between">
                <div className="text-[11px] font-medium text-zinc-400">
                  Suite cases · <code className="text-zinc-200">{suite.name}</code> ({suite.cases.length})
                </div>
                <span className="font-mono text-[10px] text-zinc-500 tabular-nums">gate ≥ {(suite.fail_below * 100).toFixed(0)}%</span>
              </div>
              <div className="divide-y divide-zinc-800/60">
                {suite.cases.map((sc) => (
                  <div key={sc.id} className="flex items-center justify-between gap-3 py-2 text-xs first:pt-0 last:pb-0">
                    <div className="min-w-0">
                      <div className="truncate font-medium text-zinc-200">{sc.name}</div>
                      <div className="font-mono text-[10px] text-zinc-500">
                        {sc.id} · {sc.rules.length} rules
                        {sc.candidate_trace_id ? ` · ${sc.candidate_trace_id}` : sc.candidate_tag ? ` · ${sc.candidate_tag}` : ""}
                      </div>
                    </div>
                    <button
                      onClick={() => onDeleteCase(sc.id)}
                      disabled={busy}
                      title="Remove case"
                      className="rounded border border-zinc-800 bg-zinc-900 p-1 text-zinc-500 hover:border-red-500/40 hover:bg-red-500/10 hover:text-red-400 disabled:opacity-50"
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
    <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-3">
      <div className="text-[10px] uppercase tracking-wide text-zinc-500">{label}</div>
      <div className="mt-1 font-mono text-base font-semibold text-zinc-100 tabular-nums">{value}</div>
    </div>
  );
}
