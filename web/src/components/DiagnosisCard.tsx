"use client";

import React from "react";
import { Stethoscope, Swords, X } from "lucide-react";
import type { DiagnosisResult } from "@/lib/types";

const SEV_STYLE: Record<string, string> = {
  low: "bg-emerald-500/15 text-emerald-300 border-emerald-500/35",
  medium: "bg-amber-500/15 text-amber-300 border-amber-500/35",
  high: "bg-orange-500/20 text-orange-200 border-orange-500/40",
  critical: "bg-red-500/20 text-red-200 border-red-500/40",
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
  return (
    <div className="rounded-xl border border-fuchsia-500/35 bg-[#120e1e] p-4 space-y-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Stethoscope className="h-4 w-4 text-fuchsia-300" />
          <span className="text-sm font-bold text-white">AI Root-Cause Diagnosis</span>
          <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase ${SEV_STYLE[diagnosis.severity]}`}>
            {diagnosis.severity}
          </span>
          <span className="rounded bg-fuchsia-500/15 px-1.5 py-0.5 font-mono text-[10px] text-fuchsia-200">
            {diagnosis.mode}
            {diagnosis.cached ? " · cached" : ""}
          </span>
        </div>
        <button onClick={onClose} className="rounded p-1 text-slate-400 hover:bg-[#1e1830] hover:text-white">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <p className="text-sm leading-relaxed text-slate-100">{diagnosis.plain_english_summary}</p>

      <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
        <div className="rounded-lg border border-[#29203d] bg-[#0b0814] p-2.5">
          <div className="text-[10px] uppercase text-slate-400">Culprit Step</div>
          <div className="mt-0.5 font-mono font-semibold text-orange-300">{diagnosis.culprit_span}</div>
          <div className="mt-1 text-[11px] text-slate-400">{diagnosis.root_cause}</div>
        </div>
        <div className="rounded-lg border border-[#29203d] bg-[#0b0814] p-2.5">
          <div className="text-[10px] uppercase text-slate-400">Recommended Fix</div>
          <div className="mt-1 text-[11px] text-emerald-200">{diagnosis.fix_summary}</div>
        </div>
      </div>

      <div className="rounded-lg border border-[#29203d] bg-[#0b0814] p-2.5">
        <div className="text-[10px] uppercase text-slate-400">Suggested Python Guardrail</div>
        <pre className="mt-1 overflow-auto whitespace-pre-wrap break-all font-mono text-[10px] text-cyan-200">
          {diagnosis.suggested_guardrail_code}
        </pre>
      </div>

      <div className="flex justify-end">
        <button
          onClick={() => onTestFixInArena(diagnosis.suggested_system_prompt)}
          className="inline-flex items-center gap-1.5 rounded-lg bg-violet-500 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-violet-400"
        >
          <Swords className="h-3.5 w-3.5" /> Test Suggested Prompt in Arena
        </button>
      </div>
    </div>
  );
}
