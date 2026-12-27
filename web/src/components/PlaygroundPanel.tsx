"use client";

import React, { useState } from "react";
import { AlertTriangle, ExternalLink, Play, ShieldCheck, Sparkles, Swords, Workflow } from "lucide-react";
import type { PlaygroundPreset, PlaygroundPresetsResponse, TraceDetail } from "@/lib/types";

export function PlaygroundPanel({
  config,
  lastRun,
  busy,
  onRun,
  onOpenDag,
  onSendToArena,
}: {
  config: PlaygroundPresetsResponse | null;
  lastRun: TraceDetail | null;
  busy: boolean;
  onRun: (opts: {
    question: string;
    systemPrompt: string;
    model: string;
    versionTag: string;
    chaosRules: PlaygroundPreset["chaos_rules"];
  }) => void;
  onOpenDag: (traceId: string) => void;
  onSendToArena: (traceId: string) => void;
}) {
  const [question, setQuestion] = useState(
    "Compare the GitHub stars, forks, open issues, and license of fastapi/fastapi and django/django."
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

  const out = (lastRun?.trace.final_output || null) as {
    summary?: string;
    key_findings?: string[];
    citations?: string[];
    injection_flagged?: boolean;
    confidence?: number;
    mode?: string;
  } | null;

  return (
    <div className="space-y-4">
      {/* Hero Banner */}
      <div className="rounded-2xl border border-cyan-500/25 bg-gradient-to-br from-[#0e1624] via-[#0c121e] to-[#111526] p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-2xl">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
              <Sparkles className="h-3 w-3" /> Real Gemini AI + Live Web Tools (Wikipedia · arXiv · GitHub · HN · Math)
            </div>
            <h2 className="mt-2 text-lg font-bold text-white">Live AI Agent Playground</h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-300">
              Ask any real question below. Gemini plans which live web tools to call in parallel, scans results for hidden
              prompt-injection attacks, writes a cited answer, and records every single step into AgentReplay so you can
              rewind, crash-test, diagnose, or race two prompts for free.
            </p>
          </div>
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
            placeholder="Ask a real question that needs live Wikipedia, arXiv, GitHub, Hacker News, or math..."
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
              onClick={() =>
                onRun({
                  question,
                  systemPrompt: systemPrompt || config?.default_system_prompt || "",
                  model,
                  versionTag: versionTag || "live-research",
                  chaosRules,
                })
              }
              className="inline-flex items-center gap-2 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {busy ? "Running Real Gemini Agent..." : "Run Real Gemini Agent"}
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

      {/* Live Output Card */}
      {lastRun && out && (
        <div className="rounded-2xl border border-[#1f2636] bg-[#0d1119] p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs font-semibold text-white">{lastRun.trace.version_tag}</span>
              <span className="font-mono text-[11px] text-slate-500">{lastRun.trace.id}</span>
              <span className="rounded bg-cyan-500/15 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                {lastRun.trace.span_count} steps · {lastRun.trace.total_latency_ms.toFixed(0)}ms ·{" "}
                {lastRun.trace.total_tokens_in + lastRun.trace.total_tokens_out} tok
              </span>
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
                <Swords className="h-3.5 w-3.5" /> Race 2 Prompts on This Run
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
              {out.citations.map((c, idx) =>
                c.startsWith("http") ? (
                  <a
                    key={idx}
                    href={c}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 rounded-md border border-[#2a3449] bg-[#111622] px-2 py-1 font-mono text-[10px] text-sky-300 hover:border-sky-400/50"
                  >
                    <ExternalLink className="h-2.5 w-2.5" />
                    {c.replace(/^https?:\/\//, "").slice(0, 48)}
                  </a>
                ) : (
                  <span key={idx} className="rounded-md border border-[#2a3449] bg-[#111622] px-2 py-1 font-mono text-[10px] text-slate-300">
                    {c}
                  </span>
                )
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
