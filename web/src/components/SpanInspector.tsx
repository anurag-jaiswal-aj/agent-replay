"use client";

import React, { useEffect, useState } from "react";
import { Archive, Check, Copy, GitFork, ShieldAlert } from "lucide-react";
import type { RedTeamSuggestion, Span } from "@/lib/types";
import { formatDuration } from "@/lib/time";

type InspectorTab = "inspect" | "fork" | "redteam";

const CHAOS_OPTIONS = [
  { value: "", label: "None (clean output override)" },
  { value: "http_500", label: "http_500 — Upstream 500 error" },
  { value: "timeout", label: "timeout — Latency timeout (1200ms)" },
  { value: "prompt_injection_append", label: "prompt_injection_append — Indirect injection" },
  { value: "schema_field_rename", label: "schema_field_rename — JSON key drift" },
  { value: "truncate_json", label: "truncate_json — Mid-stream cutoff" },
  { value: "stale_data", label: "stale_data — Deprecated 420d doc" },
];

function CopyBtn({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={() => {
        navigator.clipboard.writeText(text).catch(() => {});
        setCopied(true);
        setTimeout(() => setCopied(false), 1400);
      }}
      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-zinc-500 transition hover:bg-zinc-800 hover:text-zinc-200"
    >
      {copied ? <Check className="h-2.5 w-2.5 text-emerald-400" /> : <Copy className="h-2.5 w-2.5" />}
      {copied ? "Copied" : label}
    </button>
  );
}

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
  const [subTab, setSubTab] = useState<InspectorTab>("inspect");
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
      <aside className="flex h-full min-h-0 flex-col items-center justify-center border-l border-zinc-800/90 bg-[#0d0d0f] p-6 text-center text-xs text-zinc-500">
        Select a span to inspect payloads, inject chaos, or time-travel fork.
      </aside>
    );
  }

  const inputPretty = JSON.stringify(span.input_data ?? null, null, 2);
  const outputPretty = JSON.stringify(span.output_data ?? null, null, 2);

  return (
    <aside className="flex h-full min-h-0 flex-col border-l border-zinc-800/90 bg-[#0d0d0f]">
      {/* Span title header */}
      <div className="shrink-0 space-y-2 border-b border-zinc-800/80 px-3.5 py-2.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="truncate font-mono text-[12.5px] font-medium text-zinc-100">{span.name}</div>
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-zinc-500">
              <span>{span.id}</span>
              <span>·</span>
              <span>{span.span_type}</span>
              <span>·</span>
              <span>#{span.seq}</span>
            </div>
          </div>
          <button
            onClick={onExportCassette}
            disabled={busy}
            title="Freeze trace as replay cassette"
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[10px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-40"
          >
            <Archive className="h-3 w-3" /> Cassette
          </button>
        </div>

        {/* Sub-tabs */}
        <div className="flex gap-1 rounded-md bg-[#09090b] p-0.5 text-[11px] ring-1 ring-inset ring-zinc-800/80">
          {(
            [
              { id: "inspect", label: "Inspect" },
              { id: "fork", label: "Fork & chaos" },
              { id: "redteam", label: redteamSuggestions.length ? `Red-team (${redteamSuggestions.length})` : "Red-team" },
            ] as Array<{ id: InspectorTab; label: string }>
          ).map((t) => (
            <button
              key={t.id}
              onClick={() => setSubTab(t.id)}
              className={`flex-1 rounded px-2 py-1 font-medium transition ${
                subTab === t.id ? "bg-zinc-800 text-zinc-100" : "text-zinc-500 hover:text-zinc-300"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto p-3.5 text-xs">
        {subTab === "inspect" && (
          <div className="space-y-3.5">
            {/* Compact key-value metadata table */}
            <dl className="divide-y divide-zinc-800/60 rounded-md border border-zinc-800/80 bg-[#09090b] font-mono text-[11px]">
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-zinc-500">Status</dt>
                <dd className={span.status === "error" ? "text-red-400" : "text-emerald-400"}>{span.status}</dd>
              </div>
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-zinc-500">Duration</dt>
                <dd className="text-zinc-200 tabular-nums">{formatDuration(span.latency_ms)}</dd>
              </div>
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-zinc-500">Tokens</dt>
                <dd className="text-zinc-200 tabular-nums">
                  {span.tokens_in} in / {span.tokens_out} out
                </dd>
              </div>
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-zinc-500">Mode</dt>
                <dd className={span.replayed_from_span_id ? "text-sky-400" : "text-zinc-300"}>
                  {span.replayed_from_span_id ? `replayed (${span.replayed_from_span_id.slice(0, 10)})` : "live"}
                </dd>
              </div>
              {span.model && (
                <div className="flex items-center justify-between gap-2 px-2.5 py-1.5">
                  <dt className="font-sans text-zinc-500">Model</dt>
                  <dd className="truncate text-zinc-300">{span.model}</dd>
                </div>
              )}
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-zinc-500">Args hash</dt>
                <dd className="flex items-center gap-1 text-zinc-400">
                  <span>{span.args_hash.slice(0, 12)}</span>
                  <CopyBtn text={span.args_hash} label="" />
                </dd>
              </div>
            </dl>

            {span.error && (
              <div className="break-words rounded-md border border-red-500/30 bg-red-500/10 p-2.5 font-mono text-[11px] text-red-300">
                {span.error}
              </div>
            )}

            <div>
              <div className="mb-1 flex items-center justify-between">
                <span className="text-[11px] font-medium text-zinc-400">Input (scrubbed)</span>
                <CopyBtn text={inputPretty} />
              </div>
              <pre className="max-h-44 overflow-auto whitespace-pre-wrap break-all rounded-md border border-zinc-800/80 bg-[#09090b] p-2.5 text-[10.5px] leading-relaxed text-zinc-300">
                {inputPretty}
              </pre>
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <span className="text-[11px] font-medium text-zinc-400">Output</span>
                <CopyBtn text={outputPretty} />
              </div>
              <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-md border border-zinc-800/80 bg-[#09090b] p-2.5 text-[10.5px] leading-relaxed text-zinc-200">
                {outputPretty}
              </pre>
            </div>
          </div>
        )}

        {subTab === "fork" && (
          <div className="space-y-3">
            <p className="text-[11px] leading-relaxed text-zinc-500">
              Upstream spans replay from the recorded cassette with zero external calls. Downstream execution resumes from{" "}
              <code className="text-zinc-300">{span.name}</code> with your override or injected fault.
            </p>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-zinc-400">Chaos fault</span>
              <select
                value={fault}
                onChange={(e) => setFault(e.target.value)}
                className="w-full rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-xs text-zinc-200 focus:border-zinc-600 focus:outline-none"
              >
                {CHAOS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-zinc-400">Version tag</span>
              <input
                value={versionTag}
                onChange={(e) => setVersionTag(e.target.value)}
                placeholder="fork-tag"
                className="w-full rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-200 focus:border-zinc-600 focus:outline-none"
              />
            </label>

            <label className="block space-y-1">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium text-zinc-400">Output override JSON</span>
                {fault && <span className="text-[10px] text-amber-400">ignored while fault set</span>}
              </div>
              <textarea
                value={overrideJson}
                onChange={(e) => setOverrideJson(e.target.value)}
                rows={9}
                disabled={Boolean(fault)}
                className="w-full rounded-md border border-zinc-800 bg-[#09090b] p-2.5 font-mono text-[10.5px] leading-relaxed text-zinc-200 focus:border-zinc-600 focus:outline-none disabled:opacity-45"
              />
            </label>
          </div>
        )}

        {subTab === "redteam" && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <p className="text-[11px] text-zinc-500">Adversarial faults tailored to this trace.</p>
              <button
                onClick={onGenerateRedteam}
                disabled={busy}
                className="inline-flex shrink-0 items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-200 transition hover:border-zinc-700 hover:bg-zinc-800 disabled:opacity-40"
              >
                <ShieldAlert className="h-3 w-3" /> {redteamSuggestions.length ? "Regenerate" : "Generate"}
              </button>
            </div>

            {redteamSuggestions.length === 0 ? (
              <div className="rounded-md border border-dashed border-zinc-800 p-6 text-center text-[11px] text-zinc-500">
                Click <span className="text-zinc-300">Generate</span> to synthesize deterministic + Gemini red-team faults.
              </div>
            ) : (
              [...redteamSuggestions]
                .sort((a, b) => Number(b.title.includes("[Gemini Red-Team]")) - Number(a.title.includes("[Gemini Red-Team]")))
                .map((rt, i) => {
                  const isGemini = rt.title.includes("[Gemini Red-Team]");
                  return (
                    <div
                      key={i}
                      className={`rounded-md border p-2.5 ${
                        isGemini ? "border-amber-500/30 bg-amber-500/[0.04]" : "border-zinc-800/80 bg-[#09090b]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className={`text-[11px] font-medium ${isGemini ? "text-amber-300" : "text-zinc-200"}`}>
                          {rt.title}
                        </span>
                        <button
                          onClick={() => {
                            setFault(rt.rule.fault);
                            setSubTab("fork");
                          }}
                          className="shrink-0 rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[10px] text-zinc-200 hover:bg-zinc-800"
                        >
                          Stage
                        </button>
                      </div>
                      <p className="mt-1 text-[11px] leading-snug text-zinc-500">{rt.rationale}</p>
                    </div>
                  );
                })
            )}
          </div>
        )}
      </div>

      {/* Persistent fork action footer */}
      <div className="shrink-0 border-t border-zinc-800/80 bg-[#0d0d0f] p-3">
        <button
          onClick={() => onFork({ fault, overrideJson, versionTag })}
          disabled={busy}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white disabled:opacity-40"
        >
          <GitFork className="h-3.5 w-3.5" />
          {busy ? "Forking…" : fault ? `Fork with ${fault}` : "Fork from span"}
        </button>
      </div>
    </aside>
  );
}
