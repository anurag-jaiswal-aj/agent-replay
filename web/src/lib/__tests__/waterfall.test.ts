import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { buildWaterfallRows } from "../waterfall.ts";
import { formatDuration, formatRelativeTime } from "../time.ts";

describe("buildWaterfallRows", () => {
  it("handles empty spans", () => {
    const { rows, totalMs } = buildWaterfallRows([]);
    assert.deepEqual(rows, []);
    assert.equal(totalMs, 0);
  });

  it("orders parent before children and detects slowest leaf bottleneck", () => {
    const { rows, totalMs } = buildWaterfallRows([
      {
        id: "root",
        parent_span_id: null,
        seq: 0,
        name: "agent",
        span_type: "agent",
        latency_ms: 1000,
        started_at: "2026-12-27T10:00:00.000Z",
        ended_at: "2026-12-27T10:00:01.000Z",
      },
      {
        id: "c2",
        parent_span_id: "root",
        seq: 2,
        name: "synth",
        span_type: "llm",
        latency_ms: 800,
        started_at: "2026-12-27T10:00:00.200Z",
        ended_at: "2026-12-27T10:00:01.000Z",
      },
      {
        id: "c1",
        parent_span_id: "root",
        seq: 1,
        name: "fetch",
        span_type: "mcp",
        latency_ms: 200,
        started_at: "2026-12-27T10:00:00.000Z",
        ended_at: "2026-12-27T10:00:00.200Z",
      },
    ]);

    assert.equal(totalMs, 1000);
    assert.deepEqual(
      rows.map((r) => [r.span.id, r.depth]),
      [
        ["root", 0],
        ["c1", 1],
        ["c2", 1],
      ],
    );
    assert.equal(rows[2].isBottleneck, true);
    assert.equal(Math.round(rows[2].startPct), 20);
    assert.equal(Math.round(rows[2].widthPct), 80);
    assert.equal(rows[0].isBottleneck, false);
  });
});

describe("time formatters", () => {
  it("formats durations accurately", () => {
    assert.equal(formatDuration(4.23), "4.2ms");
    assert.equal(formatDuration(184.7), "185ms");
    assert.equal(formatDuration(4250), "4.25s");
    assert.equal(formatDuration(40206.4), "40.2s");
  });

  it("formats relative timestamps cleanly", () => {
    const now = Date.parse("2026-12-27T12:00:00.000Z");
    assert.equal(formatRelativeTime("2026-12-27T11:59:20.000Z", now), "40s");
    assert.equal(formatRelativeTime("2026-12-27T11:45:00.000Z", now), "15m");
    assert.equal(formatRelativeTime("2026-12-27T09:00:00.000Z", now), "3h");
    assert.equal(formatRelativeTime("2026-12-25T12:00:00.000Z", now), "2d");
    assert.equal(formatRelativeTime("not-a-date", now), "");
  });
});
