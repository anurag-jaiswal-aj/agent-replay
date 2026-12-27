"use client";

import React, { useMemo } from "react";
import { AlertTriangle, GitBranch } from "lucide-react";
import type { Span, SpanType } from "@/lib/types";
import { buildWaterfallRows } from "@/lib/waterfall";
import { formatDuration } from "@/lib/time";

const BAR_COLOR: Record<SpanType, string> = {
  agent: "bg-zinc-500/70",
  llm: "bg-emerald-500/80",
  tool: "bg-sky-500/80",
  mcp: "bg-amber-500/80",
  retrieval: "bg-zinc-400/70",
  state: "bg-rose-400/75",
};

const DOT_COLOR: Record<SpanType, string> = {
  agent: "bg-zinc-300",
  llm: "bg-emerald-400",
  tool: "bg-sky-400",
  mcp: "bg-amber-400",
  retrieval: "bg-zinc-400",
  state: "bg-rose-400",
};

export function SpanWaterfall({
  spans,
  selectedSpanId,
  onSelectSpan,
}: {
  spans: Span[];
  selectedSpanId: string | null;
  onSelectSpan: (span: Span) => void;
}) {
  const { rows, totalMs } = useMemo(() => buildWaterfallRows(spans), [spans]);

  if (spans.length === 0) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-zinc-500">
        No spans recorded in this trace.
      </div>
    );
  }

  const ticks = [0, 0.25, 0.5, 0.75, 1];

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#0c0c0e]">
      {/* Timeline scale header */}
      <div className="grid shrink-0 grid-cols-[minmax(220px,38%)_minmax(0,1fr)_88px] items-center gap-3 border-b border-zinc-800/80 bg-[#0f0f12] px-4 py-2 text-[10px] font-medium uppercase tracking-wider text-zinc-500">
        <span>Span</span>
        <div className="relative flex justify-between font-mono tabular-nums">
          {ticks.map((t) => (
            <span key={t}>{formatDuration(totalMs * t)}</span>
          ))}
        </div>
        <span className="text-right">Duration</span>
      </div>

      {/* Rows */}
      <div className="flex-1 divide-y divide-zinc-800/40 overflow-y-auto">
        {rows.map((row) => {
          const { span } = row;
          const active = span.id === selectedSpanId;
          const isErr = span.status === "error";
          const hasChaos = span.chaos_applied.length > 0;
          const isReplayed = Boolean(span.replayed_from_span_id && span.replayed_from_span_id !== "override");
          const barClass = isErr
            ? "bg-red-500/85"
            : hasChaos
              ? "bg-amber-500/85"
              : isReplayed
                ? "bg-sky-500/50 border border-dashed border-sky-400"
                : BAR_COLOR[span.span_type] || "bg-zinc-500";

          return (
            <button
              key={span.id}
              onClick={() => onSelectSpan(span)}
              className={`grid w-full grid-cols-[minmax(220px,38%)_minmax(0,1fr)_88px] items-center gap-3 px-4 py-2.5 text-left transition ${
                active ? "bg-zinc-800/60" : "hover:bg-zinc-900/50"
              }`}
            >
              <div className="flex min-w-0 items-center gap-2" style={{ paddingLeft: `${row.depth * 14}px` }}>
                {row.depth > 0 && (
                  <span className="h-3 w-2 shrink-0 border-b border-l border-zinc-700/80" aria-hidden="true" />
                )}
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${isErr ? "bg-red-400" : DOT_COLOR[span.span_type]}`} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className={`truncate font-mono text-[12px] ${active ? "font-medium text-zinc-50" : "text-zinc-200"}`}>
                      {span.name}
                    </span>
                    {isReplayed && <GitBranch className="h-2.5 w-2.5 shrink-0 text-sky-400" />}
                    {hasChaos && <AlertTriangle className="h-2.5 w-2.5 shrink-0 text-amber-400" />}
                  </div>
                  <div className="flex items-center gap-1.5 font-mono text-[10px] text-zinc-500 tabular-nums">
                    <span>{span.span_type}</span>
                    {span.tokens_in + span.tokens_out > 0 && <span>· {span.tokens_in + span.tokens_out}t</span>}
                    {span.model && <span className="truncate text-zinc-600">· {span.model}</span>}
                  </div>
                </div>
              </div>

              <div className="relative h-5 rounded bg-zinc-900/70">
                {/* Vertical guide ticks */}
                {[25, 50, 75].map((pct) => (
                  <span
                    key={pct}
                    className="pointer-events-none absolute inset-y-0 w-px bg-zinc-800/70"
                    style={{ left: `${pct}%` }}
                  />
                ))}
                <div
                  className={`absolute top-1.5 h-2 rounded-sm ${barClass}`}
                  style={{ left: `${row.startPct}%`, width: `${row.widthPct}%` }}
                  title={`${span.name}: ${formatDuration(row.durationMs)} (${row.pctOfTotal.toFixed(1)}%)`}
                />
              </div>

              <div className="text-right font-mono tabular-nums">
                <div className={`text-[11px] ${row.isBottleneck ? "font-semibold text-amber-300" : "text-zinc-300"}`}>
                  {formatDuration(row.durationMs)}
                </div>
                <div className="text-[10px] text-zinc-600">
                  {row.pctOfTotal.toFixed(0)}%{row.isBottleneck ? " slow" : ""}
                </div>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
