"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  FileCode2,
  Loader2,
  MessageSquarePlus,
  Play,
  Workflow,
} from "lucide-react";
import { api } from "@/lib/api";
import { formatCitationLabel, resolveCitationUrl } from "@/lib/citations";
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

  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold tracking-[-0.01em] text-zinc-100">Playground</h2>
            <p className="mt-0.5 text-xs text-zinc-500">
              Run prompts against live Wikipedia, arXiv, GitHub, Hacker News, and safe AST math. Steps stream over SSE and persist for replay.
            </p>
          </div>
          {chatTurns.length > 0 && (
            <button
              onClick={onNewChat}
              className="inline-flex items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
            >
              <MessageSquarePlus className="h-3 w-3" /> New thread ({chatTurns.length})
            </button>
          )}
        </div>

        {config && (
          <div className="mt-3.5 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4">
            {config.presets.map((p) => {
              const isAttack = p.chaos_rules.length > 0;
              return (
                <button
                  key={p.id}
                  onClick={() => selectPreset(p)}
                  className={`rounded-md border px-3 py-2.5 text-left transition ${
                    isAttack
                      ? "border-amber-500/25 bg-amber-500/[0.04] hover:border-amber-500/40 hover:bg-amber-500/[0.08]"
                      : "border-zinc-800 bg-[#0c0c0e] hover:border-zinc-700 hover:bg-zinc-900/70"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className={`text-xs font-medium ${isAttack ? "text-amber-300" : "text-zinc-200"}`}>{p.title}</span>
                    {isAttack && <AlertTriangle className="h-3 w-3 shrink-0 text-amber-400" />}
                  </div>
                  <p className="mt-1 line-clamp-2 text-[11px] leading-snug text-zinc-500">{p.subtitle}</p>
                </button>
              );
            })}
          </div>
        )}

        <div className="mt-3.5 space-y-2.5">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            rows={2}
            placeholder={
              chatTurns.length > 0
                ? "Ask a follow-up in this thread…"
                : "Ask a question requiring live web tools or math…"
            }
            className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-3 py-2 text-[13px] text-zinc-100 placeholder:text-zinc-600 focus:border-zinc-600 focus:outline-none"
          />

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 font-mono text-[11px] text-zinc-200 focus:border-zinc-600 focus:outline-none"
              >
                {(config?.models || ["gemini-3.5-flash-lite"]).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
              <button
                onClick={() => setShowPrompt((s) => !s)}
                className="rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
              >
                {showPrompt ? "Hide prompt" : "System prompt"}
              </button>
              {chaosRules.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-300">
                  <AlertTriangle className="h-3 w-3" /> {chaosRules[0].fault}
                  <button onClick={() => setChaosRules([])} className="ml-1 text-amber-200 underline hover:text-white">
                    clear
                  </button>
                </span>
              )}
            </div>

            <button
              disabled={busy || !question.trim()}
              onClick={() => {
                onRun({
                  question,
                  systemPrompt: systemPrompt || config?.default_system_prompt || "",
                  model,
                  versionTag: chatTurns.length > 0 ? `chat-turn-${chatTurns.length + 1}` : versionTag || "live-research",
                  chaosRules,
                  isFollowUp: chatTurns.length > 0,
                });
                if (chatTurns.length > 0) setQuestion("");
              }}
              className="inline-flex items-center gap-1.5 rounded-md bg-zinc-100 px-3.5 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white disabled:opacity-40"
            >
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3 w-3 fill-current" />}
              {busy ? "Running…" : chatTurns.length > 0 ? "Send follow-up" : "Run"}
            </button>
          </div>

          {showPrompt && (
            <textarea
              value={systemPrompt || config?.default_system_prompt || ""}
              onChange={(e) => setSystemPrompt(e.target.value)}
              rows={3}
              className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] p-2.5 font-mono text-[11px] text-zinc-300 focus:border-zinc-600 focus:outline-none"
            />
          )}
        </div>
      </div>

      {timeline.length > 0 && (
        <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-3.5">
          <div className="mb-2.5 flex items-center gap-2 text-[11px] font-medium text-zinc-400">
            <span className={`h-1.5 w-1.5 rounded-full ${busy ? "animate-pulse bg-emerald-400" : "bg-zinc-500"}`} />
            {busy ? "Execution stream" : "Executed spans"}
          </div>
          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 xl:grid-cols-3">
            {timeline.map((step) => {
              const done = step.event === "span_end";
              const isErr = step.status === "error";
              const hasChaos = (step.chaos_applied || []).length > 0;
              return (
                <div
                  key={step.span_id}
                  className={`flex items-center justify-between gap-2 rounded-md border px-2.5 py-2 text-xs ${
                    isErr
                      ? "border-red-500/30 bg-red-500/[0.06]"
                      : hasChaos
                        ? "border-amber-500/30 bg-amber-500/[0.06]"
                        : "border-zinc-800/80 bg-[#0c0c0e]"
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    {done ? (
                      <CheckCircle2 className={`h-3.5 w-3.5 shrink-0 ${isErr ? "text-red-400" : "text-emerald-500"}`} />
                    ) : (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-zinc-400" />
                    )}
                    <div className="min-w-0">
                      <div className="truncate font-mono text-[11px] font-medium text-zinc-200">{step.name}</div>
                      <div className="font-mono text-[10px] text-zinc-500">{step.span_type}</div>
                    </div>
                  </div>
                  <div className="shrink-0 text-right font-mono text-[10px] text-zinc-400 tabular-nums">
                    {done ? `${(step.latency_ms || 0).toFixed(0)}ms` : "running"}
                    {(step.tokens_in || 0) + (step.tokens_out || 0) > 0 && (
                      <div className="text-zinc-500">{(step.tokens_in || 0) + (step.tokens_out || 0)}t</div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {chatTurns.length > 1 && (
        <div className="space-y-2 rounded-lg border border-zinc-800/90 bg-[#111113] p-3.5">
          <div className="text-[11px] font-medium text-zinc-400">Thread · {chatTurns.length} traces</div>
          <div className="divide-y divide-zinc-800/60">
            {chatTurns.map((t, idx) => (
              <div key={t.trace_id} className="py-2 first:pt-0 last:pb-0 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-zinc-200">
                    <span className="mr-1.5 font-mono text-[10px] text-zinc-500">#{idx + 1}</span>
                    {t.question}
                  </span>
                  <button
                    onClick={() => onOpenDag(t.trace_id)}
                    className="shrink-0 rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 font-mono text-[10px] text-zinc-400 tabular-nums hover:border-zinc-700 hover:text-zinc-200"
                  >
                    {t.tokens}t · {t.latency_ms.toFixed(0)}ms
                  </button>
                </div>
                <p className="mt-0.5 line-clamp-2 text-[11px] text-zinc-500">{t.answer}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {lastRun && out && (
        <div className="space-y-3 rounded-lg border border-zinc-800/90 bg-[#111113] p-4">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/70 pb-3">
            <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] tabular-nums">
              <span className="font-semibold text-zinc-100">{lastRun.trace.version_tag}</span>
              <span className="text-zinc-600">{lastRun.trace.id}</span>
              <span className="text-zinc-500">·</span>
              <span className="text-zinc-400">
                {lastRun.trace.span_count}sp · {lastRun.trace.total_latency_ms.toFixed(0)}ms ·{" "}
                {lastRun.trace.total_tokens_in + lastRun.trace.total_tokens_out}t
              </span>
              {lastRun.cost && (
                <span className="text-zinc-500">· est. ${lastRun.cost.estimated_usd.toFixed(5)}</span>
              )}
              {out.injection_flagged ? (
                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-sans text-[10px] font-medium text-amber-300">
                  injection flagged
                </span>
              ) : (
                <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 font-sans text-[10px] font-medium text-emerald-400">
                  clean
                </span>
              )}
            </div>

            <div className="flex flex-wrap gap-1.5">
              <a
                href={api.reportUrl(lastRun.trace.id)}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
              >
                <FileCode2 className="h-3 w-3" /> HTML
              </a>
              <button
                onClick={() => onOpenDag(lastRun.trace.id)}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
              >
                <Workflow className="h-3 w-3" /> Inspect trace
              </button>
              <button
                onClick={() => onSendToArena(lastRun.trace.id)}
                className="inline-flex items-center gap-1 rounded-md bg-zinc-100 px-2.5 py-1 text-[11px] font-medium text-zinc-950 hover:bg-white"
              >
                Compare in Arena
              </button>
            </div>
          </div>

          <p className="text-[13px] leading-relaxed text-zinc-200">{out.summary}</p>

          {out.key_findings && out.key_findings.length > 0 && (
            <ul className="space-y-1 border-l border-zinc-700 pl-3 text-xs text-zinc-400">
              {out.key_findings.map((f, idx) => (
                <li key={idx}>{f}</li>
              ))}
            </ul>
          )}

          {out.citations && out.citations.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {out.citations.map((c, idx) => {
                const href = resolveCitationUrl(c);
                return href ? (
                  <a
                    key={idx}
                    href={href}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-[#0c0c0e] px-2 py-0.5 font-mono text-[10px] text-sky-400 hover:border-zinc-700 hover:text-sky-300"
                  >
                    <ExternalLink className="h-2.5 w-2.5" />
                    {formatCitationLabel(c)}
                  </a>
                ) : (
                  <span key={idx} className="rounded border border-zinc-800 bg-[#0c0c0e] px-2 py-0.5 font-mono text-[10px] text-zinc-400">
                    {c}
                  </span>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
