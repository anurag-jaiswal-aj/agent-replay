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
    <aside className="flex max-h-[calc(100vh-80px)] flex-col overflow-hidden rounded-lg border border-zinc-800/90 bg-[#111113]">
      <div className="space-y-2 border-b border-zinc-800/80 p-2.5">
        <input
          value={filter}
          onChange={(e) => onChangeFilter(e.target.value)}
          placeholder="Filter traces…"
          className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-600 focus:outline-none"
        />
        <div className="flex flex-nowrap gap-1 overflow-x-auto">
          {(["all", "live-agent", "ok", "error", "fork", "chaos"] as FilterChip[]).map((c) => (
            <button
              key={c}
              onClick={() => onChangeChip(c)}
              className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium transition ${
                chip === c
                  ? "bg-zinc-100 text-zinc-950"
                  : "text-zinc-400 hover:bg-zinc-800/70 hover:text-zinc-200"
              }`}
            >
              {c === "live-agent" ? "AI" : c === "ok" ? "OK" : c.charAt(0).toUpperCase() + c.slice(1)}
            </button>
          ))}
        </div>
      </div>

      <div className="flex-1 divide-y divide-zinc-800/50 overflow-y-auto">
        {loading ? (
          <div className="space-y-1.5 p-2.5">
            {[0, 1, 2, 3, 4].map((i) => (
              <div key={i} className="h-12 animate-pulse rounded-md bg-zinc-900" />
            ))}
          </div>
        ) : filteredTraces.length === 0 ? (
          <div className="p-6 text-center text-xs text-zinc-500">No matching traces.</div>
        ) : (
          filteredTraces.map((tr) => {
            const active = tr.id === selectedTraceId;
            return (
              <button
                key={tr.id}
                onClick={() => onSelectTrace(tr.id)}
                className={`relative w-full px-3 py-2.5 text-left transition ${
                  active ? "bg-zinc-800/60" : "hover:bg-zinc-900/70"
                }`}
              >
                {active && <span className="absolute inset-y-0 left-0 w-0.5 bg-zinc-200" />}
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={`truncate font-mono text-[12px] font-medium ${
                      tr.parent_trace_id ? "pl-2 text-zinc-300" : "text-zinc-100"
                    }`}
                  >
                    {tr.parent_trace_id ? "↳ " : ""}
                    {tr.version_tag}
                  </span>
                  <span
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                      tr.status === "ok"
                        ? "bg-emerald-500"
                        : tr.status === "error"
                          ? "bg-red-500"
                          : "bg-amber-500"
                    }`}
                  />
                </div>
                <div className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-zinc-500 tabular-nums">
                  <span>{tr.id}</span>
                  <span>·</span>
                  <span>{tr.span_count}sp</span>
                  <span>·</span>
                  <span>{tr.total_tokens_in + tr.total_tokens_out}t</span>
                </div>
                {tr.tags.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {tr.tags.map((tg) => (
                      <span
                        key={tg}
                        className={`rounded px-1.5 py-px font-mono text-[9px] ${
                          tg === "chaos"
                            ? "bg-amber-500/10 text-amber-400"
                            : tg === "live-agent"
                              ? "bg-emerald-500/10 text-emerald-400/90"
                              : "bg-zinc-800/80 text-zinc-400"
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
