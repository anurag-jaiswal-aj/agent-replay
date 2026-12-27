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
import { AlertTriangle, Cpu, Database, GitBranch, Layers, Plug, ShieldAlert, Wrench } from "lucide-react";
import type { Span, SpanType } from "@/lib/types";

interface SpanNodeData extends Record<string, unknown> {
  span: Span;
  selected: boolean;
}

const TYPE_STYLES: Record<SpanType, { badge: string; border: string; icon: React.ReactNode }> = {
  agent: {
    badge: "bg-indigo-500/20 text-indigo-300 border-indigo-500/40",
    border: "border-indigo-500/50",
    icon: <Layers className="h-3.5 w-3.5 text-indigo-300" />,
  },
  llm: {
    badge: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
    border: "border-emerald-500/50",
    icon: <Cpu className="h-3.5 w-3.5 text-emerald-300" />,
  },
  tool: {
    badge: "bg-sky-500/20 text-sky-300 border-sky-500/40",
    border: "border-sky-500/50",
    icon: <Wrench className="h-3.5 w-3.5 text-sky-300" />,
  },
  mcp: {
    badge: "bg-amber-500/20 text-amber-300 border-amber-500/40",
    border: "border-amber-500/50",
    icon: <Plug className="h-3.5 w-3.5 text-amber-300" />,
  },
  retrieval: {
    badge: "bg-violet-500/20 text-violet-300 border-violet-500/40",
    border: "border-violet-500/50",
    icon: <Database className="h-3.5 w-3.5 text-violet-300" />,
  },
  state: {
    badge: "bg-rose-500/20 text-rose-300 border-rose-500/40",
    border: "border-rose-500/50",
    icon: <ShieldAlert className="h-3.5 w-3.5 text-rose-300" />,
  },
};

function SpanNode({ data }: NodeProps<Node<SpanNodeData>>) {
  const { span, selected } = data;
  const style = TYPE_STYLES[span.span_type] || TYPE_STYLES.tool;
  const hasChaos = span.chaos_applied.length > 0;
  const isError = span.status === "error";
  const isReplayed = Boolean(span.replayed_from_span_id && span.replayed_from_span_id !== "override");

  const borderClass = isError
    ? "border-red-500 shadow-[0_0_20px_rgba(239,68,68,0.28)]"
    : hasChaos
      ? "border-orange-400 shadow-[0_0_16px_rgba(251,146,60,0.25)]"
      : isReplayed
        ? "border-dashed border-cyan-400/70"
        : style.border;

  return (
    <div
      className={`min-w-[185px] max-w-[210px] rounded-xl border bg-[#11151f] px-3 py-2 transition ${borderClass} ${
        selected ? "ring-2 ring-cyan-400 ring-offset-2 ring-offset-[#090b10]" : "hover:bg-[#161b28]"
      }`}
    >
      <Handle type="target" position={Position.Top} className="!h-2 !w-2 !bg-slate-500" />
      <div className="flex items-center justify-between gap-2">
        <span className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide ${style.badge}`}>
          {style.icon}
          {span.span_type}
        </span>
        <span className="font-mono text-[10px] text-slate-400">#{span.seq}</span>
      </div>
      <div className="mt-1.5 truncate font-mono text-xs font-semibold text-slate-100">{span.name}</div>
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400">
        <span>{span.latency_ms.toFixed(1)}ms</span>
        {span.tokens_in + span.tokens_out > 0 && <span>· {span.tokens_in + span.tokens_out} tok</span>}
        {isReplayed && (
          <span className="inline-flex items-center gap-0.5 rounded bg-cyan-500/15 px-1 py-0.5 text-cyan-300">
            <GitBranch className="h-2.5 w-2.5" /> replayed
          </span>
        )}
        {hasChaos && (
          <span className="inline-flex items-center gap-0.5 rounded bg-orange-500/20 px-1 py-0.5 text-orange-300">
            <AlertTriangle className="h-2.5 w-2.5" /> {span.chaos_applied[0]}
          </span>
        )}
        {isError && !hasChaos && (
          <span className="rounded bg-red-500/20 px-1 py-0.5 text-red-300">error</span>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!h-2 !w-2 !bg-slate-500" />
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

  // Build clean DAG layers: root at row 0, direct children spread horizontally by seq order.
  const rows: Span[][] = [];
  const depthMap = new Map<string, number>();

  for (const root of roots) {
    const queue: Array<{ sp: Span; depth: number }> = [{ sp: root, depth: 0 }];
    while (queue.length) {
      const curr = queue.shift()!;
      if (depthMap.has(curr.sp.id)) continue;
      depthMap.set(curr.sp.id, curr.depth);
      const kids = children.get(curr.sp.id) || [];
      if (kids.length > 1) {
        for (const k of kids) {
          queue.push({ sp: k, depth: curr.depth + 1 });
        }
      } else if (kids.length === 1) {
        queue.push({ sp: kids[0], depth: curr.depth + 1 });
      }
    }
  }

  // If the agent runs sequential calls under one root, spread nicely in pairs of 3 columns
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

  const X_GAP = 235;
  const Y_GAP = 128;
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
  for (let i = 0; i < spans.length; i++) {
    const sp = spans[i];
    if (sp.parent_span_id && byId.has(sp.parent_span_id)) {
      const parent = byId.get(sp.parent_span_id)!;
      // Chain sequential flat children visually under root by linking parent -> child
      const isErr = sp.status === "error";
      const isChaos = sp.chaos_applied.length > 0;
      edges.push({
        id: `${parent.id}-${sp.id}`,
        source: parent.id,
        target: sp.id,
        animated: isChaos || isErr,
        style: {
          stroke: isErr ? "#ef4444" : isChaos ? "#fb923c" : sp.replayed_from_span_id ? "#22d3ee" : "#475569",
          strokeWidth: isChaos || isErr ? 2 : 1.5,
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
    <div className="h-[520px] w-full min-w-0 overflow-hidden rounded-xl border border-[#1f2636] bg-[#0b0e15]">
      <ReactFlow
        key={traceKey || "empty"}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        minZoom={0.4}
        fitViewOptions={{ padding: 0.2 }}
        onNodeClick={(_, node) => onSelectSpan(node.data.span)}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#1e2433" gap={20} size={1} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
