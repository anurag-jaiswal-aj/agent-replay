"use client";

import React from "react";
import type { Trace } from "@/lib/types";
import { formatDuration, formatRelativeTime } from "@/lib/time";

export type FilterChip = "all" | "live-agent" | "ok" | "error" | "fork" | "chaos";

export function filterTracesList(traces: Trace[], chip: FilterChip, filter: string): Trace[] {
  return traces.filter((t) => {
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
      t.input_summary.toLowerCase().includes(q) ||
      t.tags.some((tg) => tg.toLowerCase().includes(q))
    );
  });
}

export function TraceSidebar({
  traces,
  loading,
  selectedTraceId,
  filter,
  chip,
  inputRef,
  onChangeFilter,
  onChangeChip,
  onSelectTrace,
}: {
  traces: Trace[];
  loading: boolean;
  selectedTraceId: string;
  filter: string;
  chip: FilterChip;
  inputRef?: React.RefObject<HTMLInputElement | null>;
  onChangeFilter: (v: string) => void;
  onChangeChip: (c: FilterChip) => void;
  onSelectTrace: (id: string) => void;
}) {
  const filteredTraces = filterTracesList(traces, chip, filter);

  return (
    <aside className="flex h-full min-h-0 flex-col border-r border-zinc-800/90 bg-[#0d0d0f]">
      <div className="shrink-0 space-y-2 border-b border-zinc-800/80 p-2.5">
        <div className="relative">
          <input
            ref={inputRef}
            value={filter}
            onChange={(e) => onChangeFilter(e.target.value)}
            placeholder="Filter traces…"
            className="w-full rounded-md border border-zinc-800 bg-[#09090b] py-1.5 pl-2.5 pr-7 text-[11px] text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-600 focus:outline-none"
          />
          <kbd className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 rounded border border-zinc-800 bg-zinc-900 px-1 font-mono text-[9px] text-zinc-500">
            /
          </kbd>
        </div>
        <div className="flex flex-nowrap gap-1 overflow-x-auto">
          {(["all", "live-agent", "ok", "error", "fork", "chaos"] as FilterChip[]).map((c) => (
            <button
              key={c}
              onClick={() => onChangeChip(c)}
              className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium transition ${
                chip === c
                  ? "bg-zinc-100 text-zinc-950"
                  : "text-zinc-500 hover:bg-zinc-800/70 hover:text-zinc-200"
              }`}
            >
              {c === "live-agent" ? "AI" : c === "ok" ? "OK" : c.charAt(0).toUpperCase() + c.slice(1)}
            </button>
          ))}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto divide-y divide-zinc-800/40">
        {loading ? (
          <div className="space-y-1.5 p-2.5">
            {[0, 1, 2, 3, 4, 5].map((i) => (
              <div key={i} className="h-12 animate-pulse rounded bg-zinc-900/70" />
            ))}
          </div>
        ) : filteredTraces.length === 0 ? (
          <div className="px-4 py-10 text-center text-[11px] text-zinc-500">No matching traces.</div>
        ) : (
          filteredTraces.map((tr) => {
            const active = tr.id === selectedTraceId;
            const isFork = Boolean(tr.parent_trace_id);
            const hasChaos = tr.tags.includes("chaos");
            return (
              <button
                key={tr.id}
                onClick={() => onSelectTrace(tr.id)}
                className={`group relative w-full px-3 py-2 text-left transition ${
                  active ? "bg-zinc-800/65" : "hover:bg-zinc-900/70"
                }`}
              >
                {active && <span className="absolute inset-y-0 left-0 w-[2px] bg-zinc-100" />}
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    {isFork && <span className="h-2.5 w-2 shrink-0 border-b border-l border-zinc-700" aria-hidden="true" />}
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                        tr.status === "ok"
                          ? "bg-emerald-500"
                          : tr.status === "error"
                            ? "bg-red-500"
                            : "bg-amber-500"
                      }`}
                    />
                    <span className={`truncate font-mono text-[11.5px] font-medium ${active ? "text-zinc-50" : isFork ? "text-zinc-300" : "text-zinc-200"}`}>
                      {tr.version_tag}
                    </span>
                  </div>
                  <span className="shrink-0 font-mono text-[10px] text-zinc-500 tabular-nums">
                    {formatDuration(tr.total_latency_ms)}
                  </span>
                </div>
                <div className="mt-1 flex items-center justify-between gap-2 font-mono text-[10px] text-zinc-500 tabular-nums">
                  <span className="truncate">
                    {tr.id} · {tr.span_count}sp · {tr.total_tokens_in + tr.total_tokens_out}t
                  </span>
                  <span className="flex shrink-0 items-center gap-1.5">
                    {hasChaos && <span className="rounded bg-amber-500/10 px-1 py-px text-[9px] text-amber-400">chaos</span>}
                    <span className="text-zinc-600">{formatRelativeTime(tr.created_at)}</span>
                  </span>
                </div>
              </button>
            );
          })
        )}
      </div>

      <div className="flex shrink-0 items-center justify-between border-t border-zinc-800/80 px-3 py-1.5 font-mono text-[10px] text-zinc-600 tabular-nums">
        <span>{filteredTraces.length} shown</span>
        <span>j / k step</span>
      </div>
    </aside>
  );
}
