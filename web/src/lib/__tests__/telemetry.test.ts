import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { computeLatencyPercentiles, computeOutcomeBreakdown, sortTraces } from "../telemetry.ts";

describe("telemetry helpers", () => {
  it("computes p50/p95/min/max/avg latency percentiles accurately", () => {
    assert.deepEqual(computeLatencyPercentiles([]), { p50: 0, p95: 0, min: 0, max: 0, avg: 0 });
    const stats = computeLatencyPercentiles([100, 50, 200, 400, 1000]);
    assert.equal(stats.min, 50);
    assert.equal(stats.max, 1000);
    assert.equal(stats.p50, 200);
    assert.equal(stats.p95, 1000);
    assert.equal(stats.avg, 350);
  });

  it("computes outcome breakdown counts and error rate", () => {
    const out = computeOutcomeBreakdown([
      { id: "1", status: "ok", parent_trace_id: null, tags: [], total_latency_ms: 10, total_tokens_in: 1, total_tokens_out: 1, created_at: "2026-12-27T00:00:00Z" },
      { id: "2", status: "error", parent_trace_id: "1", tags: ["chaos"], total_latency_ms: 20, total_tokens_in: 2, total_tokens_out: 2, created_at: "2026-12-27T00:01:00Z" },
      { id: "3", status: "ok", parent_trace_id: "1", tags: ["chaos"], total_latency_ms: 30, total_tokens_in: 3, total_tokens_out: 3, created_at: "2026-12-27T00:02:00Z" },
      { id: "4", status: "ok", parent_trace_id: null, tags: [], total_latency_ms: 40, total_tokens_in: 4, total_tokens_out: 4, created_at: "2026-12-27T00:03:00Z" },
    ]);
    assert.equal(out.total, 4);
    assert.equal(out.ok, 3);
    assert.equal(out.cleanOk, 2);
    assert.equal(out.chaosOk, 1);
    assert.equal(out.error, 1);
    assert.equal(out.running, 0);
    assert.equal(out.chaos, 2);
    assert.equal(out.forked, 2);
    assert.equal(out.errorRatePct, 25);
    assert.equal(out.cleanOk + out.chaosOk + out.error + out.running, out.total);
  });

  it("never double-counts chaos errors or running traces in stacked breakdown", () => {
    const out = computeOutcomeBreakdown([
      { id: "1", status: "ok", parent_trace_id: null, tags: [], total_latency_ms: 10, total_tokens_in: 1, total_tokens_out: 1, created_at: "2026-12-27T00:00:00Z" },
      { id: "2", status: "error", parent_trace_id: "1", tags: ["chaos"], total_latency_ms: 20, total_tokens_in: 2, total_tokens_out: 2, created_at: "2026-12-27T00:01:00Z" },
      { id: "3", status: "error", parent_trace_id: "1", tags: ["chaos"], total_latency_ms: 30, total_tokens_in: 3, total_tokens_out: 3, created_at: "2026-12-27T00:02:00Z" },
      { id: "4", status: "running", parent_trace_id: null, tags: [], total_latency_ms: 0, total_tokens_in: 0, total_tokens_out: 0, created_at: "2026-12-27T00:03:00Z" },
    ]);
    assert.equal(out.cleanOk, 1);
    assert.equal(out.chaosOk, 0);
    assert.equal(out.error, 2);
    assert.equal(out.running, 1);
    assert.equal(out.cleanOk + out.chaosOk + out.error + out.running, out.total);
  });

  it("sorts traces by latency, tokens, spans, and created timestamp", () => {
    const items = [
      { id: "a", status: "ok", parent_trace_id: null, tags: [], span_count: 2, total_latency_ms: 500, total_tokens_in: 10, total_tokens_out: 5, created_at: "2026-12-27T01:00:00Z" },
      { id: "b", status: "ok", parent_trace_id: null, tags: [], span_count: 6, total_latency_ms: 100, total_tokens_in: 80, total_tokens_out: 20, created_at: "2026-12-27T03:00:00Z" },
      { id: "c", status: "ok", parent_trace_id: null, tags: [], span_count: 4, total_latency_ms: 900, total_tokens_in: 20, total_tokens_out: 10, created_at: "2026-12-27T02:00:00Z" },
    ];
    assert.deepEqual(sortTraces(items, "latency", "desc").map((t) => t.id), ["c", "a", "b"]);
    assert.deepEqual(sortTraces(items, "tokens", "desc").map((t) => t.id), ["b", "c", "a"]);
    assert.deepEqual(sortTraces(items, "spans", "asc").map((t) => t.id), ["a", "c", "b"]);
    assert.deepEqual(sortTraces(items, "created", "desc").map((t) => t.id), ["b", "c", "a"]);
  });
});
