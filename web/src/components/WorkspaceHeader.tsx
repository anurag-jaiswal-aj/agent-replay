"use client";

import React from "react";
import { RefreshCw } from "lucide-react";
import type { AnalyticsSummary } from "@/lib/types";

export function WorkspaceHeader({
  geminiReady,
  analytics,
  cassetteCount,
  onRefresh,
}: {
  geminiReady: boolean;
  analytics: AnalyticsSummary | null;
  cassetteCount: number;
  onRefresh: () => void;
}) {
  return (
    <header className="sticky top-0 z-20 border-b border-zinc-800/80 bg-[#0a0a0b]/90 backdrop-blur">
      <div className="mx-auto flex h-12 max-w-[1600px] items-center justify-between gap-4 px-5">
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
          <span className="text-[13px] font-semibold tracking-[-0.01em] text-zinc-100">AgentReplay</span>
          <span className="font-mono text-[11px] text-zinc-500">4.1</span>
          <span className="mx-0.5 h-3.5 w-px bg-zinc-800" aria-hidden="true" />
          <span className="inline-flex shrink-0 items-center gap-1.5 text-[11px] text-zinc-400">
            <span className={`h-1.5 w-1.5 rounded-full ${geminiReady ? "bg-emerald-500" : "bg-amber-500"}`} />
            {geminiReady ? "gemini live" : "offline"}
          </span>
        </div>

        <div className="flex items-center gap-4">
          {analytics && (
            <div className="hidden items-center gap-3 font-mono text-[11px] text-zinc-500 tabular-nums lg:flex">
              <span>
                <span className="text-zinc-300">{analytics.total_traces}</span> {analytics.total_traces === 1 ? "trace" : "traces"}
              </span>
              <span>
                <span className="text-zinc-300">{analytics.forked_traces}</span> {analytics.forked_traces === 1 ? "fork" : "forks"}
              </span>
              <span>
                <span className="text-zinc-300">{analytics.cassette_count ?? cassetteCount}</span>{" "}
                {(analytics.cassette_count ?? cassetteCount) === 1 ? "cassette" : "cassettes"}
              </span>
              {analytics.error_traces > 0 && (
                <span>
                  <span className="text-red-400">{analytics.error_traces}</span> {analytics.error_traces === 1 ? "error" : "errors"}
                </span>
              )}
              <span>
                <span className="text-zinc-300">{analytics.total_tokens.toLocaleString()}</span> tok
              </span>
              {typeof analytics.estimated_total_usd === "number" && (
                <span>
                  est <span className="text-zinc-300">${analytics.estimated_total_usd.toFixed(4)}</span>
                </span>
              )}
              <span className="text-zinc-600">{analytics.engine}</span>
            </div>
          )}

          <button
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900/80 px-2.5 py-1 text-[11px] font-medium text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
          >
            <RefreshCw className="h-3 w-3" />
            Refresh
          </button>
        </div>
      </div>
    </header>
  );
}
