"use client";

import React, { useState } from "react";
import { Check, Copy, X } from "lucide-react";
import type { DiagnosisResult } from "@/lib/types";

const SEV_STYLE: Record<string, string> = {
  low: "bg-emerald-500/10 text-emerald-400",
  medium: "bg-amber-500/10 text-amber-400",
  high: "bg-amber-500/15 text-amber-300",
  critical: "bg-red-500/15 text-red-400",
};

export function DiagnosisCard({
  diagnosis,
  onClose,
  onTestFixInArena,
}: {
  diagnosis: DiagnosisResult;
  onClose: () => void;
  onTestFixInArena: (suggestedPrompt: string) => void;
}) {
  const [copied, setCopied] = useState(false);
  const copyGuardrail = () => {
    navigator.clipboard.writeText(diagnosis.suggested_guardrail_code).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="space-y-3 rounded-lg border border-zinc-700/80 bg-[#111113] p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-semibold text-zinc-100">Root-cause diagnosis</span>
          <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] uppercase ${SEV_STYLE[diagnosis.severity]}`}>
            {diagnosis.severity}
          </span>
          <span className="rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">
            {diagnosis.mode}
            {diagnosis.cached ? " · cached" : ""}
          </span>
        </div>
        <button onClick={onClose} className="rounded p-1 text-zinc-500 hover:bg-zinc-800 hover:text-zinc-200">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <p className="text-[13px] leading-relaxed text-zinc-200">{diagnosis.plain_english_summary}</p>

      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
        <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2.5">
          <div className="text-[10px] uppercase tracking-wide text-zinc-500">Culprit span</div>
          <div className="mt-0.5 font-mono font-medium text-amber-300">{diagnosis.culprit_span}</div>
          <div className="mt-1 text-[11px] text-zinc-400">{diagnosis.root_cause}</div>
        </div>
        <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2.5">
          <div className="text-[10px] uppercase tracking-wide text-zinc-500">Recommended fix</div>
          <div className="mt-1 text-[11px] text-zinc-300">{diagnosis.fix_summary}</div>
        </div>
      </div>

      <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="text-[10px] uppercase tracking-wide text-zinc-500">Guardrail snippet</div>
          <button
            onClick={copyGuardrail}
            className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[10px] text-zinc-300 hover:bg-zinc-800 hover:text-zinc-100"
          >
            {copied ? <Check className="h-2.5 w-2.5 text-emerald-400" /> : <Copy className="h-2.5 w-2.5" />}
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
        <pre className="mt-1.5 max-h-24 overflow-auto whitespace-pre-wrap break-all font-mono text-[10px] text-zinc-300">
          {diagnosis.suggested_guardrail_code}
        </pre>
      </div>

      <div className="flex justify-end">
        <button
          onClick={() => onTestFixInArena(diagnosis.suggested_system_prompt)}
          className="rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 hover:bg-white"
        >
          Test prompt in Arena
        </button>
      </div>
    </div>
  );
}
