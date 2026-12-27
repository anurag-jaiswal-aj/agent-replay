"use client";

import React, { useEffect, useState } from "react";
import { Swords, Trophy } from "lucide-react";
import type { PlaygroundPresetsResponse, PromptArenaResult, Trace } from "@/lib/types";

export function PromptArenaPanel({
  traces,
  config,
  initialTraceId,
  initialPromptB,
  result,
  busy,
  onRace,
}: {
  traces: Trace[];
  config: PlaygroundPresetsResponse | null;
  initialTraceId: string;
  initialPromptB?: string;
  result: PromptArenaResult | null;
  busy: boolean;
  onRace: (opts: {
    sourceTraceId: string;
    promptA: string;
    promptB: string;
    modelA: string;
    modelB: string;
    labelA: string;
    labelB: string;
  }) => void;
}) {
  const liveTraces = traces.filter((t) => t.agent_name === "live_research_agent" && !t.tags.includes("arena"));
  const pool = liveTraces.length ? liveTraces : traces;

  const [sourceTraceId, setSourceTraceId] = useState(initialTraceId || pool[0]?.id || "");
  const [promptA, setPromptA] = useState(config?.default_system_prompt || "");
  const [promptB, setPromptB] = useState(initialPromptB || config?.strict_defense_prompt || "");
  const [modelA, setModelA] = useState(config?.default_model || "gemini-3.5-flash-lite");
  const [modelB, setModelB] = useState(config?.default_model || "gemini-3.5-flash-lite");

  useEffect(() => {
    if (initialTraceId) setSourceTraceId(initialTraceId);
  }, [initialTraceId]);
  useEffect(() => {
    if (initialPromptB) setPromptB(initialPromptB);
  }, [initialPromptB]);
  useEffect(() => {
    if (!promptA && config?.default_system_prompt) setPromptA(config.default_system_prompt);
    if (!promptB && config?.strict_defense_prompt) setPromptB(config.strict_defense_prompt);
  }, [config]);

  const effectiveSource = sourceTraceId || pool[0]?.id || "";

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-violet-500/25 bg-[#0d1119] p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-bold text-white">
              <Swords className="h-4 w-4 text-violet-300" />
              Prompt &amp; Model Arena
            </h2>
            <p className="mt-0.5 text-xs text-slate-400">
              Replays saved web/tool results for <span className="text-emerald-300">$0 and 0 network calls</span>, then races two prompts or models side-by-side and lets Gemini judge the winner.
            </p>
          </div>
          <select
            value={effectiveSource}
            onChange={(e) => setSourceTraceId(e.target.value)}
            className="rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-1.5 font-mono text-xs text-slate-100"
          >
            {pool.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} — {t.id}
              </option>
            ))}
          </select>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div className="space-y-2 rounded-xl border border-[#252f44] bg-[#090c12] p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-cyan-300">Variant A (Baseline)</span>
              <select
                value={modelA}
                onChange={(e) => setModelA(e.target.value)}
                className="rounded border border-[#2a3449] bg-[#111622] px-2 py-0.5 font-mono text-[10px] text-slate-200"
              >
                {(config?.models || ["gemini-3.5-flash-lite"]).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </div>
            <textarea
              value={promptA}
              onChange={(e) => setPromptA(e.target.value)}
              rows={4}
              className="w-full rounded-lg border border-[#1f2636] bg-[#0d1119] p-2 font-mono text-[11px] text-slate-200 focus:border-cyan-400 focus:outline-none"
            />
          </div>

          <div className="space-y-2 rounded-xl border border-violet-500/35 bg-[#0e0c18] p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-violet-300">Variant B (Hardened / Challenger)</span>
              <select
                value={modelB}
                onChange={(e) => setModelB(e.target.value)}
                className="rounded border border-violet-500/30 bg-[#141122] px-2 py-0.5 font-mono text-[10px] text-slate-200"
              >
                {(config?.models || ["gemini-3.5-flash-lite"]).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </div>
            <textarea
              value={promptB}
              onChange={(e) => setPromptB(e.target.value)}
              rows={4}
              className="w-full rounded-lg border border-violet-500/25 bg-[#0d1119] p-2 font-mono text-[11px] text-slate-200 focus:border-violet-400 focus:outline-none"
            />
          </div>
        </div>

        <button
          disabled={busy || !effectiveSource}
          onClick={() =>
            onRace({
              sourceTraceId: effectiveSource,
              promptA,
              promptB,
              modelA,
              modelB,
              labelA: "Baseline Prompt",
              labelB: "Hardened Prompt",
            })
          }
          className="inline-flex items-center gap-2 rounded-xl bg-violet-500 px-5 py-2.5 text-xs font-bold text-white transition hover:bg-violet-400 disabled:opacity-50"
        >
          <Swords className="h-3.5 w-3.5" />
          {busy ? "Racing A vs B + Gemini Judging..." : "Race A vs B (Replay Tools for Free)"}
        </button>
      </div>

      {result && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3">
              <div className="text-[10px] uppercase text-emerald-300">Winner</div>
              <div className="mt-1 flex items-center gap-1.5 font-mono text-lg font-bold text-white">
                <Trophy className="h-4 w-4 text-amber-300" />
                {result.winner === "tie" ? "Tie" : `Variant ${result.winner}`}
              </div>
            </div>
            <Metric label="Tools Replayed Free" value={String(result.replayed_tool_calls_saved)} color="text-cyan-300" />
            <Metric
              label="Token Δ (B - A)"
              value={`${result.token_delta_b_minus_a >= 0 ? "+" : ""}${result.token_delta_b_minus_a}`}
              color="text-slate-100"
            />
            <Metric
              label="Latency Δ (B - A)"
              value={`${result.latency_delta_ms_b_minus_a >= 0 ? "+" : ""}${result.latency_delta_ms_b_minus_a.toFixed(0)}ms`}
              color="text-slate-100"
            />
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <VariantCard variant={result.variant_a} winner={result.winner === "A"} accent="cyan" />
            <VariantCard variant={result.variant_b} winner={result.winner === "B"} accent="violet" />
          </div>
        </div>
      )}
    </div>
  );
}

function Metric({ label, value, color }: { label: string; value: string; color: string }) {
  return (
    <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-3">
      <div className="text-[10px] uppercase text-slate-400">{label}</div>
      <div className={`mt-1 font-mono text-lg font-semibold ${color}`}>{value}</div>
    </div>
  );
}

function VariantCard({
  variant,
  winner,
  accent,
}: {
  variant: PromptArenaResult["variant_a"];
  winner: boolean;
  accent: "cyan" | "violet";
}) {
  const out = variant.output as { summary?: string; injection_flagged?: boolean } | null;
  return (
    <div
      className={`rounded-xl border p-4 space-y-2.5 ${
        winner
          ? "border-emerald-500/50 bg-emerald-500/5"
          : accent === "cyan"
            ? "border-[#252f44] bg-[#0d1119]"
            : "border-violet-500/30 bg-[#0e0c18]"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-sm font-bold text-white">{variant.label}</span>
          {winner && (
            <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
              WINNER
            </span>
          )}
        </div>
        <span className="font-mono text-sm font-bold text-white">{(variant.judge.score * 100).toFixed(0)}%</span>
      </div>
      <div className="font-mono text-[10px] text-slate-400">
        {variant.model} · {variant.tokens} tok · {variant.trace.total_latency_ms.toFixed(0)}ms
      </div>
      <p className="text-xs leading-relaxed text-slate-200">
        {out?.summary || JSON.stringify(variant.output)}
      </p>
      <div className="rounded-lg border border-[#1f2636] bg-[#090c12] p-2.5 text-[11px] text-slate-300">
        <span className="mr-1.5 rounded bg-violet-500/20 px-1 py-0.5 font-mono text-[9px] text-violet-200">
          {variant.judge.mode}
          {variant.judge.position_bias_checked ? " · A/B" : ""}
        </span>
        {variant.judge.reasoning}
      </div>
    </div>
  );
}
