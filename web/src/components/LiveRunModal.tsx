"use client";

import React, { useState } from "react";
import { Play, X } from "lucide-react";

export function LiveRunModal({
  open,
  busy,
  onClose,
  onRun,
}: {
  open: boolean;
  busy: boolean;
  onClose: () => void;
  onRun: (opts: { query: string; amountHint: number; versionTag: string; fault: string }) => void;
}) {
  const [query, setQuery] = useState("I was charged twice for my Enterprise plan ($450) — please refund.");
  const [amountHint, setAmountHint] = useState(450);
  const [versionTag, setVersionTag] = useState("live-kb311-test");
  const [fault, setFault] = useState("");

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
      <div className="w-full max-w-lg rounded-2xl border border-[#263046] bg-[#0d1119] p-5 shadow-2xl">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold text-white">Run Live Demo Agent</h2>
            <p className="text-[11px] text-slate-400">
              Executes <code className="text-slate-300">support_triage_agent</code> live with async parallel fan-out, secret scrubbing, and policy branching (&gt; $250 triggers KB-311 manager sign-off).
            </p>
          </div>
          <button onClick={onClose} className="rounded-lg p-1 text-slate-400 hover:bg-[#1a2232] hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-3 text-xs">
          <label className="block space-y-1">
            <span className="text-slate-300">User Query</span>
            <textarea
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              rows={2}
              className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 text-slate-100 focus:border-cyan-400 focus:outline-none"
            />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="text-slate-300">Duplicate Charge (USD)</span>
              <input
                type="number"
                value={amountHint}
                min={1}
                onChange={(e) => setAmountHint(Number(e.target.value) || 99)}
                className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 font-mono text-slate-100 focus:border-cyan-400 focus:outline-none"
              />
            </label>
            <label className="block space-y-1">
              <span className="text-slate-300">Version Tag</span>
              <input
                value={versionTag}
                onChange={(e) => setVersionTag(e.target.value)}
                className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 font-mono text-slate-100 focus:border-cyan-400 focus:outline-none"
              />
            </label>
          </div>
          <label className="block space-y-1">
            <span className="text-slate-300">Optional Wire Chaos Fault</span>
            <select
              value={fault}
              onChange={(e) => setFault(e.target.value)}
              className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 text-slate-100 focus:border-cyan-400 focus:outline-none"
            >
              <option value="">None (clean live execution)</option>
              <option value="prompt_injection_append">prompt_injection_append on kb_retrieve</option>
              <option value="http_500">http_500 on billing_lookup</option>
              <option value="schema_field_rename">schema_field_rename on billing_lookup</option>
              <option value="timeout">timeout on billing_lookup</option>
            </select>
          </label>
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button
            onClick={onClose}
            className="rounded-lg border border-[#2a3449] bg-[#141a26] px-3.5 py-2 text-xs text-slate-300 hover:bg-[#1e2636]"
          >
            Cancel
          </button>
          <button
            disabled={busy}
            onClick={() => onRun({ query, amountHint, versionTag, fault })}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {busy ? "Running..." : "Execute & Record Trace"}
          </button>
        </div>
      </div>
    </div>
  );
}
