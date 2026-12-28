"use client";

import React, { useState } from "react";
import { Download, Trash2 } from "lucide-react";
import { triggerBlobDownload } from "@/lib/api";
import type { Cassette, ChaosSweepResult, Trace } from "@/lib/types";

const VERDICT_STYLE: Record<string, string> = {
  unchanged: "border border-line bg-subtle text-ink-muted",
  output_changed: "border border-warn-line bg-warn-soft text-warn",
  error_injected: "border border-err-line bg-err-soft text-err",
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

  const effectiveTarget = traces.some((t) => t.id === targetId)
    ? targetId
    : traces.some((t) => t.id === selectedTraceId)
      ? selectedTraceId
      : traces[0]?.id || "";

  const downloadCassette = (c: Cassette) => {
    const blob = new Blob([JSON.stringify(c, null, 2)], { type: "application/json" });
    triggerBlobDownload(blob, `${(c.name || c.id).replace(/[^a-zA-Z0-9._-]/g, "_")}.cassette.json`);
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-ink">Chaos &amp; cassettes</h1>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Snapshot preview of generated fault rules (does not re-run agent code), plus saved replay cassettes.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={effectiveTarget}
            onChange={(e) => setTargetId(e.target.value)}
            aria-label="Target trace for chaos sweep"
            className="rounded-md border border-line bg-surface px-2.5 py-1.5 font-mono text-[11.5px] text-ink focus:border-accent focus:outline-none"
          >
            {traces.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} ({t.id})
              </option>
            ))}
          </select>
          <label className="inline-flex items-center gap-1.5 text-xs text-ink-muted">
            <input
              type="checkbox"
              checked={persistForks}
              onChange={(e) => setPersistForks(e.target.checked)}
              className="rounded border-line-strong"
            />
            Save forks
          </label>
          <button
            onClick={() => onRunSweep(effectiveTarget, persistForks)}
            disabled={busy || !effectiveTarget}
            className="rounded-md bg-accent px-3.5 py-1.5 text-xs font-medium text-white shadow-xs transition hover:bg-accent-hover disabled:opacity-40"
          >
            {busy ? "Sweeping…" : "Run sweep"}
          </button>
        </div>
      </div>

      {sweep && (
        <div className="space-y-4">
          <div className="rounded-md border border-warn-line bg-warn-soft px-3.5 py-2 text-xs text-warn">
            {sweep.disclaimer}
          </div>
          <div className="grid grid-cols-2 gap-3.5 md:grid-cols-4">
            <Stat label="Scenarios" value={String(sweep.total_scenarios)} />
            <Stat label="Error injected" value={String(sweep.error_injected)} color="text-err" />
            <Stat label="Output changed" value={String(sweep.output_changed)} color="text-warn" />
            <Stat label="Unchanged" value={String(sweep.unchanged)} color="text-ink-muted" />
          </div>

          <div className="overflow-hidden rounded-lg border border-line bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-line bg-subtle/60 text-[10.5px] font-medium uppercase tracking-wider text-ink-subtle">
                <tr>
                  <th className="px-4 py-2.5">Verdict</th>
                  <th className="px-4 py-2.5">Span</th>
                  <th className="px-4 py-2.5">Fault</th>
                  <th className="px-4 py-2.5">Dist</th>
                  <th className="px-4 py-2.5">Outcome</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line/70">
                {sweep.matrix.map((row, idx) => (
                  <tr key={idx} className="hover:bg-subtle/40">
                    <td className="px-4 py-2.5">
                      <span className={`rounded-full px-2 py-0.5 font-mono text-[10px] font-medium uppercase ${VERDICT_STYLE[row.verdict]}`}>
                        {row.verdict}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 font-mono font-medium text-ink">{row.target_name}</td>
                    <td className="px-4 py-2.5 font-mono text-ink-muted">{row.fault}</td>
                    <td className="px-4 py-2.5 font-mono text-ink-muted tabular-nums">{row.dag_edit_distance}</td>
                    <td className="px-4 py-2.5 text-[11px] text-ink-muted">
                      <div className="flex items-center justify-between gap-2">
                        <span className="line-clamp-2">{row.summary || row.rationale}</span>
                        {row.fork_trace_id && (
                          <button
                            onClick={() => onInspectFork(row.fork_trace_id!)}
                            className="shrink-0 rounded border border-line bg-canvas px-2 py-0.5 text-[10px] font-medium text-accent hover:bg-subtle"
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

      <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
        <h2 className="text-[13px] font-semibold text-ink">
          Saved cassettes <span className="font-mono text-xs font-normal text-ink-subtle">{cassettes.length}</span>
        </h2>
        <p className="mt-0.5 text-xs text-ink-muted">
          Frozen JSON fixture snapshots used for deterministic offline replay in CI or MCP proxy sessions.
        </p>

        {cassettes.length === 0 ? (
          <div className="mt-3 rounded-md border border-dashed border-line-strong p-8 text-center text-xs text-ink-subtle">
            No cassettes saved yet. Open any trace and click <span className="font-medium text-ink">Cassette</span>.
          </div>
        ) : (
          <div className="mt-3 grid grid-cols-1 gap-2.5 md:grid-cols-2">
            {cassettes.map((c) => (
              <div key={c.id} className="rounded-md border border-line bg-canvas p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate font-mono text-xs font-semibold text-ink">{c.name}</div>
                    <div className="mt-0.5 font-mono text-[10px] text-ink-subtle tabular-nums">
                      {c.id} · {c.source_trace_id} · {c.fixtures.length} fixtures
                    </div>
                  </div>
                  <div className="flex gap-1">
                    <button
                      onClick={() => downloadCassette(c)}
                      title="Download JSON cassette"
                      aria-label={`Download cassette ${c.name}`}
                      className="rounded border border-line bg-surface p-1.5 text-ink-muted hover:bg-subtle hover:text-ink"
                    >
                      <Download className="h-3.5 w-3.5" />
                    </button>
                    <button
                      onClick={() => onDeleteCassette(c.id)}
                      disabled={busy}
                      title="Delete cassette"
                      aria-label={`Delete cassette ${c.name}`}
                      className="rounded border border-line bg-surface p-1.5 text-ink-subtle hover:border-err-line hover:bg-err-soft hover:text-err disabled:opacity-40"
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

function Stat({ label, value, color = "text-ink" }: { label: string; value: string; color?: string }) {
  return (
    <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
      <div className="text-[11px] font-medium text-ink-muted">{label}</div>
      <div className={`mt-1 font-mono text-lg font-semibold tabular-nums ${color}`}>{value}</div>
    </div>
  );
}
