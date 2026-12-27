"use client";

import React, { useMemo } from "react";
import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { AlertTriangle, GitBranch } from "lucide-react";
import type { Span, SpanType } from "@/lib/types";
import { formatDuration } from "@/lib/time";

interface SpanNodeData extends Record<string, unknown> {
  span: Span;
  selected: boolean;
}

const TYPE_DOT: Record<SpanType, string> = {
  agent: "bg-zinc-200",
  llm: "bg-emerald-400",
  tool: "bg-sky-400",
  mcp: "bg-amber-400",
  retrieval: "bg-zinc-400",
  state: "bg-rose-400",
};

function SpanNode({ data }: NodeProps<Node<SpanNodeData>>) {
  const { span, selected } = data;
  const dot = TYPE_DOT[span.span_type] || "bg-zinc-400";
  const hasChaos = span.chaos_applied.length > 0;
  const isError = span.status === "error";
  const isReplayed = Boolean(span.replayed_from_span_id && span.replayed_from_span_id !== "override");

  const borderClass = isError
    ? "border-red-500/70"
    : hasChaos
      ? "border-amber-500/70"
      : isReplayed
        ? "border-dashed border-sky-500/60"
        : "border-zinc-700/80";

  return (
    <div
      className={`min-w-[188px] max-w-[214px] rounded-md border bg-[#131316] px-3 py-2 transition ${borderClass} ${
        selected ? "ring-1 ring-zinc-200 ring-offset-2 ring-offset-[#0c0c0e]" : "hover:border-zinc-500"
      }`}
    >
      <Handle type="target" position={Position.Top} className="!h-1.5 !w-1.5 !border-zinc-600 !bg-zinc-500" />
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wide text-zinc-400">
          <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
          {span.span_type}
        </span>
        <span className="font-mono text-[10px] text-zinc-600 tabular-nums">#{span.seq}</span>
      </div>
      <div className="mt-1 truncate font-mono text-[12px] font-medium text-zinc-100">{span.name}</div>
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-zinc-500 tabular-nums">
        <span>{formatDuration(span.latency_ms)}</span>
        {span.tokens_in + span.tokens_out > 0 && <span>· {span.tokens_in + span.tokens_out}t</span>}
        {isReplayed && (
          <span className="inline-flex items-center gap-0.5 text-sky-400">
            <GitBranch className="h-2.5 w-2.5" /> replayed
          </span>
        )}
        {hasChaos && (
          <span className="inline-flex items-center gap-0.5 text-amber-400">
            <AlertTriangle className="h-2.5 w-2.5" /> {span.chaos_applied[0]}
          </span>
        )}
        {isError && !hasChaos && <span className="text-red-400">error</span>}
      </div>
      <Handle type="source" position={Position.Bottom} className="!h-1.5 !w-1.5 !border-zinc-600 !bg-zinc-500" />
    </div>
  );
}

const nodeTypes = { spanNode: SpanNode };

function layoutSpans(spans: Span[], selectedSpanId: string | null): { nodes: Node<SpanNodeData>[]; edges: Edge[] } {
  const byId = new Map(spans.map((s) => [s.id, s]));
  const children = new Map<string, Span[]>();
  const roots: Span[] = [];

  for (const sp of spans) {
    if (sp.parent_span_id && byId.has(sp.parent_span_id)) {
      const list = children.get(sp.parent_span_id) || [];
      list.push(sp);
      children.set(sp.parent_span_id, list);
    } else {
      roots.push(sp);
    }
  }

  const rows: Span[][] = [];
  const depthMap = new Map<string, number>();

  for (const root of roots) {
    const queue: Array<{ sp: Span; depth: number }> = [{ sp: root, depth: 0 }];
    while (queue.length) {
      const curr = queue.shift()!;
      if (depthMap.has(curr.sp.id)) continue;
      depthMap.set(curr.sp.id, curr.depth);
      const kids = children.get(curr.sp.id) || [];
      for (const k of kids) {
        queue.push({ sp: k, depth: curr.depth + 1 });
      }
    }
  }

  const rootChildren = roots.length === 1 ? children.get(roots[0].id) || [] : [];
  if (roots.length === 1 && rootChildren.length > 3 && rootChildren.every((c) => !(children.get(c.id) || []).length)) {
    rows.push([roots[0]]);
    for (let i = 0; i < rootChildren.length; i += 3) {
      rows.push(rootChildren.slice(i, i + 3));
    }
  } else {
    for (const sp of spans) {
      const d = depthMap.get(sp.id) ?? 0;
      if (!rows[d]) rows[d] = [];
      rows[d].push(sp);
    }
  }

  const X_GAP = 238;
  const Y_GAP = 124;
  const nodes: Node<SpanNodeData>[] = [];
  rows.forEach((row, rIdx) => {
    const totalWidth = (row.length - 1) * X_GAP;
    row.forEach((sp, cIdx) => {
      nodes.push({
        id: sp.id,
        type: "spanNode",
        position: { x: cIdx * X_GAP - totalWidth / 2, y: rIdx * Y_GAP },
        data: { span: sp, selected: sp.id === selectedSpanId },
      });
    });
  });

  const edges: Edge[] = [];
  for (const sp of spans) {
    if (sp.parent_span_id && byId.has(sp.parent_span_id)) {
      const parent = byId.get(sp.parent_span_id)!;
      const isErr = sp.status === "error";
      const isChaos = sp.chaos_applied.length > 0;
      edges.push({
        id: `${parent.id}-${sp.id}`,
        source: parent.id,
        target: sp.id,
        animated: isChaos || isErr,
        style: {
          stroke: isErr ? "#ef4444" : isChaos ? "#f59e0b" : sp.replayed_from_span_id ? "#38bdf8" : "#3f3f46",
          strokeWidth: isChaos || isErr ? 1.75 : 1.25,
          strokeDasharray: sp.replayed_from_span_id ? "4 3" : undefined,
        },
      });
    }
  }

  return { nodes, edges };
}

export function TraceDAG({
  traceKey,
  spans,
  selectedSpanId,
  onSelectSpan,
}: {
  traceKey?: string;
  spans: Span[];
  selectedSpanId: string | null;
  onSelectSpan: (span: Span) => void;
}) {
  const { nodes, edges } = useMemo(() => layoutSpans(spans, selectedSpanId), [spans, selectedSpanId]);

  return (
    <div className="h-full w-full min-h-0 min-w-0 bg-[#0c0c0e]">
      <ReactFlow
        key={traceKey || "empty"}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        minZoom={0.35}
        fitViewOptions={{ padding: 0.2 }}
        onNodeClick={(_, node) => onSelectSpan(node.data.span)}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#242429" gap={22} size={1} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
