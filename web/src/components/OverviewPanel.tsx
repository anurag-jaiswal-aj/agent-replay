"use client";

import React, { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpRight, Play, ShieldCheck } from "lucide-react";
import type { AnalyticsSummary, EvalRun, Trace } from "@/lib/types";
import { computeLatencyPercentiles, computeOutcomeBreakdown, sortTraces } from "@/lib/telemetry";
import { formatDuration, formatRelativeTime } from "@/lib/time";

type SortField = "created" | "latency" | "tokens" | "spans";
type TableFilter = "all" | "ok" | "error" | "fork" | "chaos";

export function OverviewPanel({
  traces,
  analytics,
  evalRuns,
  cassetteCount,
  loading,
  busy,
  onSelectTrace,
  onOpenPlayground,
  onOpenEvals,
  onRunEval,
}: {
  traces: Trace[];
  analytics: AnalyticsSummary | null;
  evalRuns: EvalRun[];
  cassetteCount: number;
  loading: boolean;
  busy: boolean;
  onSelectTrace: (traceId: string) => void;
  onOpenPlayground: () => void;
  onOpenEvals: () => void;
  onRunEval: () => void;
}) {
  const [tableFilter, setTableFilter] = useState<TableFilter>("all");
  const [search, setSearch] = useState("");
  const [sortField, setSortField] = useState<SortField>("created");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [hoveredTrace, setHoveredTrace] = useState<Trace | null>(null);

  const latencyStats = useMemo(
    () => computeLatencyPercentiles(traces.map((t) => t.total_latency_ms)),
    [traces]
  );
  const outcomes = useMemo(() => computeOutcomeBreakdown(traces), [traces]);
  const latestEval = evalRuns[0] || null;

  // Chronological oldest -> newest for latency timeline chart (cap at 36 most recent)
  const chartTraces = useMemo(
    () => [...traces].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at)).slice(-36),
    [traces]
  );
  const chartMax = Math.max(latencyStats.max, 1);

  const topSpans = useMemo(() => (analytics?.top_spans || []).slice(0, 6), [analytics]);
  const maxSpanCalls = Math.max(1, ...topSpans.map((s) => s.calls));

  const tableRows = useMemo(() => {
    const filtered = traces.filter((t) => {
      if (tableFilter === "ok" && t.status !== "ok") return false;
      if (tableFilter === "error" && t.status !== "error") return false;
      if (tableFilter === "fork" && !t.parent_trace_id) return false;
      if (tableFilter === "chaos" && !t.tags.includes("chaos")) return false;
      const q = search.trim().toLowerCase();
      if (!q) return true;
      return (
        t.id.toLowerCase().includes(q) ||
        t.version_tag.toLowerCase().includes(q) ||
        t.agent_name.toLowerCase().includes(q) ||
        t.input_summary.toLowerCase().includes(q) ||
        t.tags.some((tg) => tg.toLowerCase().includes(q))
      );
    });
    return sortTraces(filtered, sortField, sortDir);
  }, [traces, tableFilter, search, sortField, sortDir]);

  const toggleSort = (field: SortField) => {
    if (sortField === field) {
      setSortDir((d) => (d === "desc" ? "asc" : "desc"));
    } else {
      setSortField(field);
      setSortDir("desc");
    }
  };

  const SortIcon = ({ field }: { field: SortField }) =>
    sortField === field ? (
      sortDir === "desc" ? (
        <ArrowDown className="h-3 w-3 text-accent" />
      ) : (
        <ArrowUp className="h-3 w-3 text-accent" />
      )
    ) : null;

  const evalHistory = useMemo(() => [...evalRuns].reverse().slice(-14), [evalRuns]);

  return (
    <div className="space-y-5">
      {/* Page Header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-ink">Overview</h1>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Recorded agent telemetry, latency percentiles, span volume, and eval gates stored in{" "}
            <span className="font-mono text-[12px] text-ink-subtle">{analytics?.engine || "sqlite"}</span>.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={onRunEval}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-3 py-1.5 text-[12px] font-medium text-ink shadow-xs transition hover:border-line-strong hover:bg-subtle disabled:opacity-50"
          >
            <ShieldCheck className="h-3.5 w-3.5 text-ink-muted" />
            {busy ? "Running…" : "Run eval suite"}
          </button>
          <button
            onClick={onOpenPlayground}
            className="inline-flex items-center gap-1.5 rounded-md bg-accent px-3.5 py-1.5 text-[12px] font-medium text-white shadow-xs transition hover:bg-accent-hover"
          >
            <Play className="h-3 w-3 fill-current" />
            New live run
          </button>
        </div>
      </div>

      {/* 4-Column KPI Strip */}
      <div className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
        <KpiCard
          label="Recorded traces"
          value={loading ? "—" : String(analytics?.total_traces ?? outcomes.total)}
          sub={
            <span>
              <span className="text-ok">{outcomes.ok} ok</span>
              {" · "}
              <span className={outcomes.error > 0 ? "text-err" : "text-ink-subtle"}>{outcomes.error} err</span>
              {" · "}
              <span>{outcomes.forked} forks</span>
              {outcomes.total === 100 && (analytics?.total_traces ?? 0) > 100 ? " (latest 100)" : ""}
            </span>
          }
        />
        <KpiCard
          label="Latency (p50 / p95)"
          value={loading ? "—" : `${formatDuration(latencyStats.p50)} / ${formatDuration(latencyStats.p95)}`}
          sub={`min ${formatDuration(latencyStats.min)} · max ${formatDuration(latencyStats.max)}`}
        />
        <KpiCard
          label="Tokens processed"
          value={loading ? "—" : (analytics?.total_tokens ?? 0).toLocaleString()}
          sub={
            typeof analytics?.estimated_total_usd === "number"
              ? `est. $${analytics.estimated_total_usd.toFixed(4)} paid · $0 free tier`
              : `${cassetteCount} replay cassette${cassetteCount === 1 ? "" : "s"}`
          }
        />
        <KpiCard
          label="Latest eval gate"
          value={
            latestEval
              ? `${latestEval.passed_gate ? "PASS" : "FAIL"} ${(latestEval.overall_score * 100).toFixed(0)}%`
              : "No runs"
          }
          valueTone={latestEval ? (latestEval.passed_gate ? "ok" : "err") : "ink"}
          sub={
            latestEval ? (
              <button onClick={onOpenEvals} className="inline-flex items-center gap-0.5 text-accent hover:underline">
                {evalRuns.length} suite run{evalRuns.length === 1 ? "" : "s"} · det {(latestEval.deterministic_pass_rate * 100).toFixed(0)}%
                <ArrowUpRight className="h-3 w-3" />
              </button>
            ) : (
              "Run eval suite to populate"
            )
          }
        />
      </div>

      {/* Primary Charts Row */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Latency Distribution Bar Chart */}
        <section className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)] lg:col-span-7">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="text-[13px] font-semibold text-ink">Trace latency timeline</h2>
              <p className="text-[11px] text-ink-subtle">
                {hoveredTrace
                  ? `${hoveredTrace.version_tag} (${hoveredTrace.id}) — ${formatDuration(hoveredTrace.total_latency_ms)} · ${hoveredTrace.total_tokens_in + hoveredTrace.total_tokens_out} tok`
                  : "Chronological runs. Click any bar to open its Waterfall."}
              </p>
            </div>
            <div className="flex items-center gap-3 text-[10px] text-ink-subtle">
              <span className="inline-flex items-center gap-1 font-mono tabular-nums">
                <span className="inline-block w-3 border-t border-dashed border-ink-subtle" /> p50 {formatDuration(latencyStats.p50)}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-xs bg-accent" /> ok
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-xs bg-warn" /> chaos
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-xs bg-err" /> error
              </span>
            </div>
          </div>

          {chartTraces.length === 0 ? (
            <div className="flex h-48 items-center justify-center text-xs text-ink-subtle">
              No recorded traces yet.
            </div>
          ) : (
            <div className="relative mt-4 h-48">
              {/* Dashed p50 reference line */}
              {(() => {
                const p50BottomPct = Math.min(92, Math.max(4, (latencyStats.p50 / chartMax) * 100));
                return (
                  <div
                    className="pointer-events-none absolute inset-x-0 left-12 z-30 border-t border-dashed border-ink-subtle/60"
                    style={{ bottom: `${p50BottomPct}%` }}
                  />
                );
              })()}

              {/* Horizontal baseline ticks */}
              <div className="pointer-events-none absolute inset-0 flex flex-col justify-between">
                {[chartMax, chartMax * 0.5, 0].map((v, idx) => (
                  <div key={idx} className="flex items-center gap-2 border-t border-line/70 first:border-dashed">
                    <span className="bg-surface pr-1 font-mono text-[9.5px] text-ink-subtle tabular-nums">
                      {formatDuration(v)}
                    </span>
                  </div>
                ))}
              </div>

              {/* Bars */}
              <div className="relative z-20 flex h-full items-end gap-1.5 pl-12 pr-1 pb-0.5">
                {chartTraces.map((tr) => {
                  const pct = Math.max(3, (tr.total_latency_ms / chartMax) * 100);
                  const isErr = tr.status === "error";
                  const isChaos = tr.tags.includes("chaos");
                  const barColor = isErr ? "bg-err" : isChaos ? "bg-warn" : "bg-accent";
                  const active = hoveredTrace?.id === tr.id;
                  return (
                    <button
                      key={tr.id}
                      onMouseEnter={() => setHoveredTrace(tr)}
                      onMouseLeave={() => setHoveredTrace(null)}
                      onClick={() => onSelectTrace(tr.id)}
                      aria-label={`Inspect ${tr.version_tag}`}
                      className="group flex h-full flex-1 items-end focus:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-1"
                    >
                      <span
                        style={{ height: `${pct}%` }}
                        className={`w-full rounded-t-[3px] transition-opacity ${barColor} ${
                          hoveredTrace && !active ? "opacity-40" : "opacity-90 hover:opacity-100"
                        }`}
                      />
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </section>

        {/* Top Span Types & Latency */}
        <section className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)] lg:col-span-5">
          <div className="flex items-start justify-between gap-2">
            <div>
              <h2 className="text-[13px] font-semibold text-ink">Top spans by call volume</h2>
              <p className="text-[11px] text-ink-subtle">Aggregated across all recorded traces</p>
            </div>
            <span className="font-mono text-[10px] text-ink-subtle tabular-nums">
              {cassetteCount} {cassetteCount === 1 ? "cassette" : "cassettes"}
            </span>
          </div>

          <div className="mt-4 space-y-3">
            {topSpans.length === 0 ? (
              <div className="py-12 text-center text-xs text-ink-subtle">No span metrics yet.</div>
            ) : (
              topSpans.map((sp) => {
                const widthPct = Math.max(4, (sp.calls / maxSpanCalls) * 100);
                return (
                  <div key={`${sp.name}-${sp.span_type}`} className="space-y-1">
                    <div className="flex items-center justify-between gap-2 text-[11.5px]">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span className="truncate font-mono font-medium text-ink">{sp.name}</span>
                        <span className="rounded bg-subtle px-1.5 py-px font-mono text-[9.5px] text-ink-subtle">
                          {sp.span_type}
                        </span>
                      </div>
                      <div className="flex shrink-0 items-center gap-2 font-mono text-[10.5px] text-ink-muted tabular-nums">
                        <span>{formatDuration(sp.avg_ms)} avg</span>
                        <span className="text-ink font-medium">{sp.calls}×</span>
                        {sp.errors > 0 && <span className="text-err">{sp.errors} err</span>}
                      </div>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-subtle">
                      <div
                        className={`h-full rounded-full ${sp.errors > 0 ? "bg-warn" : "bg-accent/85"}`}
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>
      </div>

      {/* Secondary Telemetry Row */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <section className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)] lg:col-span-4">
          <h2 className="text-[13px] font-semibold text-ink">Run health breakdown</h2>
          <p className="text-[11px] text-ink-subtle">
            {outcomes.total > 0 ? `${(100 - outcomes.errorRatePct).toFixed(1)}% success rate across stored runs` : "No runs yet"}
          </p>

          {outcomes.total > 0 && (
            <>
              <div className="mt-3.5 flex h-2.5 w-full overflow-hidden rounded-full bg-subtle">
                <span
                  className="bg-ok"
                  style={{ width: `${(outcomes.cleanOk / outcomes.total) * 100}%` }}
                  title="Clean OK"
                />
                <span
                  className="bg-warn"
                  style={{ width: `${(outcomes.chaosOk / outcomes.total) * 100}%` }}
                  title="Chaos OK"
                />
                <span
                  className="bg-err"
                  style={{ width: `${(outcomes.error / outcomes.total) * 100}%` }}
                  title="Error"
                />
                {outcomes.running > 0 && (
                  <span
                    className="bg-accent"
                    style={{ width: `${(outcomes.running / outcomes.total) * 100}%` }}
                    title="Running"
                  />
                )}
              </div>
              <dl className="mt-3.5 grid grid-cols-2 gap-x-4 gap-y-2 text-[11.5px]">
                <div className="flex items-center justify-between">
                  <dt className="flex items-center gap-1.5 text-ink-muted">
                    <span className="h-2 w-2 rounded-full bg-ok" /> Clean OK
                  </dt>
                  <dd className="font-mono font-medium text-ink tabular-nums">{outcomes.cleanOk}</dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="flex items-center gap-1.5 text-ink-muted">
                    <span className="h-2 w-2 rounded-full bg-warn" /> Chaos
                  </dt>
                  <dd className="font-mono font-medium text-ink tabular-nums">{outcomes.chaos}</dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="flex items-center gap-1.5 text-ink-muted">
                    <span className="h-2 w-2 rounded-full bg-err" /> Errors
                  </dt>
                  <dd className="font-mono font-medium text-ink tabular-nums">{outcomes.error}</dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="flex items-center gap-1.5 text-ink-muted">
                    <span className="h-2 w-2 rounded-full bg-accent" /> Forks
                  </dt>
                  <dd className="font-mono font-medium text-ink tabular-nums">{outcomes.forked}</dd>
                </div>
              </dl>
            </>
          )}
        </section>

        <section className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)] lg:col-span-8">
          <div className="flex items-start justify-between gap-2">
            <div>
              <h2 className="text-[13px] font-semibold text-ink">Eval gate history</h2>
              <p className="text-[11px] text-ink-subtle">Overall score across regression suite runs</p>
            </div>
            <button onClick={onOpenEvals} className="text-[11px] font-medium text-accent hover:underline">
              View evals →
            </button>
          </div>
          {evalHistory.length === 0 ? (
            <div className="flex h-24 items-center justify-center text-xs text-ink-subtle">
              No eval runs recorded yet.
            </div>
          ) : (
            <div className="relative mt-4 flex h-24 items-end gap-2 border-b border-line pr-14 pb-0.5">
              <div
                className="pointer-events-none absolute inset-x-0 border-t border-dashed border-ink-subtle/50"
                style={{ bottom: `${(evalHistory[evalHistory.length - 1]?.fail_below ?? 0.8) * 100}%` }}
              >
                <span className="absolute -top-2 right-0 bg-surface pl-1 font-mono text-[9.5px] text-ink-subtle tabular-nums">
                  gate {((evalHistory[evalHistory.length - 1]?.fail_below ?? 0.8) * 100).toFixed(0)}%
                </span>
              </div>
              {evalHistory.map((r) => (
                <button
                  key={r.id}
                  onClick={onOpenEvals}
                  title={`${r.suite_name}: ${(r.overall_score * 100).toFixed(1)}% (${r.passed_gate ? "PASS" : "FAIL"})`}
                  className="group flex h-full flex-1 flex-col items-center justify-end gap-1"
                >
                  <span className="font-mono text-[9.5px] text-ink-subtle opacity-0 transition group-hover:opacity-100 tabular-nums">
                    {(r.overall_score * 100).toFixed(0)}%
                  </span>
                  <span
                    className={`w-full max-w-[38px] rounded-t-[3px] ${r.passed_gate ? "bg-ok/85 hover:bg-ok" : "bg-err/85 hover:bg-err"}`}
                    style={{ height: `${Math.max(8, r.overall_score * 100)}%` }}
                  />
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* Full-Width Sortable Traces Table */}
      <section className="overflow-hidden rounded-lg border border-line bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
          <div className="flex items-center gap-2">
            <h2 className="text-[13px] font-semibold text-ink">Recent traces</h2>
            <span className="rounded-full bg-subtle px-2 py-0.5 font-mono text-[10px] text-ink-muted tabular-nums">
              {tableRows.length}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-md border border-line bg-canvas p-0.5 text-[11px]">
              {(["all", "ok", "error", "fork", "chaos"] as TableFilter[]).map((f) => (
                <button
                  key={f}
                  onClick={() => setTableFilter(f)}
                  className={`rounded px-2 py-0.5 font-medium transition ${
                    tableFilter === f ? "bg-surface text-ink shadow-xs" : "text-ink-muted hover:text-ink"
                  }`}
                >
                  {f === "ok" ? "OK" : f.charAt(0).toUpperCase() + f.slice(1)}
                </button>
              ))}
            </div>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search tag, agent, input…"
              className="w-52 rounded-md border border-line bg-canvas px-2.5 py-1 text-[11.5px] text-ink placeholder:text-ink-subtle focus:border-accent focus:outline-none"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-[12px]">
            <thead className="border-b border-line bg-subtle/60 text-[10.5px] font-medium uppercase tracking-wider text-ink-subtle">
              <tr>
                <th className="px-4 py-2">Status</th>
                <th className="px-4 py-2">Trace / Version</th>
                <th className="hidden px-4 py-2 md:table-cell">Input</th>
                <th className="px-4 py-2">
                  <button onClick={() => toggleSort("spans")} className="inline-flex items-center gap-1 uppercase hover:text-ink">
                    Spans <SortIcon field="spans" />
                  </button>
                </th>
                <th className="px-4 py-2">
                  <button onClick={() => toggleSort("tokens")} className="inline-flex items-center gap-1 uppercase hover:text-ink">
                    Tokens <SortIcon field="tokens" />
                  </button>
                </th>
                <th className="px-4 py-2">
                  <button onClick={() => toggleSort("latency")} className="inline-flex items-center gap-1 uppercase hover:text-ink">
                    Latency <SortIcon field="latency" />
                  </button>
                </th>
                <th className="px-4 py-2 text-right">
                  <button onClick={() => toggleSort("created")} className="inline-flex items-center gap-1 uppercase hover:text-ink">
                    When <SortIcon field="created" />
                  </button>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/70">
              {tableRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-xs text-ink-subtle">
                    No traces match the current filter.
                  </td>
                </tr>
              ) : (
                tableRows.map((tr) => {
                  const totalTok = tr.total_tokens_in + tr.total_tokens_out;
                  const latPct = Math.max(2, (tr.total_latency_ms / chartMax) * 100);
                  const isErr = tr.status === "error";
                  const isChaos = tr.tags.includes("chaos");
                  return (
                    <tr
                      key={tr.id}
                      onClick={() => onSelectTrace(tr.id)}
                      className="cursor-pointer transition hover:bg-subtle/70"
                    >
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                            isErr
                              ? "border-err-line bg-err-soft text-err"
                              : isChaos
                                ? "border-warn-line bg-warn-soft text-warn"
                                : "border-ok-line bg-ok-soft text-ok"
                          }`}
                        >
                          <span
                            className={`h-1.5 w-1.5 rounded-full ${isErr ? "bg-err" : isChaos ? "bg-warn" : "bg-ok"}`}
                          />
                          {isErr ? "error" : isChaos ? "chaos" : "ok"}
                        </span>
                      </td>
                      <td className="px-4 py-2.5">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectTrace(tr.id);
                          }}
                          className="text-left focus:outline-none focus-visible:underline focus-visible:text-accent"
                        >
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono text-[12px] font-medium text-ink">
                              {tr.parent_trace_id ? "↳ " : ""}
                              {tr.version_tag}
                            </span>
                          </div>
                          <div className="font-mono text-[10px] text-ink-subtle">
                            {tr.id} · {tr.agent_name}
                          </div>
                        </button>
                      </td>
                      <td className="hidden max-w-[300px] truncate px-4 py-2.5 text-[12px] text-ink-muted md:table-cell">
                        {tr.input_summary || "—"}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-[11.5px] text-ink-muted tabular-nums">{tr.span_count}</td>
                      <td className="px-4 py-2.5 font-mono text-[11.5px] text-ink-muted tabular-nums">
                        {totalTok.toLocaleString()}
                      </td>
                      <td className="px-4 py-2.5">
                        <div className="flex items-center gap-2">
                          <div className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-subtle sm:block">
                            <div
                              className={`h-full rounded-full ${isErr ? "bg-err" : isChaos ? "bg-warn" : "bg-accent"}`}
                              style={{ width: `${latPct}%` }}
                            />
                          </div>
                          <span className="font-mono text-[11.5px] font-medium text-ink tabular-nums">
                            {formatDuration(tr.total_latency_ms)}
                          </span>
                        </div>
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-[11px] text-ink-subtle tabular-nums">
                        {formatRelativeTime(tr.created_at)} ago
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function KpiCard({
  label,
  value,
  sub,
  valueTone = "ink",
}: {
  label: string;
  value: string;
  sub: React.ReactNode;
  valueTone?: "ink" | "ok" | "err";
}) {
  const toneClass = valueTone === "ok" ? "text-ok" : valueTone === "err" ? "text-err" : "text-ink";
  return (
    <div className="rounded-lg border border-line bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
      <div className="text-[11px] font-medium text-ink-muted">{label}</div>
      <div className={`mt-1.5 font-mono text-[22px] font-semibold tracking-[-0.02em] tabular-nums ${toneClass}`}>
        {value}
      </div>
      <div className="mt-1 text-[11px] text-ink-subtle tabular-nums">{sub}</div>
    </div>
  );
}
