"use client";

import React, { useMemo, useState } from "react";
import { Background, Controls, Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { Check, Copy } from "lucide-react";
import type { SpanDiffItem, Trace, TraceDiff } from "@/lib/types";
import { formatDuration } from "@/lib/time";

const CHANGE_BADGE: Record<string, string> = {
  unchanged: "bg-subtle text-ink-muted",
  replayed: "bg-accent-soft text-accent",
  modified: "bg-warn-soft text-warn",
  added: "bg-ok-soft text-ok",
  removed: "bg-err-soft text-err",
  chaos: "bg-warn-soft text-warn border border-warn-line",
};

const NODE_BORDER: Record<string, string> = {
  unchanged: "border-line-strong bg-surface",
  replayed: "border-dashed border-accent bg-accent-soft/40",
  modified: "border-warn bg-warn-soft/50",
  added: "border-ok bg-ok-soft/50",
  removed: "border-dashed border-err bg-err-soft/50 opacity-85",
  chaos: "border-warn bg-warn-soft",
};

interface DiffNodeData extends Record<string, unknown> {
  item: SpanDiffItem;
}

function DiffNode({ data }: NodeProps<Node<DiffNodeData>>) {
  const { item } = data;
  return (
    <div className={`min-w-[180px] max-w-[205px] rounded-lg border px-3 py-2 shadow-[0_1px_2px_rgba(0,0,0,0.05)] ${NODE_BORDER[item.change] || NODE_BORDER.unchanged}`}>
      <Handle type="target" position={Position.Top} className="!h-1.5 !w-1.5 !border-line-strong !bg-ink-subtle" />
      <div className="flex items-center justify-between gap-2">
        <span className={`rounded px-1.5 py-0.5 font-mono text-[9px] font-medium uppercase ${CHANGE_BADGE[item.change]}`}>
          {item.change}
        </span>
        <span className="font-mono text-[9px] text-ink-subtle">{item.span_type}</span>
      </div>
      <div className="mt-1 truncate font-mono text-[11.5px] font-semibold text-ink">{item.name}</div>
      <div className="mt-1 flex items-center gap-2 font-mono text-[10px] text-ink-subtle tabular-nums">
        <span>{item.latency_delta_ms >= 0 ? "+" : "-"}{formatDuration(Math.abs(item.latency_delta_ms))}</span>
        {item.token_delta !== 0 && <span>· {item.token_delta >= 0 ? "+" : ""}{item.token_delta}t</span>}
      </div>
      <Handle type="source" position={Position.Bottom} className="!h-1.5 !w-1.5 !border-line-strong !bg-ink-subtle" />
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
          ? "var(--warn)"
          : item.change === "removed"
            ? "var(--err)"
            : item.change === "replayed"
              ? "var(--accent)"
              : "var(--dag-edge)";
      edges.push({
        id: `de-${idx - 1}-${idx}`,
        source: `diff-${idx - 1}`,
        target: `diff-${idx}`,
        animated: item.change === "chaos",
        style: {
          stroke: color,
          strokeWidth: item.change === "chaos" ? 1.75 : 1.35,
          strokeDasharray: item.change === "removed" ? "4 4" : undefined,
        },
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
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-ink">Trajectory diff</h1>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Compare execution DAGs side-by-side with Levenshtein edit distance, token deltas, and span output diffs.
          </p>
        </div>
        {diff && (
          <button
            onClick={copyDiffMd}
            className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink shadow-xs hover:bg-subtle"
          >
            {copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5 text-ink-muted" />}
            {copied ? "Copied" : "Copy markdown"}
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 gap-3.5 rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)] md:grid-cols-2">
        <label className="space-y-1 text-xs">
          <span className="text-[11px] font-medium text-ink-muted">Baseline trace</span>
          <select
            value={baselineId}
            onChange={(e) => onChangeBaseline(e.target.value)}
            className="w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 font-mono text-[11.5px] text-ink focus:border-accent focus:outline-none"
          >
            {traces.map((t) => (
              <option key={t.id} value={t.id}>
                {t.version_tag} — {t.id} ({t.status})
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-xs">
          <span className="text-[11px] font-medium text-ink-muted">Candidate trace</span>
          <select
            value={candidateId}
            onChange={(e) => onChangeCandidate(e.target.value)}
            className="w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 font-mono text-[11.5px] text-ink focus:border-accent focus:outline-none"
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
            <MetricCard label="Edit dist" value={String(diff.dag_edit_distance)} />
            <MetricCard label="Similarity" value={`${(diff.similarity_score * 100).toFixed(0)}%`} />
            <MetricCard label="Replayed" value={String(diff.replayed_span_count)} accent />
            <MetricCard label="Live spans" value={String(diff.live_span_count)} />
            <MetricCard label="Token Δ" value={`${diff.token_delta >= 0 ? "+" : ""}${diff.token_delta}`} />
            <MetricCard label="Latency Δ" value={`${diff.latency_delta_ms >= 0 ? "+" : "-"}${formatDuration(Math.abs(diff.latency_delta_ms))}`} />
          </div>

          <div className="h-[300px] w-full min-w-0 overflow-hidden rounded-lg border border-line bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
            <ReactFlow
              key={`${baselineId}-${candidateId}`}
              nodes={graph.nodes}
              edges={graph.edges}
              nodeTypes={diffNodeTypes}
              fitView
              fitViewOptions={{ padding: 0.25 }}
              proOptions={{ hideAttribution: true }}
            >
              <Background color="var(--dag-grid)" gap={20} size={1.1} />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>

          <div className="overflow-x-auto rounded-lg border border-line bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-line bg-subtle/60 text-[10.5px] font-medium uppercase tracking-wider text-ink-subtle">
                <tr>
                  <th className="px-4 py-2.5">Change</th>
                  <th className="px-4 py-2.5">Span</th>
                  <th className="px-4 py-2.5">Baseline</th>
                  <th className="px-4 py-2.5">Candidate</th>
                  <th className="px-4 py-2.5">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line/70">
                {diff.items.map((item, idx) => (
                  <tr key={idx} className="align-top hover:bg-subtle/40">
                    <td className="px-4 py-3">
                      <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase ${CHANGE_BADGE[item.change]}`}>
                        {item.change}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-mono font-semibold text-ink">{item.name}</div>
                      <div className="text-[10px] text-ink-subtle">{item.span_type}</div>
                    </td>
                    <td className="max-w-[260px] px-4 py-3">
                      <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded border border-line bg-canvas p-2 text-[10px] text-ink-muted">
                        {item.baseline_error || JSON.stringify(item.baseline_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="max-w-[260px] px-4 py-3">
                      <pre
                        className={`max-h-24 overflow-auto whitespace-pre-wrap break-all rounded border border-line bg-canvas p-2 text-[10px] ${
                          item.candidate_error ? "text-err" : item.change === "chaos" ? "text-warn" : "text-ink"
                        }`}
                      >
                        {item.candidate_error || JSON.stringify(item.candidate_output ?? null, null, 2)}
                      </pre>
                    </td>
                    <td className="px-4 py-3 text-[11px] text-ink-muted">{item.notes.join("; ") || "—"}</td>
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

function MetricCard({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div className="rounded-lg border border-line bg-surface p-3 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
      <div className="text-[10.5px] font-medium text-ink-muted">{label}</div>
      <div className={`mt-1 font-mono text-base font-semibold tabular-nums ${accent ? "text-accent" : "text-ink"}`}>
        {value}
      </div>
    </div>
  );
}
