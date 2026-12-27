"use client";

import React, { useEffect, useState } from "react";
import { Archive, GitFork, ShieldAlert } from "lucide-react";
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
      <div className="flex h-[520px] min-w-0 flex-col items-center justify-center rounded-lg border border-zinc-800/90 bg-[#111113] p-6 text-center text-xs text-zinc-500">
        Select a span node to inspect I/O, edit output, inject chaos, or fork.
      </div>
    );
  }

  return (
    <div className="flex h-[520px] min-w-0 flex-col overflow-hidden rounded-lg border border-zinc-800/90 bg-[#111113]">
      <div className="space-y-2 border-b border-zinc-800/80 px-3.5 py-2.5">
        <div className="min-w-0">
          <div className="truncate font-mono text-[13px] font-medium text-zinc-100">{span.name}</div>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-zinc-500">
            <span>{span.id}</span>
            <span>·</span>
            <span>{span.span_type}</span>
            <span>·</span>
            <span>{span.args_hash.slice(0, 8)}</span>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            onClick={onExportCassette}
            disabled={busy}
            title="Export trace cassette JSON"
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-50"
          >
            <Archive className="h-3 w-3" /> Save cassette
          </button>
          <button
            onClick={onGenerateRedteam}
            disabled={busy}
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-amber-500/40 hover:bg-amber-500/10 hover:text-amber-300 disabled:opacity-50"
          >
            <ShieldAlert className="h-3 w-3" /> Red-team
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-3.5 text-xs">
        <div className="grid grid-cols-3 gap-2 font-mono tabular-nums">
          <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2">
            <div className="font-sans text-[10px] text-zinc-500">Latency</div>
            <div className="mt-0.5 text-xs text-zinc-200">{span.latency_ms.toFixed(1)} ms</div>
          </div>
          <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2">
            <div className="font-sans text-[10px] text-zinc-500">Tokens</div>
            <div className="mt-0.5 text-xs text-zinc-200">{span.tokens_in + span.tokens_out}</div>
          </div>
          <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2">
            <div className="font-sans text-[10px] text-zinc-500">Mode</div>
            <div className={`mt-0.5 text-xs ${span.replayed_from_span_id ? "text-sky-400" : "text-zinc-200"}`}>
              {span.replayed_from_span_id ? "replayed" : "live"}
            </div>
          </div>
        </div>

        {span.error && (
          <div className="break-words rounded-md border border-red-500/30 bg-red-500/10 p-2 font-mono text-[11px] text-red-300">
            {span.error}
          </div>
        )}

        <div>
          <div className="mb-1 text-[11px] font-medium text-zinc-400">Input (scrubbed)</div>
          <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2 text-[10px] text-zinc-300">
            {JSON.stringify(span.input_data ?? null, null, 2)}
          </pre>
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-zinc-400">Output override</span>
            <span className="font-mono text-[10px] text-zinc-600">JSON</span>
          </div>
          <textarea
            value={overrideJson}
            onChange={(e) => setOverrideJson(e.target.value)}
            rows={4}
            className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] p-2 font-mono text-[10px] text-zinc-200 focus:border-zinc-600 focus:outline-none"
          />
        </div>

        {redteamSuggestions.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-[11px] font-medium text-zinc-400">
              Suggested faults ({redteamSuggestions.length})
            </div>
            {[...redteamSuggestions]
              .sort((a, b) => Number(b.title.includes("[Gemini Red-Team]")) - Number(a.title.includes("[Gemini Red-Team]")))
              .map((rt, i) => {
                const isGemini = rt.title.includes("[Gemini Red-Team]");
                return (
                  <div
                    key={i}
                    className={`rounded-md border p-2 ${
                      isGemini
                        ? "border-amber-500/30 bg-amber-500/[0.04]"
                        : "border-zinc-800/80 bg-[#0c0c0e]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className={`text-[11px] font-medium ${isGemini ? "text-amber-300" : "text-zinc-200"}`}>
                        {rt.title}
                      </span>
                      <button
                        onClick={() => setFault(rt.rule.fault)}
                        className="shrink-0 rounded border border-zinc-700 bg-zinc-900 px-1.5 py-0.5 text-[10px] text-zinc-200 hover:bg-zinc-800"
                      >
                        Use
                      </button>
                    </div>
                    <p className="mt-1 text-[11px] leading-snug text-zinc-500">{rt.rationale}</p>
                  </div>
                );
              })}
          </div>
        )}
      </div>

      <div className="shrink-0 space-y-2 border-t border-zinc-800/80 bg-[#0e0e10] px-3.5 py-3">
        <div className="text-[11px] font-medium text-zinc-400">Fork &amp; chaos</div>
        <select
          value={fault}
          onChange={(e) => setFault(e.target.value)}
          className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 text-xs text-zinc-200 focus:border-zinc-600 focus:outline-none"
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
          placeholder="Fork tag"
          className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 font-mono text-xs text-zinc-200 focus:border-zinc-600 focus:outline-none"
        />
        <button
          onClick={() => onFork({ fault, overrideJson, versionTag })}
          disabled={busy}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white disabled:opacity-40"
        >
          <GitFork className="h-3.5 w-3.5" />
          {busy ? "Forking…" : "Fork from span"}
        </button>
      </div>
    </div>
  );
}
