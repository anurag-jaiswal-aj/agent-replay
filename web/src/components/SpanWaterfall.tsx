"use client";

import React, { useMemo } from "react";
import { AlertTriangle, GitBranch } from "lucide-react";
import type { Span, SpanType } from "@/lib/types";
import { buildWaterfallRows } from "@/lib/waterfall";
import { formatDuration } from "@/lib/time";

const BAR_COLOR: Record<SpanType, string> = {
  agent: "bg-ink-subtle/60",
  llm: "bg-accent",
  tool: "bg-sky-500",
  mcp: "bg-warn",
  retrieval: "bg-indigo-500",
  state: "bg-ok",
};

const DOT_COLOR: Record<SpanType, string> = {
  agent: "bg-ink-muted",
  llm: "bg-accent",
  tool: "bg-sky-500",
  mcp: "bg-warn",
  retrieval: "bg-indigo-500",
  state: "bg-ok",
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
      <div className="flex h-full items-center justify-center bg-canvas text-xs text-ink-subtle">
        No spans recorded in this trace.
      </div>
    );
  }

  const ticks = [0, 0.25, 0.5, 0.75, 1];

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface">
      <div className="grid shrink-0 grid-cols-[minmax(220px,38%)_minmax(0,1fr)_92px] items-center gap-3 border-b border-line bg-subtle/60 px-4 py-2 text-[10px] font-medium uppercase tracking-wider text-ink-subtle">
        <span>Span</span>
        <div className="relative flex justify-between font-mono tabular-nums">
          {ticks.map((t) => (
            <span key={t}>{formatDuration(totalMs * t)}</span>
          ))}
        </div>
        <span className="text-right">Duration</span>
      </div>

      <div className="flex-1 divide-y divide-line/60 overflow-y-auto">
        {rows.map((row) => {
          const { span } = row;
          const active = span.id === selectedSpanId;
          const isErr = span.status === "error";
          const hasChaos = span.chaos_applied.length > 0;
          const isReplayed = Boolean(span.replayed_from_span_id && span.replayed_from_span_id !== "override");
          const barClass = isErr
            ? "bg-err"
            : hasChaos
              ? "bg-warn"
              : isReplayed
                ? "bg-accent-soft border border-dashed border-accent"
                : BAR_COLOR[span.span_type] || "bg-accent";

          return (
            <button
              key={span.id}
              onClick={() => onSelectSpan(span)}
              className={`grid w-full grid-cols-[minmax(220px,38%)_minmax(0,1fr)_92px] items-center gap-3 px-4 py-2.5 text-left transition ${
                active ? "bg-accent-soft" : "hover:bg-subtle/60"
              }`}
            >
              <div className="flex min-w-0 items-center gap-2" style={{ paddingLeft: `${row.depth * 14}px` }}>
                {row.depth > 0 && (
                  <span className="h-3 w-2 shrink-0 border-b border-l border-line-strong" aria-hidden="true" />
                )}
                <span className={`h-2 w-2 shrink-0 rounded-full ${isErr ? "bg-err" : DOT_COLOR[span.span_type]}`} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className={`truncate font-mono text-[12px] ${active ? "font-semibold text-accent" : "font-medium text-ink"}`}>
                      {span.name}
                    </span>
                    {isReplayed && <GitBranch className="h-2.5 w-2.5 shrink-0 text-accent" />}
                    {hasChaos && <AlertTriangle className="h-2.5 w-2.5 shrink-0 text-warn" />}
                  </div>
                  <div className="flex items-center gap-1.5 font-mono text-[10px] text-ink-subtle tabular-nums">
                    <span>{span.span_type}</span>
                    {span.tokens_in + span.tokens_out > 0 && <span>· {span.tokens_in + span.tokens_out}t</span>}
                    {span.model && <span className="truncate">· {span.model}</span>}
                  </div>
                </div>
              </div>

              <div className="relative h-5 overflow-hidden rounded bg-subtle">
                {[25, 50, 75].map((pct) => (
                  <span
                    key={pct}
                    className="pointer-events-none absolute inset-y-0 w-px bg-line"
                    style={{ left: `${pct}%` }}
                  />
                ))}
                <div
                  className={`absolute top-1.5 h-2 rounded-xs ${barClass}`}
                  style={{ left: `${row.startPct}%`, width: `${row.widthPct}%` }}
                  title={`${span.name}: ${formatDuration(row.durationMs)} (${row.pctOfTotal.toFixed(1)}%)`}
                />
              </div>

              <div className="text-right font-mono tabular-nums">
                <div className={`text-[11.5px] ${row.isBottleneck ? "font-semibold text-warn" : "text-ink"}`}>
                  {formatDuration(row.durationMs)}
                </div>
                <div className="text-[10px] text-ink-subtle">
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
