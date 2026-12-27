"use client";

import React from "react";
import type { Trace, TraceDiff } from "@/lib/types";

const CHANGE_BADGE: Record<string, string> = {
  unchanged: "bg-slate-700/40 text-slate-300",
  replayed: "bg-cyan-500/20 text-cyan-300",
  modified: "bg-amber-500/20 text-amber-300",
  added: "bg-emerald-500/20 text-emerald-300",
  removed: "bg-rose-500/20 text-rose-300",
  chaos: "bg-orange-500/25 text-orange-200",
};

export function DiffPanel({
  traces,
  baselineId,
  candidateId,
  diff,
  onChangeBaseline,
  onChangeCandidate,
}: {
  traces: Trace[];
  baselineId: string;
  candidateId: string;
  diff: TraceDiff | null;
  onChangeBaseline: (id: string) => void;
  onChangeCandidate: (id: string) => void;
}) {
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#1f2636] bg-[#0d1119] p-4 md:grid-cols-2">
        <label className="space-y-1 text-xs">
          <span className="text-slate-400">Baseline Trace</span>
          <select
            value={baselineId}
            onChange={(e) => onChangeBaseline(e.target.value)}
            className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 font-mono text-xs text-slate-100"
          >
            {traces.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} — {t.id} ({t.status})
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-xs">
          <span className="text-slate-400">Candidate Trace</span>
          <select
            value={candidateId}
            onChange={(e) => onChangeCandidate(e.target.value)}
            className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 font-mono text-xs text-slate-100"
          >
            {traces.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} — {t.id} ({t.status})
              </option>
            ))}
          </select>
        </label>
      </div>

      {diff && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
            <MetricCard label="DAG Edit Dist" value={String(diff.dag_edit_distance)} />
            <MetricCard label="Similarity" value={`${(diff.similarity_score * 100).toFixed(0)}%`} highlight="cyan" />
            <MetricCard label="Replayed" value={String(diff.replayed_span_count)} highlight="emerald" />
            <MetricCard label="Live Spans" value={String(diff.live_span_count)} />
            <MetricCard label="Token Δ" value={`${diff.token_delta >= 0 ? "+" : ""}${diff.token_delta}`} />
            <MetricCard label="Latency Δ" value={`${diff.latency_delta_ms >= 0 ? "+" : ""}${diff.latency_delta_ms.toFixed(1)}ms`} />
          </div>

          <div className="overflow-hidden rounded-xl border border-[#1f2636] bg-[#0d1119]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#1f2636] bg-[#111622] text-[11px] uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="px-4 py-2.5">Change</th>
                  <th className="px-4 py-2.5">Span</th>
                  <th className="px-4 py-2.5">Baseline Output</th>
                  <th className="px-4 py-2.5">Candidate Output / Error</th>
                  <th className="px-4 py-2.5">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a2030]">
                {diff.items.map((item, idx) => (
                  <tr key={idx} className="align-top hover:bg-[#131926]">
                    <td className="px-4 py-3">
                      <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] uppercase ${CHANGE_BADGE[item.change]}`}>
                        {item.change}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-mono font-semibold text-slate-100">{item.name}</div>
                      <div className="text-[10px] text-slate-500">{item.span_type}</div>
                    </td>
                    <td className="max-w-[280px] px-4 py-3">
                      <pre className="max-h-24 overflow-auto rounded bg-[#090c12] p-2 text-[10px] text-slate-400">
                        {item.baseline_error || JSON.stringify(item.baseline_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="max-w-[280px] px-4 py-3">
                      <pre
                        className={`max-h-24 overflow-auto rounded bg-[#090c12] p-2 text-[10px] ${
                          item.candidate_error ? "text-red-300" : item.change === "chaos" ? "text-orange-200" : "text-emerald-200"
                        }`}
                      >
                        {item.candidate_error || JSON.stringify(item.candidate_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="px-4 py-3 text-[11px] text-slate-400">{item.notes.join("; ") || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

function MetricCard({ label, value, highlight }: { label: string; value: string; highlight?: "cyan" | "emerald" }) {
  const color = highlight === "cyan" ? "text-cyan-300" : highlight === "emerald" ? "text-emerald-300" : "text-white";
  return (
    <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-3">
      <div className="text-[10px] uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`mt-1 font-mono text-lg font-semibold ${color}`}>{value}</div>
    </div>
  );
}
