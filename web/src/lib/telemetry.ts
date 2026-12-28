export interface TelemetryTraceInput {
  id: string;
  status: string;
  parent_trace_id: string | null;
  tags: string[];
  total_latency_ms: number;
  total_tokens_in: number;
  total_tokens_out: number;
  created_at: string;
}

export interface LatencyPercentiles {
  p50: number;
  p95: number;
  min: number;
  max: number;
  avg: number;
}

export function computeLatencyPercentiles(latenciesMs: number[]): LatencyPercentiles {
  if (latenciesMs.length === 0) {
    return { p50: 0, p95: 0, min: 0, max: 0, avg: 0 };
  }
  const sorted = [...latenciesMs].map((v) => Math.max(0, v)).sort((a, b) => a - b);
  const n = sorted.length;
  const pick = (p: number) => sorted[Math.min(n - 1, Math.max(0, Math.ceil(p * n) - 1))];
  const sum = sorted.reduce((acc, v) => acc + v, 0);
  return {
    p50: pick(0.5),
    p95: pick(0.95),
    min: sorted[0],
    max: sorted[n - 1],
    avg: sum / n,
  };
}

export function computeOutcomeBreakdown(traces: TelemetryTraceInput[]) {
  const total = traces.length;
  let ok = 0;
  let error = 0;
  let running = 0;
  let chaos = 0;
  let cleanOk = 0;
  let chaosOk = 0;
  let forked = 0;
  for (const t of traces) {
    const isChaos = t.tags.includes("chaos");
    if (isChaos) chaos += 1;
    if (t.parent_trace_id) forked += 1;
    if (t.status === "error") {
      error += 1;
    } else if (t.status === "running") {
      running += 1;
    } else {
      ok += 1;
      if (isChaos) chaosOk += 1;
      else cleanOk += 1;
    }
  }
  return {
    total,
    ok,
    error,
    running,
    chaos,
    cleanOk,
    chaosOk,
    forked,
    errorRatePct: total > 0 ? (error / total) * 100 : 0,
  };
}

export function sortTraces<
  T extends TelemetryTraceInput & { span_count: number },
>(traces: T[], field: "created" | "latency" | "tokens" | "spans", dir: "asc" | "desc"): T[] {
  const factor = dir === "asc" ? 1 : -1;
  return [...traces].sort((a, b) => {
    if (field === "latency") return (a.total_latency_ms - b.total_latency_ms) * factor;
    if (field === "tokens") {
      return (a.total_tokens_in + a.total_tokens_out - (b.total_tokens_in + b.total_tokens_out)) * factor;
    }
    if (field === "spans") return (a.span_count - b.span_count) * factor;
    return (Date.parse(a.created_at) - Date.parse(b.created_at)) * factor;
  });
}
