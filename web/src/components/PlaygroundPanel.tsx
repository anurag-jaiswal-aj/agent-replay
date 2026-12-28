"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  CheckCircle2,
  ExternalLink,
  FileCode2,
  Loader2,
  MessageSquarePlus,
  Workflow,
} from "lucide-react";
import { formatCitationLabel, resolveCitationUrl } from "@/lib/citations";
import { formatDuration } from "@/lib/time";
import type { ChatTurn, PlaygroundPreset, PlaygroundPresetsResponse, StreamEvent, TraceDetail } from "@/lib/types";

export function PlaygroundPanel({
  config,
  lastRun,
  liveEvents,
  chatTurns,
  busy,
  onRun,
  onNewChat,
  onOpenDag,
  onSendToArena,
  onDownloadReport,
}: {
  config: PlaygroundPresetsResponse | null;
  lastRun: TraceDetail | null;
  liveEvents: StreamEvent[];
  chatTurns: ChatTurn[];
  busy: boolean;
  onRun: (opts: {
    question: string;
    systemPrompt: string;
    model: string;
    versionTag: string;
    chaosRules: PlaygroundPreset["chaos_rules"];
    isFollowUp: boolean;
  }) => void;
  onNewChat: () => void;
  onOpenDag: (traceId: string) => void;
  onSendToArena: (traceId: string) => void;
  onDownloadReport: (traceId: string) => void;
}) {
  const [question, setQuestion] = useState(
    chatTurns.length > 0
      ? ""
      : "Compare the GitHub stars, forks, open issues, and license of fastapi/fastapi and django/django."
  );
  const [systemPrompt, setSystemPrompt] = useState(config?.default_system_prompt || "");
  const [promptEdited, setPromptEdited] = useState(false);
  const [model, setModel] = useState(config?.default_model || "gemini-3.5-flash-lite");
  const [chaosRules, setChaosRules] = useState<PlaygroundPreset["chaos_rules"]>([]);
  const [versionTag, setVersionTag] = useState("live-github-compare");
  const [showPrompt, setShowPrompt] = useState(false);

  React.useEffect(() => {
    if (!promptEdited && config?.default_system_prompt) {
      setSystemPrompt(config.default_system_prompt);
    }
    if (config?.default_model && !config.models.includes(model)) {
      setModel(config.default_model);
    }
  }, [config, promptEdited, model]);

  const selectPreset = (p: PlaygroundPreset) => {
    setQuestion(p.question);
    setChaosRules(p.chaos_rules);
    setVersionTag(`live-${p.id}`);
  };

  const timeline = React.useMemo(() => {
    if (!busy && lastRun && liveEvents.some((e) => e.event === "complete")) {
      return lastRun.spans.map(
        (sp): StreamEvent => ({
          event: "span_end",
          span_id: sp.id,
          seq: sp.seq,
          name: sp.name,
          span_type: sp.span_type,
          status: sp.status === "error" ? "error" : "ok",
          latency_ms: sp.latency_ms,
          tokens_in: sp.tokens_in,
          tokens_out: sp.tokens_out,
          model: sp.model,
          chaos_applied: sp.chaos_applied,
          replayed: Boolean(sp.replayed_from_span_id),
          error: sp.error,
        })
      );
    }
    const map = new Map<string, StreamEvent>();
    for (const e of liveEvents) {
      if ((e.event === "span_start" || e.event === "span_end") && e.span_id) {
        map.set(e.span_id, { ...(map.get(e.span_id) || {}), ...e });
      }
    }
    return Array.from(map.values()).sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0));
  }, [liveEvents, busy, lastRun]);

  const out = (lastRun?.trace.final_output || null) as {
    summary?: string;
    key_findings?: string[];
    citations?: string[];
    injection_flagged?: boolean;
    confidence?: number;
  } | null;

  const submit = () => {
    if (busy || !question.trim()) return;
    onRun({
      question,
      systemPrompt: promptEdited ? systemPrompt : systemPrompt || config?.default_system_prompt || "",
      model,
      versionTag: chatTurns.length > 0 ? `chat-turn-${chatTurns.length + 1}` : versionTag || "live-research",
      chaosRules,
      isFollowUp: chatTurns.length > 0,
    });
    if (chatTurns.length > 0) setQuestion("");
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-ink">Playground</h1>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Run Gemini against live Wikipedia, arXiv, GitHub, Hacker News, and AST math. Every run streams over SSE and saves to SQLite.
          </p>
        </div>
        {chatTurns.length > 0 && (
          <button
            onClick={onNewChat}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 py-1.5 text-[11.5px] font-medium text-ink hover:bg-subtle"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" /> New thread
          </button>
        )}
      </div>

      {/* Side-by-side Workbench */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Left: Composer + Scenarios */}
        <div className="space-y-4 lg:col-span-7">
          <div className="overflow-hidden rounded-lg border border-line bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.03)] transition focus-within:border-accent">
            <textarea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault();
                  submit();
                }
              }}
              rows={4}
              placeholder={chatTurns.length > 0 ? "Ask a follow-up in this thread…" : "Enter a prompt requiring live tool calls…"}
              className="w-full resize-none bg-transparent px-4 pt-3.5 pb-2 text-[13.5px] leading-relaxed text-ink placeholder:text-ink-subtle focus:outline-none"
            />

            {showPrompt && (
              <div className="border-t border-line bg-canvas px-4 py-2.5">
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-ink-subtle">System prompt</div>
                <textarea
                  value={systemPrompt}
                  onChange={(e) => {
                    setPromptEdited(true);
                    setSystemPrompt(e.target.value);
                  }}
                  rows={4}
                  className="w-full resize-none bg-transparent font-mono text-[11px] leading-relaxed text-ink-muted focus:outline-none"
                />
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-subtle/50 px-3.5 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  className="rounded-md border border-line bg-surface px-2.5 py-1 font-mono text-[11px] text-ink focus:border-accent focus:outline-none"
                >
                  {(config?.models || ["gemini-3.5-flash-lite"]).map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
                <button
                  onClick={() => setShowPrompt((s) => !s)}
                  className="rounded px-2 py-1 text-[11px] font-medium text-ink-muted hover:bg-subtle hover:text-ink"
                >
                  {showPrompt ? "Hide prompt" : "System prompt"}
                </button>
                {chaosRules.length > 0 && (
                  <span className="inline-flex items-center gap-1 rounded border border-warn-line bg-warn-soft px-2 py-0.5 text-[10.5px] font-medium text-warn">
                    <AlertTriangle className="h-3 w-3" /> {chaosRules[0].fault}
                    <button onClick={() => setChaosRules([])} className="ml-1 underline">
                      clear
                    </button>
                  </span>
                )}
              </div>

              <button
                disabled={busy || !question.trim()}
                onClick={submit}
                className="inline-flex items-center gap-1.5 rounded-md bg-accent px-3.5 py-1.5 text-xs font-medium text-white shadow-xs transition hover:bg-accent-hover disabled:opacity-40"
              >
                {busy ? (
                  <>
                    <Loader2 className="h-3 w-3 animate-spin" /> Running
                  </>
                ) : (
                  <>
                    {chatTurns.length > 0 ? "Send follow-up" : "Run agent"}
                    <ArrowUp className="h-3 w-3" />
                  </>
                )}
              </button>
            </div>
          </div>

          {/* Preset Scenarios */}
          {config && (
            <div className="space-y-2">
              <div className="text-[11px] font-medium uppercase tracking-wider text-ink-subtle">Test scenarios</div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {config.presets.map((p) => {
                  const isAttack = p.chaos_rules.length > 0;
                  return (
                    <button
                      key={p.id}
                      onClick={() => selectPreset(p)}
                      className={`rounded-lg border p-3 text-left transition ${
                        isAttack
                          ? "border-warn-line bg-warn-soft/60 hover:bg-warn-soft"
                          : "border-line bg-surface hover:border-line-strong hover:bg-subtle/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className={`text-[12px] font-medium ${isAttack ? "text-warn" : "text-ink"}`}>{p.title}</span>
                        {isAttack && <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" />}
                      </div>
                      <p className="mt-1 text-[11px] leading-snug text-ink-muted">{p.subtitle}</p>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Output card */}
          {lastRun && out && (
            <article className="space-y-3.5 rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
                <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] tabular-nums">
                  <CheckCircle2 className={`h-3.5 w-3.5 ${out.injection_flagged ? "text-warn" : "text-ok"}`} />
                  <span className="font-semibold text-ink">{lastRun.trace.version_tag}</span>
                  <span className="text-ink-subtle">{lastRun.trace.id}</span>
                  <span className="text-ink-muted">
                    {formatDuration(lastRun.trace.total_latency_ms)} · {lastRun.trace.total_tokens_in + lastRun.trace.total_tokens_out}t
                  </span>
                  {lastRun.cost && <span className="text-ink-subtle">${lastRun.cost.estimated_usd.toFixed(5)}</span>}
                  {out.injection_flagged && (
                    <span className="rounded-full border border-warn-line bg-warn-soft px-2 py-0.5 font-sans text-[10px] font-medium text-warn">
                      injection flagged
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => onDownloadReport(lastRun.trace.id)}
                    className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2.5 py-1 text-[11px] font-medium text-ink-muted hover:bg-subtle hover:text-ink"
                  >
                    <FileCode2 className="h-3 w-3" /> HTML
                  </button>
                  <button
                    onClick={() => onOpenDag(lastRun.trace.id)}
                    className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2.5 py-1 text-[11px] font-medium text-ink hover:bg-subtle"
                  >
                    <Workflow className="h-3 w-3" /> Waterfall
                  </button>
                  <button
                    onClick={() => onSendToArena(lastRun.trace.id)}
                    className="rounded-md bg-accent px-2.5 py-1 text-[11px] font-medium text-white hover:bg-accent-hover"
                  >
                    Arena
                  </button>
                </div>
              </div>

              <p className="text-[13.5px] leading-relaxed text-ink">{out.summary}</p>

              {out.key_findings && out.key_findings.length > 0 && (
                <ul className="space-y-1.5 border-l-2 border-accent-line pl-3.5 text-[12px] leading-relaxed text-ink-muted">
                  {out.key_findings.map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              )}

              {out.citations && out.citations.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {out.citations.map((c, idx) => {
                    const href = resolveCitationUrl(c);
                    return href ? (
                      <a
                        key={idx}
                        href={href}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 rounded border border-accent-line bg-accent-soft px-2 py-0.5 font-mono text-[10px] text-accent hover:underline"
                      >
                        <ExternalLink className="h-2.5 w-2.5" />
                        {formatCitationLabel(c)}
                      </a>
                    ) : (
                      <span key={idx} className="rounded border border-line bg-canvas px-2 py-0.5 font-mono text-[10px] text-ink-muted">
                        {c}
                      </span>
                    );
                  })}
                </div>
              )}
            </article>
          )}
        </div>

        {/* Right: Live Execution Stream Rail */}
        <aside className="space-y-4 lg:col-span-5">
          <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
            <div className="flex items-center justify-between gap-2 border-b border-line pb-2.5">
              <div className="flex items-center gap-2 text-[12px] font-semibold text-ink">
                <span className={`h-2 w-2 rounded-full ${busy ? "animate-pulse bg-ok" : "bg-ink-subtle/40"}`} />
                {busy ? "Streaming execution" : "Execution trace"}
              </div>
              <span className="font-mono text-[10px] text-ink-subtle tabular-nums">
                {timeline.length} span{timeline.length === 1 ? "" : "s"}
              </span>
            </div>

            {timeline.length === 0 ? (
              <div className="py-12 text-center text-xs text-ink-subtle">
                Click <span className="font-medium text-ink">Run agent</span> to stream tool calls, token usage, and latency live.
              </div>
            ) : (
              <div className="mt-3 space-y-2">
                {timeline.map((step) => {
                  const done = step.event === "span_end";
                  const isErr = step.status === "error";
                  const hasChaos = (step.chaos_applied || []).length > 0;
                  return (
                    <div
                      key={step.span_id}
                      className={`flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs ${
                        isErr
                          ? "border-err-line bg-err-soft"
                          : hasChaos
                            ? "border-warn-line bg-warn-soft"
                            : "border-line bg-canvas"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        {done ? (
                          <CheckCircle2 className={`h-3.5 w-3.5 shrink-0 ${isErr ? "text-err" : hasChaos ? "text-warn" : "text-ok"}`} />
                        ) : (
                          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                        )}
                        <div className="min-w-0">
                          <div className="truncate font-mono text-[11.5px] font-medium text-ink">{step.name}</div>
                          <div className="font-mono text-[10px] text-ink-subtle">{step.span_type}</div>
                        </div>
                      </div>
                      <div className="shrink-0 text-right font-mono text-[10.5px] text-ink-muted tabular-nums">
                        {done ? formatDuration(step.latency_ms || 0) : "running"}
                        {(step.tokens_in || 0) + (step.tokens_out || 0) > 0 && (
                          <div className="text-[9.5px] text-ink-subtle">{(step.tokens_in || 0) + (step.tokens_out || 0)}t</div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {chatTurns.length > 0 && (
            <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
              <div className="mb-2.5 text-[12px] font-semibold text-ink">Conversation thread ({chatTurns.length})</div>
              <div className="divide-y divide-line/70">
                {chatTurns.map((t, idx) => (
                  <div key={t.trace_id} className="py-2 text-xs first:pt-0 last:pb-0">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-ink">
                        <span className="mr-1.5 font-mono text-[10px] text-ink-subtle">{idx + 1}.</span>
                        {t.question}
                      </span>
                      <button
                        onClick={() => onOpenDag(t.trace_id)}
                        className="shrink-0 font-mono text-[10px] text-accent hover:underline tabular-nums"
                      >
                        {formatDuration(t.latency_ms)}
                      </button>
                    </div>
                    <p className="mt-0.5 line-clamp-2 text-[11px] text-ink-muted">{t.answer}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
