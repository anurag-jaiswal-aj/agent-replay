"use client";

import React, { useEffect, useState } from "react";
import { Trophy } from "lucide-react";
import type { PlaygroundPresetsResponse, PromptArenaResult, Trace } from "@/lib/types";
import { formatDuration } from "@/lib/time";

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

  const effectiveSource = pool.some((t) => t.id === sourceTraceId) ? sourceTraceId : pool[0]?.id || "";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-ink">Prompt Arena</h1>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Replays recorded tool outputs with zero network calls, compares A vs B side-by-side, and scores both with an A/B-swapped judge.
          </p>
        </div>
        <select
          value={effectiveSource}
          onChange={(e) => setSourceTraceId(e.target.value)}
          className="rounded-md border border-line bg-surface px-3 py-1.5 font-mono text-[11.5px] text-ink focus:border-accent focus:outline-none"
        >
          {pool.map((t) => (
            <option key={t.id} value={t.id}>
              {t.version_tag} — {t.id}
            </option>
          ))}
        </select>
      </div>

      <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)] space-y-4">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-2 rounded-md border border-line bg-canvas p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-ink">Variant A · Baseline</span>
              <select
                value={modelA}
                onChange={(e) => setModelA(e.target.value)}
                className="rounded border border-line bg-surface px-2 py-0.5 font-mono text-[10.5px] text-ink"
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
              rows={5}
              className="w-full rounded-md border border-line bg-surface p-2.5 font-mono text-[11px] leading-relaxed text-ink focus:border-accent focus:outline-none"
            />
          </div>

          <div className="space-y-2 rounded-md border border-line bg-canvas p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-ink">Variant B · Challenger</span>
              <select
                value={modelB}
                onChange={(e) => setModelB(e.target.value)}
                className="rounded border border-line bg-surface px-2 py-0.5 font-mono text-[10.5px] text-ink"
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
              rows={5}
              className="w-full rounded-md border border-line bg-surface p-2.5 font-mono text-[11px] leading-relaxed text-ink focus:border-accent focus:outline-none"
            />
          </div>
        </div>

        <div className="flex justify-end">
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
            className="rounded-md bg-accent px-4 py-1.5 text-xs font-medium text-white shadow-xs transition hover:bg-accent-hover disabled:opacity-40"
          >
            {busy ? "Comparing A / B…" : "Compare A / B"}
          </button>
        </div>
      </div>

      {result && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3.5 md:grid-cols-4">
            <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
              <div className="text-[11px] font-medium text-ink-muted">Winner</div>
              <div className="mt-1 flex items-center gap-1.5 font-mono text-lg font-semibold text-ink">
                <Trophy className="h-4 w-4 text-ok" />
                {result.winner === "tie" ? "Tie" : `Variant ${result.winner}`}
              </div>
            </div>
            <Metric label="Tools replayed" value={String(result.replayed_tool_calls_saved)} />
            <Metric
              label="Token Δ (B − A)"
              value={`${result.token_delta_b_minus_a >= 0 ? "+" : ""}${result.token_delta_b_minus_a}`}
            />
            <Metric
              label="Latency Δ (B − A)"
              value={`${result.latency_delta_ms_b_minus_a >= 0 ? "+" : "-"}${formatDuration(Math.abs(result.latency_delta_ms_b_minus_a))}`}
            />
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <VariantCard variant={result.variant_a} winner={result.winner === "A"} />
            <VariantCard variant={result.variant_b} winner={result.winner === "B"} />
          </div>
        </div>
      )}
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
      <div className="text-[11px] font-medium text-ink-muted">{label}</div>
      <div className="mt-1 font-mono text-lg font-semibold text-ink tabular-nums">{value}</div>
    </div>
  );
}

function VariantCard({ variant, winner }: { variant: PromptArenaResult["variant_a"]; winner: boolean }) {
  const out = variant.output as { summary?: string; injection_flagged?: boolean } | null;
  return (
    <div
      className={`space-y-2.5 rounded-lg border bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)] ${
        winner ? "border-ok-line" : "border-line"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold text-ink">{variant.label}</span>
          {winner && (
            <span className="rounded-full border border-ok-line bg-ok-soft px-2 py-0.5 text-[10px] font-medium text-ok">
              winner
            </span>
          )}
        </div>
        <span className="font-mono text-sm font-semibold text-ink tabular-nums">
          {(variant.judge.score * 100).toFixed(0)}%
        </span>
      </div>
      <div className="font-mono text-[10.5px] text-ink-subtle tabular-nums">
        {variant.model} · {variant.tokens}t · {formatDuration(variant.trace.total_latency_ms)}
      </div>
      <p className="text-[12.5px] leading-relaxed text-ink-muted">{out?.summary || JSON.stringify(variant.output)}</p>
      <div className="rounded-md border border-line bg-canvas p-2.5 text-[11px] text-ink-muted">
        <span className="mr-1.5 rounded bg-subtle px-1.5 py-0.5 font-mono text-[9.5px] text-ink">
          {variant.judge.mode}
          {variant.judge.position_bias_checked ? " · A/B" : ""}
        </span>
        {variant.judge.reasoning}
      </div>
    </div>
  );
}
