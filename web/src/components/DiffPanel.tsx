"use client";

import React, { useMemo, useState } from "react";
import { Background, Controls, Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { Check, Copy } from "lucide-react";
import type { SpanDiffItem, Trace, TraceDiff } from "@/lib/types";

const CHANGE_BADGE: Record<string, string> = {
  unchanged: "bg-zinc-800 text-zinc-400",
  replayed: "bg-sky-500/10 text-sky-400",
  modified: "bg-amber-500/10 text-amber-400",
  added: "bg-emerald-500/10 text-emerald-400",
  removed: "bg-red-500/10 text-red-400",
  chaos: "bg-amber-500/15 text-amber-300",
};

const NODE_BORDER: Record<string, string> = {
  unchanged: "border-zinc-700/80 bg-[#141416]",
  replayed: "border-dashed border-sky-500/60 bg-[#111518]",
  modified: "border-amber-500/60 bg-[#171510]",
  added: "border-emerald-500/60 bg-[#101613]",
  removed: "border-dashed border-red-500/60 bg-[#171111] opacity-85",
  chaos: "border-amber-500/80 bg-[#19140f]",
};

interface DiffNodeData extends Record<string, unknown> {
  item: SpanDiffItem;
}

function DiffNode({ data }: NodeProps<Node<DiffNodeData>>) {
  const { item } = data;
  return (
    <div className={`min-w-[180px] max-w-[205px] rounded-md border px-3 py-2 ${NODE_BORDER[item.change] || NODE_BORDER.unchanged}`}>
      <Handle type="target" position={Position.Top} className="!h-1.5 !w-1.5 !border-zinc-600 !bg-zinc-500" />
      <div className="flex items-center justify-between gap-2">
        <span className={`rounded px-1.5 py-0.5 font-mono text-[9px] uppercase ${CHANGE_BADGE[item.change]}`}>
          {item.change}
        </span>
        <span className="font-mono text-[9px] text-zinc-500">{item.span_type}</span>
      </div>
      <div className="mt-1 truncate font-mono text-[11px] font-medium text-zinc-100">{item.name}</div>
      <div className="mt-1 flex items-center gap-2 font-mono text-[10px] text-zinc-500 tabular-nums">
        <span>{item.latency_delta_ms >= 0 ? "+" : ""}{item.latency_delta_ms.toFixed(1)}ms</span>
        {item.token_delta !== 0 && <span>· {item.token_delta >= 0 ? "+" : ""}{item.token_delta}t</span>}
      </div>
      <Handle type="source" position={Position.Bottom} className="!h-1.5 !w-1.5 !border-zinc-600 !bg-zinc-500" />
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
          ? "#f59e0b"
          : item.change === "removed"
            ? "#ef4444"
            : item.change === "replayed"
              ? "#38bdf8"
              : "#3f3f46";
      edges.push({
        id: `de-${idx - 1}-${idx}`,
        source: `diff-${idx - 1}`,
        target: `diff-${idx}`,
        animated: item.change === "chaos",
        style: { stroke: color, strokeWidth: item.change === "chaos" ? 1.75 : 1.25, strokeDasharray: item.change === "removed" ? "4 4" : undefined },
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
      <div className="grid grid-cols-1 gap-3 rounded-lg border border-zinc-800/90 bg-[#111113] p-3.5 md:grid-cols-2">
        <label className="space-y-1 text-xs">
          <span className="text-[11px] text-zinc-500">Baseline</span>
          <select
            value={baselineId}
            onChange={(e) => onChangeBaseline(e.target.value)}
            className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 font-mono text-[11px] text-zinc-200 focus:border-zinc-600 focus:outline-none"
          >
            {traces.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} — {t.id} ({t.status})
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-xs">
          <span className="text-[11px] text-zinc-500">Candidate</span>
          <select
            value={candidateId}
            onChange={(e) => onChangeCandidate(e.target.value)}
            className="w-full rounded-md border border-zinc-800 bg-[#0c0c0e] px-2.5 py-1.5 font-mono text-[11px] text-zinc-200 focus:border-zinc-600 focus:outline-none"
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
          <div className="grid grid-cols-2 gap-2.5 md:grid-cols-6">
            <MetricCard label="Edit dist" value={String(diff.dag_edit_distance)} />
            <MetricCard label="Similarity" value={`${(diff.similarity_score * 100).toFixed(0)}%`} />
            <MetricCard label="Replayed" value={String(diff.replayed_span_count)} tone="sky" />
            <MetricCard label="Live spans" value={String(diff.live_span_count)} />
            <MetricCard label="Token Δ" value={`${diff.token_delta >= 0 ? "+" : ""}${diff.token_delta}`} />
            <MetricCard label="Latency Δ" value={`${diff.latency_delta_ms >= 0 ? "+" : ""}${diff.latency_delta_ms.toFixed(1)}ms`} />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-zinc-500">Trajectory diff graph</span>
            <button
              onClick={copyDiffMd}
              className="inline-flex items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
            >
              {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
              {copied ? "Copied" : "Copy markdown"}
            </button>
          </div>
          <div className="h-[300px] w-full min-w-0 overflow-hidden rounded-lg border border-zinc-800/90 bg-[#0c0c0e]">
            <ReactFlow
              key={`${baselineId}-${candidateId}`}
              nodes={graph.nodes}
              edges={graph.edges}
              nodeTypes={diffNodeTypes}
              fitView
              fitViewOptions={{ padding: 0.25 }}
              proOptions={{ hideAttribution: true }}
            >
              <Background color="#27272a" gap={22} size={1} />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>

          <div className="overflow-x-auto rounded-lg border border-zinc-800/90 bg-[#111113]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-zinc-800 bg-[#0e0e10] text-[10px] uppercase tracking-wide text-zinc-500">
                <tr>
                  <th className="px-3.5 py-2 font-medium">Change</th>
                  <th className="px-3.5 py-2 font-medium">Span</th>
                  <th className="px-3.5 py-2 font-medium">Baseline</th>
                  <th className="px-3.5 py-2 font-medium">Candidate</th>
                  <th className="px-3.5 py-2 font-medium">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/60">
                {diff.items.map((item, idx) => (
                  <tr key={idx} className="align-top hover:bg-zinc-900/40">
                    <td className="px-3.5 py-2.5">
                      <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] uppercase ${CHANGE_BADGE[item.change]}`}>
                        {item.change}
                      </span>
                    </td>
                    <td className="px-3.5 py-2.5">
                      <div className="font-mono font-medium text-zinc-200">{item.name}</div>
                      <div className="text-[10px] text-zinc-500">{item.span_type}</div>
                    </td>
                    <td className="max-w-[260px] px-3.5 py-2.5">
                      <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded border border-zinc-800/70 bg-[#0c0c0e] p-2 text-[10px] text-zinc-400">
                        {item.baseline_error || JSON.stringify(item.baseline_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="max-w-[260px] px-3.5 py-2.5">
                      <pre
                        className={`max-h-24 overflow-auto whitespace-pre-wrap break-all rounded border border-zinc-800/70 bg-[#0c0c0e] p-2 text-[10px] ${
                          item.candidate_error ? "text-red-300" : item.change === "chaos" ? "text-amber-300" : "text-zinc-200"
                        }`}
                      >
                        {item.candidate_error || JSON.stringify(item.candidate_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="px-3.5 py-2.5 text-[11px] text-zinc-500">{item.notes.join("; ") || "—"}</td>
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

function MetricCard({ label, value, tone }: { label: string; value: string; tone?: "sky" }) {
  return (
    <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-3">
      <div className="text-[10px] uppercase tracking-wide text-zinc-500">{label}</div>
      <div className={`mt-1 font-mono text-base font-semibold tabular-nums ${tone === "sky" ? "text-sky-400" : "text-zinc-100"}`}>
        {value}
      </div>
    </div>
  );
}
