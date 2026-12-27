"use client";

import React from "react";
import type { Trace } from "@/lib/types";

export type FilterChip = "all" | "live-agent" | "ok" | "error" | "fork" | "chaos";

export function TraceSidebar({
  traces,
  loading,
  selectedTraceId,
  filter,
  chip,
  onChangeFilter,
  onChangeChip,
  onSelectTrace,
}: {
  traces: Trace[];
  loading: boolean;
  selectedTraceId: string;
  filter: string;
  chip: FilterChip;
  onChangeFilter: (v: string) => void;
  onChangeChip: (c: FilterChip) => void;
  onSelectTrace: (id: string) => void;
}) {
  const filteredTraces = traces.filter((t) => {
    if (chip === "live-agent" && !t.tags.includes("live-agent")) return false;
    if (chip === "ok" && t.status !== "ok") return false;
    if (chip === "error" && t.status !== "error") return false;
    if (chip === "fork" && !t.parent_trace_id) return false;
    if (chip === "chaos" && !t.tags.includes("chaos")) return false;
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    return (
      t.id.toLowerCase().includes(q) ||
      t.version_tag.toLowerCase().includes(q) ||
      t.agent_name.toLowerCase().includes(q) ||
      t.tags.some((tg) => tg.toLowerCase().includes(q))
    );
  });

  return (
    <aside className="flex max-h-[calc(100vh-96px)] flex-col overflow-hidden rounded-xl border border-[#1f2636] bg-[#0d1119]">
      <div className="space-y-2 border-b border-[#1f2636] p-3">
        <input
          value={filter}
          onChange={(e) => onChangeFilter(e.target.value)}
          placeholder="Filter traces..."
          className="w-full rounded-lg border border-[#252f44] bg-[#090c12] px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
        />
        <div className="flex flex-nowrap gap-1 overflow-x-auto">
          {(["all", "live-agent", "ok", "error", "fork", "chaos"] as FilterChip[]).map((c) => (
            <button
              key={c}
              onClick={() => onChangeChip(c)}
              className={`shrink-0 rounded-md px-1.5 py-0.5 text-[9.5px] font-medium uppercase transition ${
                chip === c
                  ? "border border-cyan-500/40 bg-cyan-500/20 text-cyan-200"
                  : "border border-transparent bg-[#141a26] text-slate-400 hover:text-slate-200"
              }`}
            >
              {c === "live-agent" ? "ai" : c}
            </button>
          ))}
        </div>
      </div>

      <div className="flex-1 divide-y divide-[#181e2c] overflow-y-auto">
        {loading ? (
          <div className="space-y-2 p-3">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="h-14 animate-pulse rounded-lg bg-[#141a26]" />
            ))}
          </div>
        ) : filteredTraces.length === 0 ? (
          <div className="p-4 text-center text-xs text-slate-500">No traces match filter.</div>
        ) : (
          filteredTraces.map((tr) => {
            const active = tr.id === selectedTraceId;
            return (
              <button
                key={tr.id}
                onClick={() => onSelectTrace(tr.id)}
                className={`w-full px-3 py-2.5 text-left transition ${active ? "bg-cyan-500/10" : "hover:bg-[#131926]"}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className={`truncate font-mono text-xs font-semibold ${tr.parent_trace_id ? "pl-2 text-cyan-200" : "text-white"}`}>
                    {tr.parent_trace_id ? "↳ " : ""}
                    {tr.version_tag}
                  </span>
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${
                      tr.status === "ok" ? "bg-emerald-400" : tr.status === "error" ? "bg-red-400" : "bg-amber-400"
                    }`}
                  />
                </div>
                <div className="mt-0.5 flex items-center gap-2 font-mono text-[10px] text-slate-500">
                  <span>{tr.id}</span>
                  <span>· {tr.span_count}sp</span>
                  <span>· {tr.total_tokens_in + tr.total_tokens_out}t</span>
                </div>
                {tr.tags.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {tr.tags.map((tg) => (
                      <span
                        key={tg}
                        className={`rounded px-1.5 py-0.5 text-[9px] font-medium ${
                          tg === "live-agent"
                            ? "bg-emerald-500/20 text-emerald-200"
                            : tg === "arena"
                              ? "bg-violet-500/25 text-violet-200"
                              : tg === "chaos"
                                ? "bg-orange-500/20 text-orange-300"
                                : tg === "baseline"
                                  ? "bg-sky-500/15 text-sky-300"
                                  : "bg-slate-700/50 text-slate-300"
                        }`}
                      >
                        {tg}
                      </span>
                    ))}
                  </div>
                )}
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
}
