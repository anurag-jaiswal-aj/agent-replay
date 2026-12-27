"use client";

import React, { useMemo, useState } from "react";
import { Background, Controls, Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { Check, Copy } from "lucide-react";
import type { SpanDiffItem, Trace, TraceDiff } from "@/lib/types";

const CHANGE_BADGE: Record<string, string> = {
  unchanged: "bg-slate-700/40 text-slate-300",
  replayed: "bg-cyan-500/20 text-cyan-300",
  modified: "bg-amber-500/20 text-amber-300",
  added: "bg-emerald-500/20 text-emerald-300",
  removed: "bg-rose-500/20 text-rose-300",
  chaos: "bg-orange-500/25 text-orange-200",
};

const NODE_BORDER: Record<string, string> = {
  unchanged: "border-slate-600/60 bg-[#11151f]",
  replayed: "border-dashed border-cyan-400/70 bg-[#0d1924]",
  modified: "border-amber-400/80 bg-[#1c180f]",
  added: "border-emerald-400/80 bg-[#0d1c16]",
  removed: "border-dashed border-rose-500/80 bg-[#1c1014] opacity-85",
  chaos: "border-orange-400 bg-[#22150d] shadow-[0_0_16px_rgba(251,146,60,0.28)]",
};

interface DiffNodeData extends Record<string, unknown> {
  item: SpanDiffItem;
}

function DiffNode({ data }: NodeProps<Node<DiffNodeData>>) {
  const { item } = data;
  return (
    <div className={`min-w-[180px] max-w-[205px] rounded-xl border px-3 py-2 ${NODE_BORDER[item.change] || NODE_BORDER.unchanged}`}>
      <Handle type="target" position={Position.Top} className="!h-2 !w-2 !bg-slate-500" />
      <div className="flex items-center justify-between gap-2">
        <span className={`rounded px-1.5 py-0.5 font-mono text-[9px] uppercase ${CHANGE_BADGE[item.change]}`}>
          {item.change}
        </span>
        <span className="font-mono text-[9px] text-slate-400">{item.span_type}</span>
      </div>
      <div className="mt-1 truncate font-mono text-[11px] font-semibold text-white">{item.name}</div>
      <div className="mt-1 flex items-center gap-2 font-mono text-[10px] text-slate-400">
        <span>{item.latency_delta_ms >= 0 ? "+" : ""}{item.latency_delta_ms.toFixed(1)}ms</span>
        {item.token_delta !== 0 && <span>· {item.token_delta >= 0 ? "+" : ""}{item.token_delta}t</span>}
      </div>
      <Handle type="source" position={Position.Bottom} className="!h-2 !w-2 !bg-slate-500" />
    </div>
  );
}

const diffNodeTypes = { diffNode: DiffNode };

function buildDiffGraph(items: SpanDiffItem[]): { nodes: Node<DiffNodeData>[]; edges: Edge[] } {
  const nodes: Node<DiffNodeData>[] = [];
  const edges: Edge[] = [];
  const cols = 3;
  const X_GAP = 230;
  const Y_GAP = 112;

  items.forEach((item, idx) => {
    const row = Math.floor(idx / cols);
    const col = idx % cols;
    nodes.push({
      id: `diff-${idx}`,
      type: "diffNode",
      position: { x: col * X_GAP, y: row * Y_GAP },
      data: { item },
    });
    if (idx > 0) {
      const color =
        item.change === "chaos"
          ? "#fb923c"
          : item.change === "removed"
            ? "#f43f5e"
            : item.change === "replayed"
              ? "#22d3ee"
              : "#475569";
      edges.push({
        id: `de-${idx - 1}-${idx}`,
        source: `diff-${idx - 1}`,
        target: `diff-${idx}`,
        animated: item.change === "chaos",
        style: { stroke: color, strokeWidth: item.change === "chaos" ? 2 : 1.5, strokeDasharray: item.change === "removed" ? "4 4" : undefined },
      });
    }
  });
  return { nodes, edges };
}

export function DiffPanel({
  traces,
  baselineId,
  candidateId,
  diff,
  onChangeBaseline,
  onChangeCandidate,
}: {
  traces: Trace[];
  baselineId: string;
  candidateId: string;
  diff: TraceDiff | null;
  onChangeBaseline: (id: string) => void;
  onChangeCandidate: (id: string) => void;
}) {
  const graph = useMemo(() => buildDiffGraph(diff?.items || []), [diff]);
  const [copied, setCopied] = useState(false);

  const copyDiffMd = () => {
    if (!diff) return;
    const lines = [
      `## AgentReplay Trajectory Diff`,
      `- **Baseline:** \`${diff.baseline_trace_id}\` → **Candidate:** \`${diff.candidate_trace_id}\``,
      `- **DAG Edit Distance:** ${diff.dag_edit_distance} | **Similarity:** ${(diff.similarity_score * 100).toFixed(0)}% | **Replayed:** ${diff.replayed_span_count} | **Token Δ:** ${diff.token_delta >= 0 ? "+" : ""}${diff.token_delta}`,
      "",
      "| Change | Span | Latency Δ | Notes |",
      "|---|---|---:|---|",
      ...diff.items.map((it) => `| ${it.change} | \`${it.name}\` | ${it.latency_delta_ms.toFixed(1)}ms | ${it.notes.join("; ") || "—"} |`),
    ];
    navigator.clipboard.writeText(lines.join("\n")).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#1f2636] bg-[#0d1119] p-4 md:grid-cols-2">
        <label className="space-y-1 text-xs">
          <span className="text-slate-400">Baseline Trace</span>
          <select
            value={baselineId}
            onChange={(e) => onChangeBaseline(e.target.value)}
            className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 font-mono text-xs text-slate-100"
          >
            {traces.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} — {t.id} ({t.status})
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-xs">
          <span className="text-slate-400">Candidate Trace</span>
          <select
            value={candidateId}
            onChange={(e) => onChangeCandidate(e.target.value)}
            className="w-full rounded-lg border border-[#2a3449] bg-[#090c12] px-3 py-2 font-mono text-xs text-slate-100"
          >
            {traces.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} — {t.id} ({t.status})
              </option>
            ))}
          </select>
        </label>
      </div>

      {diff && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
            <MetricCard label="DAG Edit Dist" value={String(diff.dag_edit_distance)} />
            <MetricCard label="Similarity" value={`${(diff.similarity_score * 100).toFixed(0)}%`} highlight="cyan" />
            <MetricCard label="Replayed" value={String(diff.replayed_span_count)} highlight="emerald" />
            <MetricCard label="Live Spans" value={String(diff.live_span_count)} />
            <MetricCard label="Token Δ" value={`${diff.token_delta >= 0 ? "+" : ""}${diff.token_delta}`} />
            <MetricCard label="Latency Δ" value={`${diff.latency_delta_ms >= 0 ? "+" : ""}${diff.latency_delta_ms.toFixed(1)}ms`} />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Visual Diff DAG</span>
            <button
              onClick={copyDiffMd}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a3449] bg-[#131823] px-2.5 py-1 text-[11px] text-slate-200 hover:bg-[#1c2333]"
            >
              {copied ? <Check className="h-3 w-3 text-emerald-300" /> : <Copy className="h-3 w-3" />}
              {copied ? "Copied Markdown" : "Copy Diff Report"}
            </button>
          </div>
          <div className="h-[300px] w-full min-w-0 overflow-hidden rounded-xl border border-[#1f2636] bg-[#0b0e15]">
            <ReactFlow
              key={`${baselineId}-${candidateId}`}
              nodes={graph.nodes}
              edges={graph.edges}
              nodeTypes={diffNodeTypes}
              fitView
              fitViewOptions={{ padding: 0.25 }}
              proOptions={{ hideAttribution: true }}
            >
              <Background color="#1e2433" gap={20} size={1} />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>

          <div className="overflow-x-auto rounded-xl border border-[#1f2636] bg-[#0d1119]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#1f2636] bg-[#111622] text-[11px] uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="px-4 py-2.5">Change</th>
                  <th className="px-4 py-2.5">Span</th>
                  <th className="px-4 py-2.5">Baseline Output</th>
                  <th className="px-4 py-2.5">Candidate Output / Error</th>
                  <th className="px-4 py-2.5">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a2030]">
                {diff.items.map((item, idx) => (
                  <tr key={idx} className="align-top hover:bg-[#131926]">
                    <td className="px-4 py-3">
                      <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] uppercase ${CHANGE_BADGE[item.change]}`}>
                        {item.change}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-mono font-semibold text-slate-100">{item.name}</div>
                      <div className="text-[10px] text-slate-500">{item.span_type}</div>
                    </td>
                    <td className="max-w-[260px] px-4 py-3">
                      <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-[#090c12] p-2 text-[10px] text-slate-400">
                        {item.baseline_error || JSON.stringify(item.baseline_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="max-w-[260px] px-4 py-3">
                      <pre
                        className={`max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-[#090c12] p-2 text-[10px] ${
                          item.candidate_error ? "text-red-300" : item.change === "chaos" ? "text-orange-200" : "text-emerald-200"
                        }`}
                      >
                        {item.candidate_error || JSON.stringify(item.candidate_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="px-4 py-3 text-[11px] text-slate-400">{item.notes.join("; ") || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

function MetricCard({ label, value, highlight }: { label: string; value: string; highlight?: "cyan" | "emerald" }) {
  const color = highlight === "cyan" ? "text-cyan-300" : highlight === "emerald" ? "text-emerald-300" : "text-white";
  return (
    <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-3">
      <div className="text-[10px] uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`mt-1 font-mono text-lg font-semibold ${color}`}>{value}</div>
    </div>
  );
}
