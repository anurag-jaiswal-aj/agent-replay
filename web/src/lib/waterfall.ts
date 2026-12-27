export interface WaterfallSpanInput {
  id: string;
  parent_span_id: string | null;
  seq: number;
  name: string;
  span_type: string;
  latency_ms: number;
  started_at: string;
  ended_at: string | null;
}

export interface WaterfallRow<T extends WaterfallSpanInput = WaterfallSpanInput> {
  span: T;
  depth: number;
  offsetMs: number;
  durationMs: number;
  startPct: number;
  widthPct: number;
  pctOfTotal: number;
  isBottleneck: boolean;
}

/**
 * Computes hierarchical DFS rows and proportional timeline bars for a trace's spans.
 * Falls back cleanly to cumulative sequential offsets if timestamps are missing or identical.
 */
export function buildWaterfallRows<T extends WaterfallSpanInput>(spans: T[]): {
  rows: WaterfallRow<T>[];
  totalMs: number;
} {
  if (spans.length === 0) return { rows: [], totalMs: 0 };

  const byId = new Map(spans.map((s) => [s.id, s]));
  const children = new Map<string, T[]>();
  const roots: T[] = [];

  for (const sp of [...spans].sort((a, b) => a.seq - b.seq)) {
    if (sp.parent_span_id && byId.has(sp.parent_span_id)) {
      const list = children.get(sp.parent_span_id) || [];
      list.push(sp);
      children.set(sp.parent_span_id, list);
    } else {
      roots.push(sp);
    }
  }

  const parsedStarts = spans.map((s) => Date.parse(s.started_at)).filter((t) => !Number.isNaN(t));
  const minTs = parsedStarts.length > 0 ? Math.min(...parsedStarts) : NaN;
  const maxSpanTs = spans.reduce((acc, s) => {
    const st = Date.parse(s.started_at);
    if (Number.isNaN(st)) return acc;
    return Math.max(acc, st + Math.max(s.latency_ms, 0));
  }, 0);

  const hasValidClock = !Number.isNaN(minTs) && maxSpanTs > minTs;
  const seqTotal = Math.max(
    roots.reduce((sum, r) => sum + Math.max(r.latency_ms, 0), 0),
    spans.reduce((max, s) => Math.max(max, s.latency_ms), 0),
    0.1
  );
  const totalMs = Math.max(hasValidClock ? maxSpanTs - minTs : seqTotal, 0.1);

  const ordered: Array<{ span: T; depth: number }> = [];
  const visited = new Set<string>();
  const visit = (sp: T, depth: number) => {
    if (visited.has(sp.id)) return;
    visited.add(sp.id);
    ordered.push({ span: sp, depth });
    const kids = (children.get(sp.id) || []).sort((a, b) => a.seq - b.seq);
    for (const k of kids) visit(k, depth + 1);
  };
  for (const r of roots) visit(r, 0);
  for (const s of spans) visit(s, 0);

  let leafCursorMs = 0;
  const maxLeafMs = Math.max(
    0,
    ...ordered.filter(({ span }) => !(children.get(span.id)?.length)).map(({ span }) => span.latency_ms)
  );

  const rows: WaterfallRow<T>[] = ordered.map(({ span, depth }) => {
    const durationMs = Math.max(span.latency_ms, 0);
    let offsetMs = 0;
    if (hasValidClock) {
      const st = Date.parse(span.started_at);
      offsetMs = Number.isNaN(st) ? 0 : Math.max(0, st - minTs);
    } else if (depth === 0) {
      offsetMs = 0;
    } else {
      offsetMs = Math.min(leafCursorMs, Math.max(0, totalMs - durationMs));
      if (!(children.get(span.id)?.length)) leafCursorMs += durationMs;
    }

    const startPct = Math.min(100, (offsetMs / totalMs) * 100);
    const widthPct = Math.max(1.2, Math.min(100 - startPct, (durationMs / totalMs) * 100));
    const pctOfTotal = Math.min(100, (durationMs / totalMs) * 100);
    const isLeaf = !(children.get(span.id)?.length);
    const isBottleneck = isLeaf && durationMs > 0 && durationMs === maxLeafMs && pctOfTotal >= 40;

    return {
      span,
      depth,
      offsetMs,
      durationMs,
      startPct,
      widthPct,
      pctOfTotal,
      isBottleneck,
    };
  });

  return { rows, totalMs };
}
