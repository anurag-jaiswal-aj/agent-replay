"use client";

import React from "react";
import { GitFork, RefreshCw } from "lucide-react";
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
    <header className="sticky top-0 z-20 border-b border-[#1c2333] bg-[#0b0e15]/95 backdrop-blur">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-5 py-3">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-cyan-500/40 bg-cyan-500/15 text-cyan-300">
            <GitFork className="h-4 w-4" />
          </div>
          <div>
            <h1 className="flex flex-wrap items-center gap-1.5 text-sm font-bold tracking-tight text-white">
              <span>AgentReplay</span>
              <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 font-mono text-[10px] text-cyan-300">v4.1</span>
              <span
                className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-medium ${
                  geminiReady
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${geminiReady ? "bg-emerald-400" : "bg-amber-400"}`} />
                {geminiReady ? "gemini live" : "gemini offline $0"}
              </span>
            </h1>
            <p className="text-[11px] text-slate-400">Live Gemini Agent · Prompt Arena · Time-Travel Debugger · Crash-Test Lab</p>
          </div>
        </div>

        {analytics && (
          <div className="hidden flex-wrap items-center gap-2 font-mono text-[11px] xl:flex">
            <Pill label="traces" value={String(analytics.total_traces)} />
            <Pill label="forks" value={String(analytics.forked_traces)} color="text-cyan-300" />
            <Pill label="cassettes" value={String(analytics.cassette_count ?? cassetteCount)} color="text-violet-300" />
            <Pill label="errors" value={String(analytics.error_traces)} color={analytics.error_traces ? "text-red-300" : "text-slate-200"} />
            <Pill label="tokens" value={String(analytics.total_tokens)} />
            {typeof analytics.estimated_total_usd === "number" && (
              <Pill label="est" value={`$${analytics.estimated_total_usd.toFixed(4)}`} color="text-amber-200" />
            )}
            <Pill label="engine" value={analytics.engine} color="text-emerald-300" />
          </div>
        )}

        <button
          onClick={onRefresh}
          className="inline-flex items-center gap-1 rounded-lg border border-[#283146] bg-[#131823] px-2.5 py-1.5 text-xs text-slate-200 hover:bg-[#1c2333]"
        >
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>
    </header>
  );
}

function Pill({ label, value, color = "text-slate-100" }: { label: string; value: string; color?: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-md border border-[#1f2636] bg-[#111622] px-2 py-1">
      <span className="text-slate-500">{label}</span>
      <span className={color}>{value}</span>
    </span>
  );
}
