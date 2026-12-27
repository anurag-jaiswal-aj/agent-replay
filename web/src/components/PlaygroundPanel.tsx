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
import { api } from "@/lib/api";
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
}) {
  const [question, setQuestion] = useState(
    chatTurns.length > 0
      ? ""
      : "Compare the GitHub stars, forks, open issues, and license of fastapi/fastapi and django/django."
  );
  const [systemPrompt, setSystemPrompt] = useState(config?.default_system_prompt || "");
  const [model, setModel] = useState(config?.default_model || "gemini-3.5-flash-lite");
  const [chaosRules, setChaosRules] = useState<PlaygroundPreset["chaos_rules"]>([]);
  const [versionTag, setVersionTag] = useState("live-github-compare");
  const [showPrompt, setShowPrompt] = useState(false);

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
      systemPrompt: systemPrompt || config?.default_system_prompt || "",
      model,
      versionTag: chatTurns.length > 0 ? `chat-turn-${chatTurns.length + 1}` : versionTag || "live-research",
      chaosRules,
      isFollowUp: chatTurns.length > 0,
    });
    if (chatTurns.length > 0) setQuestion("");
  };

  return (
    <div className="mx-auto max-w-3xl space-y-6 py-2">
      {/* Header + centered composer */}
      <div className="space-y-4">
        <div className="flex items-end justify-between gap-4">
          <div>
            <h1 className="text-lg font-semibold tracking-[-0.02em] text-zinc-100">Playground</h1>
            <p className="mt-1 text-xs text-zinc-500">
              Live Gemini tool execution over Wikipedia, arXiv, GitHub, Hacker News, and AST math. Press{" "}
              <kbd className="rounded border border-zinc-800 bg-zinc-900 px-1 py-px font-mono text-[10px] text-zinc-400">⌘↵</kbd> to run.
            </p>
          </div>
          {chatTurns.length > 0 && (
            <button
              onClick={onNewChat}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
            >
              <MessageSquarePlus className="h-3 w-3" /> New thread
            </button>
          )}
        </div>

        {/* Composer */}
        <div className="overflow-hidden rounded-xl border border-zinc-800 bg-[#111113] transition focus-within:border-zinc-600">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                e.preventDefault();
                submit();
              }
            }}
            rows={3}
            placeholder={
              chatTurns.length > 0
                ? "Ask a follow-up in this thread…"
                : "Ask something requiring live web retrieval or calculation…"
            }
            className="w-full resize-none bg-transparent px-4 pt-3.5 pb-2 text-[13.5px] leading-relaxed text-zinc-100 placeholder:text-zinc-600 focus:outline-none"
          />

          {showPrompt && (
            <div className="border-t border-zinc-800/70 bg-[#0c0c0e] px-4 py-2.5">
              <div className="mb-1 text-[10px] font-medium uppercase tracking-wider text-zinc-500">System prompt</div>
              <textarea
                value={systemPrompt || config?.default_system_prompt || ""}
                onChange={(e) => setSystemPrompt(e.target.value)}
                rows={3}
                className="w-full resize-none bg-transparent font-mono text-[11px] leading-relaxed text-zinc-300 focus:outline-none"
              />
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-800/70 bg-[#0e0e11] px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="rounded-md border border-zinc-800 bg-[#09090b] px-2 py-1 font-mono text-[11px] text-zinc-300 focus:border-zinc-600 focus:outline-none"
              >
                {(config?.models || ["gemini-3.5-flash-lite"]).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
              <button
                onClick={() => setShowPrompt((s) => !s)}
                className="rounded-md px-2 py-1 text-[11px] text-zinc-400 transition hover:bg-zinc-800/80 hover:text-zinc-200"
              >
                {showPrompt ? "Hide prompt" : "System prompt"}
              </button>
              {chaosRules.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] text-amber-300">
                  <AlertTriangle className="h-2.5 w-2.5" /> {chaosRules[0].fault}
                  <button onClick={() => setChaosRules([])} className="ml-1 underline hover:text-white">
                    clear
                  </button>
                </span>
              )}
            </div>

            <button
              disabled={busy || !question.trim()}
              onClick={submit}
              className="inline-flex items-center gap-1.5 rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white disabled:opacity-35"
            >
              {busy ? (
                <>
                  <Loader2 className="h-3 w-3 animate-spin" /> Running
                </>
              ) : (
                <>
                  {chatTurns.length > 0 ? "Follow up" : "Run"}
                  <ArrowUp className="h-3 w-3" />
                </>
              )}
            </button>
          </div>
        </div>

        {/* Compact example pills */}
        {config && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-[10px] uppercase tracking-wider text-zinc-600">Try</span>
            {config.presets.map((p) => {
              const isAttack = p.chaos_rules.length > 0;
              return (
                <button
                  key={p.id}
                  onClick={() => selectPreset(p)}
                  title={p.subtitle}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] transition ${
                    isAttack
                      ? "border-amber-500/25 bg-amber-500/[0.04] text-amber-300 hover:border-amber-500/45"
                      : "border-zinc-800 bg-[#0d0d0f] text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  {isAttack && <AlertTriangle className="h-2.5 w-2.5" />}
                  {p.title}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Live / completed vertical execution rail */}
      {timeline.length > 0 && (
        <div className="border-t border-zinc-800/80 pt-5">
          <div className="mb-3 flex items-center gap-2 text-[11px] font-medium text-zinc-400">
            <span className={`h-1.5 w-1.5 rounded-full ${busy ? "animate-pulse bg-emerald-400" : "bg-zinc-600"}`} />
            {busy ? "Streaming steps" : `Trace · ${timeline.length} spans`}
          </div>
          <div className="space-y-0 border-l border-zinc-800 pl-4">
            {timeline.map((step) => {
              const done = step.event === "span_end";
              const isErr = step.status === "error";
              const hasChaos = (step.chaos_applied || []).length > 0;
              return (
                <div
                  key={step.span_id}
                  className="relative flex items-center justify-between gap-3 py-1.5 text-xs"
                >
                  <span
                    className={`absolute -left-[20.5px] flex h-2 w-2 items-center justify-center rounded-full ${
                      !done
                        ? "animate-pulse bg-zinc-400"
                        : isErr
                          ? "bg-red-500"
                          : hasChaos
                            ? "bg-amber-400"
                            : "bg-emerald-500"
                    }`}
                  />
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="truncate font-mono text-[12px] text-zinc-200">{step.name}</span>
                    <span className="rounded bg-zinc-900 px-1.5 py-px font-mono text-[9.5px] text-zinc-500">
                      {step.span_type}
                    </span>
                    {hasChaos && (
                      <span className="font-mono text-[10px] text-amber-400">{step.chaos_applied?.[0]}</span>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-2 font-mono text-[10px] text-zinc-500 tabular-nums">
                    {(step.tokens_in || 0) + (step.tokens_out || 0) > 0 && (
                      <span>{(step.tokens_in || 0) + (step.tokens_out || 0)}t</span>
                    )}
                    <span className="w-14 text-right text-zinc-400">
                      {done ? formatDuration(step.latency_ms || 0) : "…"}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Multi-turn thread */}
      {chatTurns.length > 1 && (
        <div className="space-y-2 border-t border-zinc-800/80 pt-5">
          <div className="text-[11px] font-medium text-zinc-400">Thread · {chatTurns.length} linked traces</div>
          <div className="divide-y divide-zinc-800/60">
            {chatTurns.map((t, idx) => (
              <div key={t.trace_id} className="py-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-zinc-200">
                    <span className="mr-2 font-mono text-[10px] text-zinc-600">{idx + 1}.</span>
                    {t.question}
                  </span>
                  <button
                    onClick={() => onOpenDag(t.trace_id)}
                    className="shrink-0 font-mono text-[10px] text-zinc-500 tabular-nums hover:text-zinc-200"
                  >
                    {t.tokens}t · {formatDuration(t.latency_ms)} →
                  </button>
                </div>
                <p className="mt-1 line-clamp-2 text-[11px] text-zinc-500">{t.answer}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Rendered output */}
      {lastRun && out && (
        <article className="space-y-4 border-t border-zinc-800/80 pt-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] tabular-nums">
              <CheckCircle2 className={`h-3.5 w-3.5 ${out.injection_flagged ? "text-amber-400" : "text-emerald-500"}`} />
              <span className="font-medium text-zinc-100">{lastRun.trace.version_tag}</span>
              <span className="text-zinc-600">{lastRun.trace.id}</span>
              <span className="text-zinc-500">
                {formatDuration(lastRun.trace.total_latency_ms)} · {lastRun.trace.total_tokens_in + lastRun.trace.total_tokens_out}t
              </span>
              {lastRun.cost && <span className="text-zinc-600">${lastRun.cost.estimated_usd.toFixed(5)}</span>}
              {out.injection_flagged && (
                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-sans text-[10px] font-medium text-amber-300">
                  injection flagged
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              <a
                href={api.reportUrl(lastRun.trace.id)}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 hover:border-zinc-700 hover:text-zinc-100"
              >
                <FileCode2 className="h-3 w-3" /> HTML
              </a>
              <button
                onClick={() => onOpenDag(lastRun.trace.id)}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 hover:border-zinc-700 hover:text-zinc-100"
              >
                <Workflow className="h-3 w-3" /> Waterfall
              </button>
              <button
                onClick={() => onSendToArena(lastRun.trace.id)}
                className="rounded-md bg-zinc-100 px-2.5 py-1 text-[11px] font-medium text-zinc-950 hover:bg-white"
              >
                Compare in Arena
              </button>
            </div>
          </div>

          <p className="text-[14px] leading-relaxed text-zinc-200">{out.summary}</p>

          {out.key_findings && out.key_findings.length > 0 && (
            <ul className="space-y-1.5 border-l border-zinc-700/80 pl-3.5 text-[12.5px] leading-relaxed text-zinc-400">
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
                    className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-[#0d0d0f] px-2 py-0.5 font-mono text-[10px] text-sky-400 hover:border-zinc-700 hover:text-sky-300"
                  >
                    <ExternalLink className="h-2.5 w-2.5" />
                    {formatCitationLabel(c)}
                  </a>
                ) : (
                  <span key={idx} className="rounded border border-zinc-800 bg-[#0d0d0f] px-2 py-0.5 font-mono text-[10px] text-zinc-400">
                    {c}
                  </span>
                );
              })}
            </div>
          )}
        </article>
      )}
    </div>
  );
}
