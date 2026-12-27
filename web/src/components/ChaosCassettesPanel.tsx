"use client";

import React, { useState } from "react";
import { Archive, Download, Flame, ShieldAlert, Trash2 } from "lucide-react";
import type { Cassette, ChaosSweepResult, Trace } from "@/lib/types";

const VERDICT_STYLE: Record<string, string> = {
  resilient: "bg-emerald-500/15 text-emerald-300 border-emerald-500/35",
  impacted: "bg-amber-500/15 text-amber-300 border-amber-500/35",
  crashed: "bg-red-500/15 text-red-300 border-red-500/35",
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
      <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Flame className="h-4 w-4 text-orange-400" />
              Automated Chaos Resilience Sweep
            </h2>
            <p className="text-xs text-slate-400">
              Runs every generated red-team fault rule against a recorded trace and scores crash vs. graceful resilience.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={targetId || selectedTraceId}
              onChange={(e) => setTargetId(e.target.value)}
              className="rounded-lg border border-[#2a3449] bg-[#090c12] px-2.5 py-1.5 font-mono text-xs text-slate-100"
            >
              {traces.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.version_tag} ({t.id})
                </option>
              ))}
            </select>
            <label className="inline-flex items-center gap-1.5 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={persistForks}
                onChange={(e) => setPersistForks(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900"
              />
              Save forks
            </label>
            <button
              onClick={() => onRunSweep(targetId || selectedTraceId, persistForks)}
              disabled={busy || !(targetId || selectedTraceId)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-orange-500 px-3 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-orange-400 disabled:opacity-50"
            >
              <ShieldAlert className="h-3.5 w-3.5" />
              {busy ? "Sweeping..." : "Run Chaos Sweep"}
            </button>
          </div>
        </div>

        {sweep && (
          <div className="space-y-3 pt-2">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Resilience Score" value={`${(sweep.resilience_score * 100).toFixed(0)}%`} color="text-cyan-300" />
              <Stat label="Resilient" value={String(sweep.resilient)} color="text-emerald-300" />
              <Stat label="Impacted" value={String(sweep.impacted)} color="text-amber-300" />
              <Stat label="Crashed" value={String(sweep.crashed)} color="text-red-300" />
            </div>

            <div className="overflow-hidden rounded-lg border border-[#1f2636]">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#1f2636] bg-[#111622] text-[10px] uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Verdict</th>
                    <th className="px-3 py-2">Target Span</th>
                    <th className="px-3 py-2">Fault</th>
                    <th className="px-3 py-2">DAG Dist</th>
                    <th className="px-3 py-2">Outcome</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1a2030]">
                  {sweep.matrix.map((row, idx) => (
                    <tr key={idx} className="hover:bg-[#131926]">
                      <td className="px-3 py-2.5">
                        <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase ${VERDICT_STYLE[row.verdict]}`}>
                          {row.verdict}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 font-mono text-slate-100">{row.target_name}</td>
                      <td className="px-3 py-2.5 font-mono text-orange-200">{row.fault}</td>
                      <td className="px-3 py-2.5 font-mono text-slate-300">{row.dag_edit_distance}</td>
                      <td className="px-3 py-2.5 text-[11px] text-slate-400">
                        <div className="flex items-center justify-between gap-2">
                          <span className="line-clamp-2">{row.summary || row.rationale}</span>
                          {row.fork_trace_id && (
                            <button
                              onClick={() => onInspectFork(row.fork_trace_id!)}
                              className="shrink-0 rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-0.5 text-[10px] text-cyan-200 hover:bg-cyan-500/20"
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

      <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-4">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
          <Archive className="h-4 w-4 text-cyan-300" />
          Saved Replay Cassettes ({cassettes.length})
        </h2>
        <p className="mt-0.5 text-xs text-slate-400">
          Frozen JSON fixture snapshots used for 0-cost deterministic replay in CI or MCP proxy sessions.
        </p>

        {cassettes.length === 0 ? (
          <div className="mt-4 rounded-lg border border-dashed border-[#283146] p-6 text-center text-xs text-slate-500">
            No cassettes saved yet. Open any trace and click <span className="text-slate-300">Cassette</span> to freeze it.
          </div>
        ) : (
          <div className="mt-3 grid grid-cols-1 gap-2.5 md:grid-cols-2">
            {cassettes.map((c) => (
              <div key={c.id} className="rounded-lg border border-[#1f2636] bg-[#111622] p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate font-mono text-xs font-semibold text-white">{c.name}</div>
                    <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                      {c.id} · src:{c.source_trace_id} · {c.fixtures.length} fixtures
                    </div>
                  </div>
                  <div className="flex gap-1">
                    <button
                      onClick={() => downloadCassette(c)}
                      title="Download JSON cassette"
                      className="rounded border border-[#2a3449] bg-[#0b0e15] p-1.5 text-slate-300 hover:bg-[#1a2232]"
                    >
                      <Download className="h-3.5 w-3.5" />
                    </button>
                    <button
                      onClick={() => onDeleteCassette(c.id)}
                      title="Delete cassette"
                      className="rounded border border-red-500/30 bg-red-500/10 p-1.5 text-red-300 hover:bg-red-500/20"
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

function Stat({ label, value, color }: { label: string; value: string; color: string }) {
  return (
    <div className="rounded-lg border border-[#1f2636] bg-[#111622] p-2.5">
      <div className="text-[10px] uppercase text-slate-400">{label}</div>
      <div className={`mt-0.5 font-mono text-lg font-semibold ${color}`}>{value}</div>
    </div>
  );
}
