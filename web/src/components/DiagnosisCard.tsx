"use client";

import React, { useState } from "react";
import { Check, Copy, X } from "lucide-react";
import type { DiagnosisResult } from "@/lib/types";

const SEV_STYLE: Record<string, string> = {
  low: "border border-ok-line bg-ok-soft text-ok",
  medium: "border border-warn-line bg-warn-soft text-warn",
  high: "border border-warn-line bg-warn-soft text-warn",
  critical: "border border-err-line bg-err-soft text-err",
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
    <div className="space-y-3 rounded-lg border border-line bg-surface p-4 text-xs shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-semibold text-ink">Root-cause diagnosis</span>
          <span className={`rounded-full px-2 py-0.5 font-mono text-[10px] font-medium uppercase ${SEV_STYLE[diagnosis.severity]}`}>
            {diagnosis.severity}
          </span>
          <span className="rounded bg-subtle px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
            {diagnosis.mode}
            {diagnosis.cached ? " · cached" : ""}
          </span>
        </div>
        <button
          onClick={onClose}
          aria-label="Close diagnosis"
          className="rounded p-1 text-ink-subtle hover:bg-subtle hover:text-ink"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <p className="text-[13px] leading-relaxed text-ink">{diagnosis.plain_english_summary}</p>

      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
        <div className="rounded-md border border-line bg-canvas p-2.5">
          <div className="text-[10px] font-medium uppercase tracking-wide text-ink-subtle">Culprit span</div>
          <div className="mt-0.5 font-mono font-semibold text-warn">{diagnosis.culprit_span}</div>
          <div className="mt-1 text-[11px] text-ink-muted">{diagnosis.root_cause}</div>
        </div>
        <div className="rounded-md border border-line bg-canvas p-2.5">
          <div className="text-[10px] font-medium uppercase tracking-wide text-ink-subtle">Recommended fix</div>
          <div className="mt-1 text-[11px] text-ink">{diagnosis.fix_summary}</div>
        </div>
      </div>

      <div className="rounded-md border border-line bg-canvas p-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="text-[10px] font-medium uppercase tracking-wide text-ink-subtle">Guardrail snippet</div>
          <button
            onClick={copyGuardrail}
            className="inline-flex items-center gap-1 rounded border border-line bg-surface px-2 py-0.5 text-[10px] font-medium text-ink-muted hover:bg-subtle hover:text-ink"
          >
            {copied ? <Check className="h-2.5 w-2.5 text-ok" /> : <Copy className="h-2.5 w-2.5" />}
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
        <pre className="mt-1.5 max-h-24 overflow-auto whitespace-pre-wrap break-all font-mono text-[10px] text-ink">
          {diagnosis.suggested_guardrail_code}
        </pre>
      </div>

      <div className="flex justify-end">
        <button
          onClick={() => onTestFixInArena(diagnosis.suggested_system_prompt)}
          className="rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white hover:bg-accent-hover"
        >
          Test prompt in Arena
        </button>
      </div>
    </div>
  );
}
