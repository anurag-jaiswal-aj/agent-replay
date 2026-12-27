"use client";

import React from "react";
import { RefreshCw, Search } from "lucide-react";
import type { AnalyticsSummary } from "@/lib/types";

export function WorkspaceHeader({
  geminiReady,
  analytics,
  cassetteCount,
  onRefresh,
  onOpenCommand,
}: {
  geminiReady: boolean;
  analytics: AnalyticsSummary | null;
  cassetteCount: number;
  onRefresh: () => void;
  onOpenCommand: () => void;
}) {
  return (
    <header className="flex h-11 shrink-0 items-center justify-between gap-4 border-b border-zinc-800/90 bg-[#0d0d0f] px-4">
      <div className="flex min-w-0 items-center gap-2.5">
        <svg
          viewBox="0 0 16 16"
          className="h-4 w-4 shrink-0 text-zinc-100"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <circle cx="4" cy="4" r="1.75" />
          <circle cx="12" cy="4" r="1.75" />
          <circle cx="8" cy="12" r="1.75" />
          <path d="M4 5.75v1.5A2.75 2.75 0 0 0 6.75 10h2.5A2.75 2.75 0 0 0 12 7.25v-1.5" />
        </svg>
        <span className="text-[13px] font-semibold tracking-[-0.015em] text-zinc-100">AgentReplay</span>
        <span className="font-mono text-[10px] text-zinc-500">4.1</span>
        <span className="h-3.5 w-px bg-zinc-800" aria-hidden="true" />
        <span className="inline-flex shrink-0 items-center gap-1.5 text-[11px] text-zinc-400">
          <span className={`h-1.5 w-1.5 rounded-full ${geminiReady ? "bg-emerald-500" : "bg-amber-500"}`} />
          {geminiReady ? "gemini live" : "offline"}
        </span>
      </div>

      {/* Centered Command Palette Trigger */}
      <button
        onClick={onOpenCommand}
        className="hidden h-7 w-full max-w-[300px] items-center justify-between gap-2 rounded-md border border-zinc-800 bg-[#0a0a0b] px-2.5 text-[11px] text-zinc-500 transition hover:border-zinc-700 hover:text-zinc-300 md:flex"
      >
        <span className="inline-flex items-center gap-1.5">
          <Search className="h-3 w-3" />
          Search traces, views, actions…
        </span>
        <kbd className="rounded border border-zinc-800 bg-zinc-900 px-1 py-px font-mono text-[9px] text-zinc-400">
          ⌘K
        </kbd>
      </button>

      <div className="flex shrink-0 items-center gap-3.5">
        {analytics && (
          <div className="hidden items-center gap-3 font-mono text-[10px] text-zinc-500 tabular-nums xl:flex">
            <span>
              <span className="text-zinc-300">{analytics.total_traces}</span>{" "}
              {analytics.total_traces === 1 ? "trace" : "traces"}
            </span>
            <span>
              <span className="text-zinc-300">{analytics.forked_traces}</span>{" "}
              {analytics.forked_traces === 1 ? "fork" : "forks"}
            </span>
            <span>
              <span className="text-zinc-300">{analytics.cassette_count ?? cassetteCount}</span>{" "}
              {(analytics.cassette_count ?? cassetteCount) === 1 ? "cassette" : "cassettes"}
            </span>
            {analytics.error_traces > 0 && (
              <span>
                <span className="text-red-400">{analytics.error_traces}</span>{" "}
                {analytics.error_traces === 1 ? "error" : "errors"}
              </span>
            )}
            <span>
              <span className="text-zinc-300">{analytics.total_tokens.toLocaleString()}</span> tok
            </span>
            {typeof analytics.estimated_total_usd === "number" && (
              <span>
                <span className="text-zinc-300">${analytics.estimated_total_usd.toFixed(4)}</span>
              </span>
            )}
            <span className="text-zinc-600">{analytics.engine}</span>
          </div>
        )}

        <button
          onClick={onOpenCommand}
          title="Command palette (⌘K)"
          className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-zinc-800 bg-zinc-900/70 text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-100 md:hidden"
        >
          <Search className="h-3.5 w-3.5" />
        </button>

        <button
          onClick={onRefresh}
          title="Refresh data"
          className="inline-flex h-7 items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900/70 px-2 text-[11px] font-medium text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
        >
          <RefreshCw className="h-3 w-3" />
          <span className="hidden sm:inline">Sync</span>
        </button>
      </div>
    </header>
  );
}
