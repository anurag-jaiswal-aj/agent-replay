"use client";

import React, { useEffect, useRef, useState } from "react";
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
      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-ink-subtle transition hover:bg-subtle hover:text-ink"
    >
      {copied ? <Check className="h-2.5 w-2.5 text-ok" /> : <Copy className="h-2.5 w-2.5" />}
      {copied ? "Copied" : label}
    </button>
  );
}

export function SpanInspector({
  span,
  allSpans = [],
  isLiveResearch = false,
  redteamSuggestions,
  busy,
  onSelectSpan,
  onFork,
  onGenerateRedteam,
  onExportCassette,
}: {
  span: Span | null;
  allSpans?: Span[];
  isLiveResearch?: boolean;
  redteamSuggestions: RedTeamSuggestion[];
  busy: boolean;
  onSelectSpan?: (span: Span) => void;
  onFork: (opts: {
    fault: string;
    overrideJson: string;
    versionTag: string;
    targetSpan?: Span;
    chaosParams?: Record<string, unknown>;
  }) => void;
  onGenerateRedteam: () => void;
  onExportCassette: () => void;
}) {
  const [subTab, setSubTab] = useState<InspectorTab>("inspect");
  const [fault, setFault] = useState("");
  const [chaosParams, setChaosParams] = useState<Record<string, unknown> | undefined>(undefined);
  const [overrideJson, setOverrideJson] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [versionTag, setVersionTag] = useState("ui-fork");
  const pendingStageRef = useRef<{
    spanId: string;
    fault: string;
    versionTag: string;
    params?: Record<string, unknown>;
  } | null>(null);

  useEffect(() => {
    if (!span) return;
    setOverrideJson(JSON.stringify(span.output_data ?? null, null, 2));
    setJsonError(null);
    if (pendingStageRef.current && pendingStageRef.current.spanId === span.id) {
      setFault(pendingStageRef.current.fault);
      setVersionTag(pendingStageRef.current.versionTag);
      setChaosParams(pendingStageRef.current.params);
      pendingStageRef.current = null;
    } else {
      setFault("");
      setVersionTag(`fork-${span.name}`);
      setChaosParams(undefined);
    }
  }, [span?.id]);

  if (!span) {
    return (
      <aside className="flex h-full min-h-0 flex-col items-center justify-center border-l border-line bg-surface p-6 text-center text-xs text-ink-subtle">
        Select a span to inspect payloads, inject chaos, or time-travel fork.
      </aside>
    );
  }

  const inputPretty = JSON.stringify(span.input_data ?? null, null, 2);
  const outputPretty = JSON.stringify(span.output_data ?? null, null, 2);

  return (
    <aside className="flex h-full min-h-0 flex-col border-l border-line bg-surface">
      <div className="shrink-0 space-y-2 border-b border-line px-3.5 py-2.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="truncate font-mono text-[12.5px] font-semibold text-ink">{span.name}</div>
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-ink-subtle">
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
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line bg-canvas px-2 py-1 text-[10px] font-medium text-ink-muted transition hover:border-line-strong hover:text-ink disabled:opacity-40"
          >
            <Archive className="h-3 w-3" /> Cassette
          </button>
        </div>

        <div className="flex gap-1 rounded-md border border-line bg-canvas p-0.5 text-[11px]">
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
                subTab === t.id ? "bg-surface text-ink shadow-xs" : "text-ink-muted hover:text-ink"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-3.5 text-xs">
        {subTab === "inspect" && (
          <div className="space-y-3.5">
            <dl className="divide-y divide-line rounded-md border border-line bg-canvas font-mono text-[11px]">
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-ink-subtle">Status</dt>
                <dd className={span.status === "error" ? "font-medium text-err" : "font-medium text-ok"}>{span.status}</dd>
              </div>
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-ink-subtle">Duration</dt>
                <dd className="text-ink tabular-nums">{formatDuration(span.latency_ms)}</dd>
              </div>
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-ink-subtle">Tokens</dt>
                <dd className="text-ink tabular-nums">
                  {span.tokens_in} in / {span.tokens_out} out
                </dd>
              </div>
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-ink-subtle">Mode</dt>
                <dd className={span.replayed_from_span_id ? "text-accent" : "text-ink"}>
                  {span.replayed_from_span_id ? `replayed (${span.replayed_from_span_id.slice(0, 10)})` : "live"}
                </dd>
              </div>
              {span.model && (
                <div className="flex items-center justify-between gap-2 px-2.5 py-1.5">
                  <dt className="font-sans text-ink-subtle">Model</dt>
                  <dd className="truncate text-ink">{span.model}</dd>
                </div>
              )}
              <div className="flex items-center justify-between px-2.5 py-1.5">
                <dt className="font-sans text-ink-subtle">Args hash</dt>
                <dd className="flex items-center gap-1 text-ink-muted">
                  <span>{span.args_hash.slice(0, 12)}</span>
                  <CopyBtn text={span.args_hash} label="" />
                </dd>
              </div>
            </dl>

            {span.error && (
              <div className="break-words rounded-md border border-err-line bg-err-soft p-2.5 font-mono text-[11px] text-err">
                {span.error}
              </div>
            )}

            <div>
              <div className="mb-1 flex items-center justify-between">
                <span className="text-[11px] font-medium text-ink-muted">Input (scrubbed)</span>
                <CopyBtn text={inputPretty} />
              </div>
              <pre className="max-h-44 overflow-auto whitespace-pre-wrap break-all rounded-md border border-line bg-canvas p-2.5 text-[10.5px] leading-relaxed text-ink">
                {inputPretty}
              </pre>
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <span className="text-[11px] font-medium text-ink-muted">Output</span>
                <CopyBtn text={outputPretty} />
              </div>
              <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-md border border-line bg-canvas p-2.5 text-[10.5px] leading-relaxed text-ink">
                {outputPretty}
              </pre>
            </div>
          </div>
        )}

        {subTab === "fork" && (
          <div className="space-y-3">
            <p className="text-[11px] leading-relaxed text-ink-muted">
              {isLiveResearch ? (
                <>
                  Upstream spans replay from the recorded cassette; downstream execution resumes live from{" "}
                  <code className="text-ink">{span.name}</code> with your override or injected fault.
                </>
              ) : (
                <>
                  <strong className="text-warn">Snapshot preview only:</strong> creates a modified trace copy from{" "}
                  <code className="text-ink">{span.name}</code> without re-executing agent code.
                </>
              )}
            </p>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-ink-muted">Chaos fault</span>
              <select
                value={fault}
                onChange={(e) => {
                  setFault(e.target.value);
                  setChaosParams(undefined);
                }}
                className="w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 text-xs text-ink focus:border-accent focus:outline-none"
              >
                {CHAOS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
                {fault && !CHAOS_OPTIONS.some((opt) => opt.value === fault) && (
                  <option value={fault}>{fault} — Custom red-team rule</option>
                )}
              </select>
            </label>

            {fault && chaosParams && Object.keys(chaosParams).length > 0 && (
              <div className="rounded-md border border-warn-line bg-warn-soft px-2.5 py-2 text-[10.5px] text-warn">
                <div className="flex items-center justify-between gap-2 font-medium">
                  <span>Custom rule params staged</span>
                  <button
                    type="button"
                    onClick={() => setChaosParams(undefined)}
                    className="underline hover:opacity-80"
                  >
                    clear
                  </button>
                </div>
                <pre className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap break-all font-mono text-[10px] text-ink">
                  {JSON.stringify(chaosParams, null, 2)}
                </pre>
              </div>
            )}

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-ink-muted">Version tag</span>
              <input
                value={versionTag}
                onChange={(e) => setVersionTag(e.target.value)}
                placeholder="fork-tag"
                className="w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
              />
            </label>

            <label className="block space-y-1">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium text-ink-muted">Output override JSON</span>
                {fault && <span className="text-[10px] text-warn">ignored while fault set</span>}
              </div>
              <textarea
                value={overrideJson}
                onChange={(e) => {
                  setOverrideJson(e.target.value);
                  if (jsonError) setJsonError(null);
                }}
                rows={9}
                disabled={Boolean(fault)}
                className="w-full rounded-md border border-line bg-canvas p-2.5 font-mono text-[10.5px] leading-relaxed text-ink focus:border-accent focus:outline-none disabled:opacity-45"
              />
              {jsonError && <span className="text-[10.5px] text-err">{jsonError}</span>}
            </label>
          </div>
        )}

        {subTab === "redteam" && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <p className="text-[11px] text-ink-muted">Adversarial faults tailored to this trace.</p>
              <button
                onClick={onGenerateRedteam}
                disabled={busy}
                className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line bg-surface px-2.5 py-1 text-[11px] font-medium text-ink transition hover:bg-subtle disabled:opacity-40"
              >
                <ShieldAlert className="h-3 w-3" /> {redteamSuggestions.length ? "Regenerate" : "Generate"}
              </button>
            </div>

            {redteamSuggestions.length === 0 ? (
              <div className="rounded-md border border-dashed border-line-strong p-6 text-center text-[11px] text-ink-subtle">
                Click <span className="font-medium text-ink">Generate</span> to synthesize deterministic + Gemini red-team faults.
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
                        isGemini ? "border-warn-line bg-warn-soft" : "border-line bg-canvas"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className={`text-[11px] font-medium ${isGemini ? "text-warn" : "text-ink"}`}>
                          {rt.title}
                        </span>
                        <button
                          onClick={() => {
                            const matched = allSpans.find((s) => s.name === rt.rule.target_name);
                            const nextParams =
                              rt.rule.params && Object.keys(rt.rule.params).length > 0
                                ? rt.rule.params
                                : undefined;
                            const nextVersion = `rt-${rt.rule.target_name}`;
                            if (matched && matched.id !== span.id && onSelectSpan) {
                              pendingStageRef.current = {
                                spanId: matched.id,
                                fault: rt.rule.fault,
                                versionTag: nextVersion,
                                params: nextParams,
                              };
                              onSelectSpan(matched);
                            }
                            setFault(rt.rule.fault);
                            setVersionTag(nextVersion);
                            setChaosParams(nextParams);
                            setSubTab("fork");
                          }}
                          className="shrink-0 rounded border border-line bg-surface px-2 py-0.5 text-[10px] font-medium text-ink hover:bg-subtle"
                        >
                          Stage
                        </button>
                      </div>
                      <p className="mt-1 text-[11px] leading-snug text-ink-muted">{rt.rationale}</p>
                    </div>
                  );
                })
            )}
          </div>
        )}
      </div>

      <div className="shrink-0 border-t border-line bg-surface p-3">
        <button
          onClick={() => {
            if (subTab === "inspect") {
              setSubTab("fork");
              return;
            }
            if (!fault) {
              try {
                JSON.parse(overrideJson);
              } catch (err) {
                setJsonError(err instanceof Error ? err.message : "Invalid JSON");
                return;
              }
            }
            setJsonError(null);
            onFork({
              fault,
              overrideJson,
              versionTag,
              targetSpan: span,
              chaosParams: fault ? chaosParams : undefined,
            });
          }}
          disabled={busy}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white shadow-xs transition hover:bg-accent-hover disabled:opacity-40"
        >
          <GitFork className="h-3.5 w-3.5" />
          {busy ? "Forking…" : subTab === "inspect" ? "Configure fork…" : fault ? `Fork with ${fault}` : "Fork from span"}
        </button>
      </div>
    </aside>
  );
}
