"use client";

import React, { useEffect, useState } from "react";
import { Archive, Flame, GitFork, ShieldAlert } from "lucide-react";
import type { RedTeamSuggestion, Span } from "@/lib/types";

const CHAOS_OPTIONS = [
  { value: "", label: "None (clean output override)" },
  { value: "http_500", label: "http_500 — Upstream 500 error" },
  { value: "timeout", label: "timeout — Latency timeout (1200ms)" },
  { value: "prompt_injection_append", label: "prompt_injection_append — Indirect injection" },
  { value: "schema_field_rename", label: "schema_field_rename — JSON key drift" },
  { value: "truncate_json", label: "truncate_json — Mid-stream cutoff" },
  { value: "stale_data", label: "stale_data — Deprecated 420d doc" },
];

export function SpanInspector({
  span,
  redteamSuggestions,
  busy,
  onFork,
  onGenerateRedteam,
  onExportCassette,
}: {
  span: Span | null;
  redteamSuggestions: RedTeamSuggestion[];
  busy: boolean;
  onFork: (opts: { fault: string; overrideJson: string; versionTag: string }) => void;
  onGenerateRedteam: () => void;
  onExportCassette: () => void;
}) {
  const [fault, setFault] = useState("");
  const [overrideJson, setOverrideJson] = useState("");
  const [versionTag, setVersionTag] = useState("ui-fork");

  useEffect(() => {
    if (span) {
      setOverrideJson(JSON.stringify(span.output_data ?? null, null, 2));
      setFault("");
      setVersionTag(`fork-${span.name}`);
    }
  }, [span?.id]);

  if (!span) {
    return (
      <div className="flex h-[520px] min-w-0 flex-col items-center justify-center rounded-xl border border-[#1f2636] bg-[#0d1119] p-6 text-center text-sm text-slate-400">
        Select any span node in the DAG to inspect scrubbed I/O, edit outputs, inject chaos, or time-travel fork.
      </div>
    );
  }

  return (
    <div className="flex h-[520px] min-w-0 flex-col overflow-hidden rounded-xl border border-[#1f2636] bg-[#0d1119]">
      <div className="space-y-2 border-b border-[#1f2636] px-4 py-2.5">
        <div className="min-w-0">
          <div className="truncate font-mono text-sm font-semibold text-white">{span.name}</div>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-slate-400">
            <span>{span.id}</span>
            <span>·</span>
            <span>{span.span_type}</span>
            <span>·</span>
            <span>hash:{span.args_hash.slice(0, 8)}</span>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            onClick={onExportCassette}
            disabled={busy}
            title="Export trace cassette JSON"
            className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-[#2a3347] bg-[#141a26] px-2.5 py-1 text-[11px] text-slate-200 hover:bg-[#1d2536] disabled:opacity-50"
          >
            <Archive className="h-3 w-3" /> Save Cassette
          </button>
          <button
            onClick={onGenerateRedteam}
            disabled={busy}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-orange-500/40 bg-orange-500/15 px-2.5 py-1 text-[11px] text-orange-200 hover:bg-orange-500/25 disabled:opacity-50"
          >
            <ShieldAlert className="h-3 w-3" /> Red-Team
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-3.5 text-xs">
        <div className="grid grid-cols-3 gap-2">
          <div className="rounded-lg border border-[#1f2636] bg-[#111622] p-2">
            <div className="text-[10px] uppercase text-slate-400">Latency</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-slate-100">{span.latency_ms.toFixed(1)} ms</div>
          </div>
          <div className="rounded-lg border border-[#1f2636] bg-[#111622] p-2">
            <div className="text-[10px] uppercase text-slate-400">Tokens</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-slate-100">{span.tokens_in + span.tokens_out}</div>
          </div>
          <div className="rounded-lg border border-[#1f2636] bg-[#111622] p-2">
            <div className="text-[10px] uppercase text-slate-400">Mode</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-cyan-300">
              {span.replayed_from_span_id ? "replayed" : "live"}
            </div>
          </div>
        </div>

        {span.error && (
          <div className="break-words rounded-lg border border-red-500/40 bg-red-500/10 p-2 font-mono text-[11px] text-red-200">
            {span.error}
          </div>
        )}

        <div>
          <div className="mb-1 text-[11px] font-medium text-slate-300">Input (Secrets Scrubbed)</div>
          <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded-lg border border-[#1f2636] bg-[#080a0f] p-2 text-[10px] text-slate-300">
            {JSON.stringify(span.input_data ?? null, null, 2)}
          </pre>
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-slate-300">Output Override JSON</span>
            <span className="text-[10px] text-slate-500">Upstream = 0 API cost</span>
          </div>
          <textarea
            value={overrideJson}
            onChange={(e) => setOverrideJson(e.target.value)}
            rows={4}
            className="w-full rounded-lg border border-[#252f44] bg-[#080a0f] p-2 font-mono text-[10px] text-emerald-200 focus:border-cyan-400 focus:outline-none"
          />
        </div>

        {redteamSuggestions.length > 0 && (
          <div className="space-y-2">
            <div className="text-[11px] font-semibold text-orange-300">
              Suggested Red-Team Faults ({redteamSuggestions.length})
            </div>
            {[...redteamSuggestions]
              .sort((a, b) => Number(b.title.includes("[Gemini Red-Team]")) - Number(a.title.includes("[Gemini Red-Team]")))
              .map((rt, i) => {
                const isGemini = rt.title.includes("[Gemini Red-Team]");
                return (
                  <div
                    key={i}
                    className={`rounded-lg border p-2.5 ${
                      isGemini
                        ? "border-violet-500/40 bg-violet-500/10"
                        : "border-orange-500/25 bg-orange-500/5"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className={`font-medium ${isGemini ? "text-violet-200" : "text-orange-200"}`}>
                        {rt.title}
                      </span>
                      <button
                        onClick={() => setFault(rt.rule.fault)}
                        className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
                          isGemini
                            ? "bg-violet-500/25 text-violet-100 hover:bg-violet-500/35"
                            : "bg-orange-500/20 text-orange-200 hover:bg-orange-500/30"
                        }`}
                      >
                        Use
                      </button>
                    </div>
                    <p className="mt-1 text-[11px] text-slate-400">{rt.rationale}</p>
                  </div>
                );
              })}
          </div>
        )}
      </div>

      <div className="shrink-0 space-y-2 border-t border-[#1f2636] bg-[#111622] px-3.5 py-3">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold text-cyan-200">
          <Flame className="h-3.5 w-3.5 text-orange-400" />
          Time-Travel Fork &amp; Chaos Injector
        </div>
        <select
          value={fault}
          onChange={(e) => setFault(e.target.value)}
          className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
        >
          {CHAOS_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <input
          value={versionTag}
          onChange={(e) => setVersionTag(e.target.value)}
          placeholder="Fork version tag"
          className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
        />
        <button
          onClick={() => onFork({ fault, overrideJson, versionTag })}
          disabled={busy}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-500 px-3 py-2 text-xs font-semibold text-slate-950 transition hover:bg-cyan-400 disabled:opacity-50"
        >
          <GitFork className="h-3.5 w-3.5" />
          {busy ? "Forking..." : "Fork Trace from This Span"}
        </button>
      </div>
    </div>
  );
}
