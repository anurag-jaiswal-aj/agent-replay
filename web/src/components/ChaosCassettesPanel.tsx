"use client";

import React, { useState } from "react";
import { Download, Trash2 } from "lucide-react";
import type { Cassette, ChaosSweepResult, Trace } from "@/lib/types";

const VERDICT_STYLE: Record<string, string> = {
  resilient: "bg-emerald-500/10 text-emerald-400",
  impacted: "bg-amber-500/10 text-amber-400",
  crashed: "bg-red-500/10 text-red-400",
};

export function ChaosCassettesPanel({
  traces,
  selectedTraceId,
  cassettes,
  sweep,
  busy,
  onRunSweep,
  onDeleteCassette,
  onInspectFork,
}: {
  traces: Trace[];
  selectedTraceId: string;
  cassettes: Cassette[];
  sweep: ChaosSweepResult | null;
  busy: boolean;
  onRunSweep: (traceId: string, persistForks: boolean) => void;
  onDeleteCassette: (id: string) => void;
  onInspectFork: (traceId: string) => void;
}) {
  const [targetId, setTargetId] = useState(selectedTraceId || traces[0]?.id || "");
  const [persistForks, setPersistForks] = useState(false);

  const downloadCassette = (c: Cassette) => {
    const blob = new Blob([JSON.stringify(c, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${c.name || c.id}.cassette.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-4">
      <div className="space-y-3 rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold tracking-[-0.01em] text-zinc-100">Chaos sweep</h2>
            <p className="mt-0.5 text-xs text-zinc-500">
              Injects generated red-team faults into a trace and measures resilient vs. crashed outcomes.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={targetId || selectedTraceId}
              onChange={(e) => setTargetId(e.target.value)}
              className="rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 font-mono text-[11px] text-zinc-200 focus:border-zinc-600 focus:outline-none"
            >
              {traces.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.version_tag} ({t.id})
                </option>
              ))}
            </select>
            <label className="inline-flex items-center gap-1.5 text-xs text-zinc-400">
              <input
                type="checkbox"
                checked={persistForks}
                onChange={(e) => setPersistForks(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-900"
              />
              Save forks
            </label>
            <button
              onClick={() => onRunSweep(targetId || selectedTraceId, persistForks)}
              disabled={busy || !(targetId || selectedTraceId)}
              className="rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white disabled:opacity-40"
            >
              {busy ? "Running…" : "Run sweep"}
            </button>
          </div>
        </div>

        {sweep && (
          <div className="space-y-3 pt-1">
            <div className="grid grid-cols-2 gap-2.5 md:grid-cols-4">
              <Stat label="Resilience" value={`${(sweep.resilience_score * 100).toFixed(0)}%`} />
              <Stat label="Resilient" value={String(sweep.resilient)} color="text-emerald-400" />
              <Stat label="Impacted" value={String(sweep.impacted)} color="text-amber-400" />
              <Stat label="Crashed" value={String(sweep.crashed)} color="text-red-400" />
            </div>

            <div className="overflow-hidden rounded-md border border-zinc-800/80">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-zinc-800 bg-[#0e0e10] text-[10px] uppercase tracking-wide text-zinc-500">
                  <tr>
                    <th className="px-3 py-2 font-medium">Verdict</th>
                    <th className="px-3 py-2 font-medium">Span</th>
                    <th className="px-3 py-2 font-medium">Fault</th>
                    <th className="px-3 py-2 font-medium">Dist</th>
                    <th className="px-3 py-2 font-medium">Outcome</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-800/60">
                  {sweep.matrix.map((row, idx) => (
                    <tr key={idx} className="hover:bg-zinc-900/40">
                      <td className="px-3 py-2">
                        <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] uppercase ${VERDICT_STYLE[row.verdict]}`}>
                          {row.verdict}
                        </span>
                      </td>
                      <td className="px-3 py-2 font-mono text-zinc-200">{row.target_name}</td>
                      <td className="px-3 py-2 font-mono text-zinc-400">{row.fault}</td>
                      <td className="px-3 py-2 font-mono text-zinc-400 tabular-nums">{row.dag_edit_distance}</td>
                      <td className="px-3 py-2 text-[11px] text-zinc-500">
                        <div className="flex items-center justify-between gap-2">
                          <span className="line-clamp-2">{row.summary || row.rationale}</span>
                          {row.fork_trace_id && (
                            <button
                              onClick={() => onInspectFork(row.fork_trace_id!)}
                              className="shrink-0 rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[10px] text-zinc-200 hover:bg-zinc-800"
                            >
                              Inspect
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
        <h2 className="text-sm font-semibold tracking-[-0.01em] text-zinc-100">
          Cassettes <span className="font-mono text-xs font-normal text-zinc-500">{cassettes.length}</span>
        </h2>
        <p className="mt-0.5 text-xs text-zinc-500">
          Saved JSON fixtures for deterministic replay in CI or MCP proxy sessions.
        </p>

        {cassettes.length === 0 ? (
          <div className="mt-3 rounded-md border border-dashed border-zinc-800 p-6 text-center text-xs text-zinc-500">
            No cassettes saved yet. Open any trace and click <span className="text-zinc-300">Save cassette</span>.
          </div>
        ) : (
          <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
            {cassettes.map((c) => (
              <div key={c.id} className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate font-mono text-xs font-medium text-zinc-200">{c.name}</div>
                    <div className="mt-0.5 font-mono text-[10px] text-zinc-500 tabular-nums">
                      {c.id} · {c.source_trace_id} · {c.fixtures.length} fixtures
                    </div>
                  </div>
                  <div className="flex gap-1">
                    <button
                      onClick={() => downloadCassette(c)}
                      title="Download JSON cassette"
                      className="rounded border border-zinc-800 bg-zinc-900 p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200"
                    >
                      <Download className="h-3.5 w-3.5" />
                    </button>
                    <button
                      onClick={() => onDeleteCassette(c.id)}
                      title="Delete cassette"
                      className="rounded border border-zinc-800 bg-zinc-900 p-1.5 text-zinc-500 hover:border-red-500/40 hover:bg-red-500/10 hover:text-red-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function Stat({ label, value, color = "text-zinc-100" }: { label: string; value: string; color?: string }) {
  return (
    <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2.5">
      <div className="text-[10px] uppercase tracking-wide text-zinc-500">{label}</div>
      <div className={`mt-0.5 font-mono text-base font-semibold tabular-nums ${color}`}>{value}</div>
    </div>
  );
}
