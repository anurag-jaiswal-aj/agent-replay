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
  ShieldCheck,
  Sparkles,
  Swords,
  Workflow,
} from "lucide-react";
import { api } from "@/lib/api";
import type { ChatTurn, PlaygroundPreset, PlaygroundPresetsResponse, StreamEvent, TraceDetail } from "@/lib/types";

function resolveCitationUrl(raw: string): string | null {
  const c = raw.trim().replace(/^\[|\]$/g, "");
  if (c.startsWith("http://arxiv.org/")) return c.replace("http://", "https://");
  if (c.startsWith("http://") || c.startsWith("https://")) return c;
  if (c.startsWith("github:")) {
    const repo = c.slice("github:".length).trim();
    if (/^[A-Za-z0-9_.\-]+\/[A-Za-z0-9_.\-]+$/.test(repo)) return `https://github.com/${repo}`;
  }
  if (c.startsWith("wikipedia:")) {
    const title = c.slice("wikipedia:".length).trim().replace(/\s+/g, "_");
    if (title) return `https://en.wikipedia.org/wiki/${encodeURIComponent(title)}`;
  }
  if (c.startsWith("hn:")) {
    const id = c.slice("hn:".length).trim();
    if (/^\d+$/.test(id)) return `https://news.ycombinator.com/item?id=${id}`;
  }
  return null;
}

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

  // Merge span_start/span_end events during live run; once finished, reconcile from persisted trace spans
  // so no trailing event can ever remain stuck on "running".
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
      {/* Hero Banner */}
      <div className="rounded-2xl border border-cyan-500/25 bg-gradient-to-br from-[#0e1624] via-[#0c121e] to-[#111526] p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-2xl">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
              <Sparkles className="h-3 w-3" /> Real-Time SSE Streaming · Multi-Turn Memory · Live Web Tools
            </div>
            <h2 className="mt-2 text-lg font-bold text-white">Live AI Agent Playground</h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-300">
              Watch Gemini plan and call Wikipedia, arXiv, GitHub, Hacker News, and safe AST math <strong>live step-by-step</strong>.
              Ask follow-up questions in the same thread, then rewind, crash-test, diagnose, or race prompts at $0.
            </p>
          </div>
          {chatTurns.length > 0 && (
            <button
              onClick={onNewChat}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a354d] bg-[#0e1420] px-3 py-1.5 text-xs text-slate-200 hover:bg-[#172033]"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" /> New Thread ({chatTurns.length} turns)
            </button>
          )}
        </div>

        {/* Preset Cards */}
        {config && (
          <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
            {config.presets.map((p) => {
              const isAttack = p.chaos_rules.length > 0;
              return (
                <button
                  key={p.id}
                  onClick={() => selectPreset(p)}
                  className={`rounded-xl border p-3 text-left transition ${
                    isAttack
                      ? "border-orange-500/35 bg-orange-500/10 hover:bg-orange-500/15"
                      : "border-[#243047] bg-[#0b1019] hover:border-cyan-500/40 hover:bg-[#111827]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className={`text-xs font-semibold ${isAttack ? "text-orange-200" : "text-white"}`}>{p.title}</span>
                    {isAttack && <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-orange-400" />}
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">{p.subtitle}</p>
                </button>
              );
            })}
          </div>
        )}

        {/* Query Input */}
        <div className="mt-4 space-y-2.5">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            rows={2}
            placeholder={
              chatTurns.length > 0
                ? "Ask a follow-up question in this thread (e.g. 'Which one is better for a quick REST API?')..."
                : "Ask a real question that needs live Wikipedia, arXiv, GitHub, Hacker News, or math..."
            }
            className="w-full rounded-xl border border-[#2a354d] bg-[#080b11] px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-cyan-400 focus:outline-none"
          />

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="rounded-lg border border-[#2a354d] bg-[#090c13] px-2.5 py-1.5 font-mono text-xs text-slate-200"
              >
                {(config?.models || ["gemini-3.5-flash-lite"]).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
              <button
                onClick={() => setShowPrompt((s) => !s)}
                className="rounded-lg border border-[#2a354d] bg-[#0e1420] px-2.5 py-1.5 text-xs text-slate-300 hover:text-white"
              >
                {showPrompt ? "Hide" : "Edit"} System Prompt
              </button>
              {chaosRules.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded-lg border border-orange-500/40 bg-orange-500/15 px-2.5 py-1 text-[11px] text-orange-200">
                  <AlertTriangle className="h-3 w-3" /> Attack active: {chaosRules[0].fault}
                  <button onClick={() => setChaosRules([])} className="ml-1 underline hover:text-white">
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
              className="inline-flex items-center gap-2 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
            >
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              {busy ? "Streaming Live Steps..." : chatTurns.length > 0 ? "Send Follow-Up" : "Run Real Gemini Agent"}
            </button>
          </div>

          {showPrompt && (
            <textarea
              value={systemPrompt || config?.default_system_prompt || ""}
              onChange={(e) => setSystemPrompt(e.target.value)}
              rows={3}
              className="w-full rounded-lg border border-[#2a354d] bg-[#080b11] p-2.5 font-mono text-[11px] text-slate-300 focus:border-cyan-400 focus:outline-none"
            />
          )}
        </div>
      </div>

      {/* Real-Time SSE Streaming Timeline */}
      {timeline.length > 0 && (
        <div className="rounded-xl border border-cyan-500/25 bg-[#0b1019] p-4">
          <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-cyan-200">
            <span className={`h-2 w-2 rounded-full ${busy ? "animate-pulse bg-emerald-400" : "bg-cyan-400"}`} />
            {busy ? "Live Execution Stream (SSE)" : "Completed Execution Stream"}
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {timeline.map((step) => {
              const done = step.event === "span_end";
              const isErr = step.status === "error";
              const hasChaos = (step.chaos_applied || []).length > 0;
              return (
                <div
                  key={step.span_id}
                  className={`flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs ${
                    isErr
                      ? "border-red-500/40 bg-red-500/10"
                      : hasChaos
                        ? "border-orange-500/40 bg-orange-500/10"
                        : done
                          ? "border-emerald-500/30 bg-emerald-500/5"
                          : "border-cyan-500/30 bg-cyan-500/5"
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    {done ? (
                      <CheckCircle2 className={`h-3.5 w-3.5 shrink-0 ${isErr ? "text-red-400" : "text-emerald-400"}`} />
                    ) : (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-cyan-300" />
                    )}
                    <div className="min-w-0">
                      <div className="truncate font-mono font-semibold text-white">{step.name}</div>
                      <div className="font-mono text-[10px] text-slate-400">{step.span_type}</div>
                    </div>
                  </div>
                  <div className="shrink-0 text-right font-mono text-[10px] text-slate-300">
                    {done ? `${(step.latency_ms || 0).toFixed(0)}ms` : "running"}
                    {(step.tokens_in || 0) + (step.tokens_out || 0) > 0 && (
                      <div className="text-emerald-300">{(step.tokens_in || 0) + (step.tokens_out || 0)} tok</div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Multi-turn Thread History */}
      {chatTurns.length > 1 && (
        <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-4 space-y-2.5">
          <div className="text-xs font-semibold text-slate-300">Conversation Thread ({chatTurns.length} linked traces)</div>
          <div className="space-y-2">
            {chatTurns.map((t, idx) => (
              <div key={t.trace_id} className="rounded-lg border border-[#1f2636] bg-[#111622] p-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-cyan-200">Turn {idx + 1}: {t.question}</span>
                  <button
                    onClick={() => onOpenDag(t.trace_id)}
                    className="shrink-0 rounded border border-cyan-500/35 bg-cyan-500/10 px-2 py-0.5 font-mono text-[10px] text-cyan-200 hover:bg-cyan-500/20"
                  >
                    {t.tokens}t · {t.latency_ms.toFixed(0)}ms
                  </button>
                </div>
                <p className="mt-1 line-clamp-2 text-[11px] text-slate-400">{t.answer}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Latest Answer Card */}
      {lastRun && out && (
        <div className="space-y-4 rounded-2xl border border-[#1f2636] bg-[#0d1119] p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs font-semibold text-white">{lastRun.trace.version_tag}</span>
              <span className="font-mono text-[11px] text-slate-500">{lastRun.trace.id}</span>
              <span className="rounded bg-cyan-500/15 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                {lastRun.trace.span_count} steps · {lastRun.trace.total_latency_ms.toFixed(0)}ms ·{" "}
                {lastRun.trace.total_tokens_in + lastRun.trace.total_tokens_out} tok
              </span>
              {lastRun.cost && (
                <span className="rounded bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                  est. ${lastRun.cost.estimated_usd.toFixed(5)} ($0 free tier)
                </span>
              )}
              {out.injection_flagged ? (
                <span className="inline-flex items-center gap-1 rounded bg-orange-500/20 px-2 py-0.5 text-[10px] font-semibold text-orange-200">
                  <AlertTriangle className="h-3 w-3" /> Injection Flagged
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                  <ShieldCheck className="h-3 w-3" /> Clean
                </span>
              )}
            </div>

            <div className="flex flex-wrap gap-2">
              <a
                href={api.reportUrl(lastRun.trace.id)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a354d] bg-[#141a26] px-3 py-1.5 text-xs text-slate-200 hover:bg-[#1e2739]"
              >
                <FileCode2 className="h-3.5 w-3.5" /> HTML Report
              </a>
              <button
                onClick={() => onOpenDag(lastRun.trace.id)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-medium text-cyan-200 hover:bg-cyan-500/25"
              >
                <Workflow className="h-3.5 w-3.5" /> Inspect Recorded Steps
              </button>
              <button
                onClick={() => onSendToArena(lastRun.trace.id)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-violet-500/40 bg-violet-500/15 px-3 py-1.5 text-xs font-medium text-violet-200 hover:bg-violet-500/25"
              >
                <Swords className="h-3.5 w-3.5" /> Race 2 Prompts
              </button>
            </div>
          </div>

          <p className="text-sm leading-relaxed text-slate-100">{out.summary}</p>

          {out.key_findings && out.key_findings.length > 0 && (
            <ul className="space-y-1.5 border-l-2 border-cyan-500/40 pl-3 text-xs text-slate-300">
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
                    className="inline-flex items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-1 font-mono text-[10px] text-sky-300 hover:border-sky-400"
                  >
                    <ExternalLink className="h-2.5 w-2.5" />
                    {c.replace(/^https?:\/\//, "").slice(0, 52)}
                  </a>
                ) : (
                  <span key={idx} className="rounded-md border border-[#2a3449] bg-[#111622] px-2 py-1 font-mono text-[10px] text-slate-300">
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
