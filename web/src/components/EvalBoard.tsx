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
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-ink">Regression evals</h1>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Deterministic assertions, DAG trajectory similarity, and cached A/B-swapped Gemini judge with human calibration.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {latest && (
            <button
              onClick={copyPrMarkdown}
              className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink shadow-xs hover:bg-subtle"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5 text-ink-muted" />}
              {copied ? "Copied" : "Copy PR report"}
            </button>
          )}
          <button
            onClick={onRunEval}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-md bg-accent px-3.5 py-1.5 text-xs font-medium text-white shadow-xs transition hover:bg-accent-hover disabled:opacity-40"
          >
            <Play className="h-3 w-3 fill-current" />
            {busy ? "Running…" : "Run suite"}
          </button>
        </div>
      </div>

      {!latest ? (
        <div className="rounded-lg border border-line bg-surface p-10 text-center text-xs text-ink-subtle">
          No eval runs yet. Click <span className="font-medium text-ink">Run suite</span> to evaluate traces.
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3.5 md:grid-cols-5">
            <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
              <div className="text-[11px] font-medium text-ink-muted">CI gate</div>
              <div className={`mt-1 font-mono text-lg font-semibold tabular-nums ${latest.passed_gate ? "text-ok" : "text-err"}`}>
                {latest.passed_gate ? "PASS" : "FAIL"} {(latest.overall_score * 100).toFixed(0)}%
              </div>
            </div>
            <Stat label="Deterministic" value={`${(latest.deterministic_pass_rate * 100).toFixed(0)}%`} />
            <Stat label="DAG similarity" value={`${(latest.avg_trajectory_similarity * 100).toFixed(0)}%`} />
            <Stat
              label="Judge score"
              value={latest.avg_judge_score !== null ? `${(latest.avg_judge_score * 100).toFixed(0)}%` : "n/a"}
            />
            <Stat
              label="Human agree"
              value={latest.judge_human_agreement !== null ? `${(latest.judge_human_agreement * 100).toFixed(0)}%` : "—"}
            />
          </div>

          <div className="space-y-3">
            {latest.results.map((c) => (
              <div key={c.case_id} className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {c.passed ? (
                      <CheckCircle2 className="h-4 w-4 text-ok" />
                    ) : (
                      <XCircle className="h-4 w-4 text-err" />
                    )}
                    <span className="text-[13px] font-semibold text-ink">{c.case_name}</span>
                    <span className="font-mono text-[10.5px] text-ink-subtle tabular-nums">
                      det {c.deterministic_score.toFixed(2)} · traj {c.trajectory_score.toFixed(2)}
                      {c.judge_score !== null ? ` · judge ${c.judge_score.toFixed(2)}` : ""}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[11px]">
                    <span className="text-ink-subtle">Calibrate:</span>
                    <button
                      onClick={() => onFeedback(latest.id, c.case_id, c.judge_verdict?.passed ?? c.passed, true)}
                      className="inline-flex items-center gap-1 rounded border border-line bg-canvas px-2 py-0.5 text-ink-muted hover:border-ok-line hover:bg-ok-soft hover:text-ok"
                    >
                      <ThumbsUp className="h-3 w-3" /> Pass
                    </button>
                    <button
                      onClick={() => onFeedback(latest.id, c.case_id, c.judge_verdict?.passed ?? c.passed, false)}
                      className="inline-flex items-center gap-1 rounded border border-line bg-canvas px-2 py-0.5 text-ink-muted hover:border-err-line hover:bg-err-soft hover:text-err"
                    >
                      <ThumbsDown className="h-3 w-3" /> Fail
                    </button>
                  </div>
                </div>

                {c.judge_verdict && (
                  <div className="mt-2.5 rounded-md border border-line bg-canvas px-3 py-2 text-xs text-ink-muted">
                    <span className="mr-2 rounded bg-subtle px-1.5 py-0.5 font-mono text-[10px] font-medium text-ink">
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
                          ? "border-ok-line bg-ok-soft text-ok"
                          : "border-err-line bg-err-soft text-err"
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
            <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
              <div className="mb-2.5 text-[12px] font-semibold text-ink">Run history ({runs.length})</div>
              <div className="flex flex-wrap gap-1.5">
                {runs.slice(0, 12).map((r) => (
                  <div
                    key={r.id}
                    className={`rounded border px-2 py-1 font-mono text-[10.5px] tabular-nums ${
                      r.passed_gate ? "border-ok-line bg-ok-soft text-ok" : "border-err-line bg-err-soft text-err"
                    }`}
                  >
                    {(r.overall_score * 100).toFixed(0)}% · {r.id.slice(-5)}
                  </div>
                ))}
              </div>
            </div>
          )}

          {suite && (
            <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
              <div className="mb-2.5 flex items-center justify-between">
                <div className="text-[12px] font-semibold text-ink">
                  Suite cases · <code className="font-mono font-normal text-ink-muted">{suite.name}</code> ({suite.cases.length})
                </div>
                <span className="font-mono text-[10.5px] text-ink-subtle tabular-nums">
                  gate ≥ {(suite.fail_below * 100).toFixed(0)}%
                </span>
              </div>
              <div className="divide-y divide-line/70">
                {suite.cases.map((sc) => (
                  <div key={sc.id} className="flex items-center justify-between gap-3 py-2 text-xs first:pt-0 last:pb-0">
                    <div className="min-w-0">
                      <div className="truncate font-medium text-ink">{sc.name}</div>
                      <div className="font-mono text-[10px] text-ink-subtle">
                        {sc.id} · {sc.rules.length} rules
                        {sc.candidate_trace_id ? ` · ${sc.candidate_trace_id}` : sc.candidate_tag ? ` · ${sc.candidate_tag}` : ""}
                      </div>
                    </div>
                    <button
                      onClick={() => onDeleteCase(sc.id)}
                      disabled={busy}
                      title="Remove case"
                      className="rounded border border-line bg-canvas p-1.5 text-ink-subtle hover:border-err-line hover:bg-err-soft hover:text-err disabled:opacity-50"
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
    <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
      <div className="text-[11px] font-medium text-ink-muted">{label}</div>
      <div className="mt-1 font-mono text-lg font-semibold text-ink tabular-nums">{value}</div>
    </div>
  );
}
