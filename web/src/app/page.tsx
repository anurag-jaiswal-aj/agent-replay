"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Activity, Download, Flame, GitCompare, GitFork, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import type {
  AnalyticsSummary,
  Cassette,
  ChaosSweepResult,
  EvalRun,
  RedTeamSuggestion,
  Span,
  Trace,
  TraceDetail,
  TraceDiff,
} from "@/lib/types";
import { TraceDAG } from "@/components/TraceDAG";
import { SpanInspector } from "@/components/SpanInspector";
import { DiffPanel } from "@/components/DiffPanel";
import { EvalBoard } from "@/components/EvalBoard";
import { ChaosCassettesPanel } from "@/components/ChaosCassettesPanel";

type Tab = "dag" | "diff" | "evals" | "chaos";
type FilterChip = "all" | "ok" | "error" | "fork" | "chaos";

export default function HomePage() {
  const [tab, setTab] = useState<Tab>("dag");
  const [traces, setTraces] = useState<Trace[]>([]);
  const [selectedTraceId, setSelectedTraceId] = useState<string>("");
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [selectedSpan, setSelectedSpan] = useState<Span | null>(null);
  const [redteam, setRedteam] = useState<RedTeamSuggestion[]>([]);
  const [baselineId, setBaselineId] = useState<string>("");
  const [candidateId, setCandidateId] = useState<string>("");
  const [diff, setDiff] = useState<TraceDiff | null>(null);
  const [evalRuns, setEvalRuns] = useState<EvalRun[]>([]);
  const [cassettes, setCassettes] = useState<Cassette[]>([]);
  const [sweep, setSweep] = useState<ChaosSweepResult | null>(null);
  const [analytics, setAnalytics] = useState<AnalyticsSummary | null>(null);
  const [geminiReady, setGeminiReady] = useState(false);
  const [filter, setFilter] = useState("");
  const [chip, setChip] = useState<FilterChip>("all");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const notify = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3500);
  };

  const loadAll = useCallback(async () => {
    try {
      setError(null);
      const [h, an, trs, evs, cs] = await Promise.all([
        api.health(),
        api.analytics(),
        api.listTraces(),
        api.listEvals(),
        api.listCassettes(),
      ]);
      setGeminiReady(h.gemini_configured);
      setAnalytics(an);
      setTraces(trs);
      setEvalRuns(evs);
      setCassettes(cs);
      if (trs.length && (!selectedTraceId || !trs.some((t) => t.id === selectedTraceId))) {
        const base = trs.find((t) => t.tags.includes("baseline")) || trs[0];
        setSelectedTraceId(base.id);
        setBaselineId(base.id);
        const fork = trs.find((t) => t.parent_trace_id === base.id) || trs[0];
        setCandidateId(fork.id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reach AgentReplay backend on :8000");
    }
  }, [selectedTraceId]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!selectedTraceId) return;
    api
      .getTrace(selectedTraceId)
      .then((d) => {
        setDetail(d);
        setSelectedSpan(d.spans[0] || null);
        setRedteam([]);
      })
      .catch((e) => setError(String(e)));
  }, [selectedTraceId]);

  useEffect(() => {
    if (!baselineId || !candidateId) return;
    api
      .diff(baselineId, candidateId)
      .then(setDiff)
      .catch(() => setDiff(null));
  }, [baselineId, candidateId]);

  const handleFork = async (opts: { fault: string; overrideJson: string; versionTag: string }) => {
    if (!detail || !selectedSpan) return;
    setBusy(true);
    try {
      let overrides: Record<string, unknown> = {};
      if (!opts.fault) {
        const parsed = JSON.parse(opts.overrideJson);
        overrides = { [selectedSpan.id]: parsed };
      }
      const chaosRules = opts.fault
        ? [{ target_name: selectedSpan.name, target_type: selectedSpan.span_type, fault: opts.fault }]
        : [];
      const created = await api.forkTrace(detail.trace.id, {
        fork_from_span_id: selectedSpan.id,
        span_overrides: overrides,
        chaos_rules: chaosRules,
        version_tag: opts.versionTag || "ui-fork",
      });
      await loadAll();
      setBaselineId(detail.trace.id);
      setCandidateId(created.trace.id);
      setSelectedTraceId(created.trace.id);
      notify(`Created fork ${created.trace.id} (${created.trace.status})`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Fork failed");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteTrace = async (id: string) => {
    setBusy(true);
    try {
      await api.deleteTrace(id);
      setDetail(null);
      setSelectedTraceId("");
      await loadAll();
      notify(`Deleted trace ${id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadTrace = () => {
    if (!detail) return;
    const blob = new Blob([JSON.stringify(detail, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${detail.trace.id}.trace.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleRedteam = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      const rules = await api.redteam(detail.trace.id, geminiReady);
      setRedteam(rules);
      notify(`Generated ${rules.length} adversarial rules`);
    } finally {
      setBusy(false);
    }
  };

  const handleExportCassette = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      const c = await api.exportCassette(detail.trace.id);
      await loadAll();
      notify(`Saved cassette ${c.id}`);
    } finally {
      setBusy(false);
    }
  };

  const handleRunSweep = async (traceId: string, persistForks: boolean) => {
    setBusy(true);
    try {
      const result = await api.chaosSweep(traceId, { max_rules: 8, persist_forks: persistForks, use_gemini: geminiReady });
      setSweep(result);
      if (persistForks) await loadAll();
      notify(`Chaos sweep complete — resilience ${(result.resilience_score * 100).toFixed(0)}%`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Chaos sweep failed");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteCassette = async (id: string) => {
    await api.deleteCassette(id);
    await loadAll();
    notify(`Deleted cassette ${id}`);
  };

  const handleRunEval = async () => {
    setBusy(true);
    try {
      const run = await api.runEval(true);
      await loadAll();
      setTab("evals");
      notify(`Eval ${run.passed_gate ? "PASS" : "FAIL"} (${(run.overall_score * 100).toFixed(0)}%)`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Eval failed");
    } finally {
      setBusy(false);
    }
  };

  const handleFeedback = async (runId: string, caseId: string, judgePassed: boolean, humanPassed: boolean) => {
    const res = await api.submitFeedback({
      eval_run_id: runId,
      case_id: caseId,
      judge_passed: judgePassed,
      human_passed: humanPassed,
    });
    await loadAll();
    notify(`Recorded human label — judge agreement: ${res.agreement !== null ? `${(res.agreement * 100).toFixed(0)}%` : "n/a"}`);
  };

  const filteredTraces = traces.filter((t) => {
    if (chip === "ok" && t.status !== "ok") return false;
    if (chip === "error" && t.status !== "error") return false;
    if (chip === "fork" && !t.parent_trace_id) return false;
    if (chip === "chaos" && !t.tags.includes("chaos")) return false;
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    return (
      t.id.toLowerCase().includes(q) ||
      t.version_tag.toLowerCase().includes(q) ||
      t.agent_name.toLowerCase().includes(q) ||
      t.tags.some((tg) => tg.toLowerCase().includes(q))
    );
  });

  return (
    <div className="min-h-screen bg-[#090b10] text-slate-100">
      <header className="sticky top-0 z-20 border-b border-[#1c2333] bg-[#0b0e15]/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-5 py-3">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-cyan-500/40 bg-cyan-500/15 text-cyan-300">
              <GitFork className="h-4 w-4" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-tight text-white">AgentReplay</h1>
              <p className="text-[11px] text-slate-400">Flight Recorder · MCP Proxy · Chaos Tester · 3-Tier Eval Gate</p>
            </div>
          </div>

          {analytics && (
            <div className="hidden flex-wrap items-center gap-2 font-mono text-[11px] lg:flex">
              <Pill label="traces" value={String(analytics.total_traces)} />
              <Pill label="forks" value={String(analytics.forked_traces)} color="text-cyan-300" />
              <Pill label="cassettes" value={String(analytics.cassette_count ?? cassettes.length)} color="text-violet-300" />
              <Pill label="errors" value={String(analytics.error_traces)} color={analytics.error_traces ? "text-red-300" : "text-slate-200"} />
              <Pill label="avg" value={`${analytics.avg_latency_ms.toFixed(0)}ms`} />
              <Pill label="engine" value={analytics.engine} color="text-emerald-300" />
              <Pill label="gemini" value={geminiReady ? "live" : "offline $0"} color={geminiReady ? "text-emerald-300" : "text-amber-300"} />
            </div>
          )}

          <div className="flex items-center gap-2">
            <button
              onClick={loadAll}
              className="inline-flex items-center gap-1 rounded-lg border border-[#283146] bg-[#131823] px-2.5 py-1.5 text-xs text-slate-200 hover:bg-[#1c2333]"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </button>
          </div>
        </div>
      </header>

      {error && (
        <div className="mx-auto mt-3 max-w-[1600px] px-5">
          <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-2 text-xs text-red-200">{error}</div>
        </div>
      )}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 rounded-lg border border-cyan-500/40 bg-[#0f1623] px-4 py-2 text-xs text-cyan-200 shadow-lg">
          {toast}
        </div>
      )}

      <main className="mx-auto grid max-w-[1600px] grid-cols-1 gap-4 overflow-x-hidden px-5 py-4 lg:grid-cols-[268px_minmax(0,1fr)]">
        {/* Trace Sidebar */}
        <aside className="flex max-h-[calc(100vh-96px)] flex-col overflow-hidden rounded-xl border border-[#1f2636] bg-[#0d1119]">
          <div className="space-y-2 border-b border-[#1f2636] p-3">
            <input
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter traces by tag, id, version..."
              className="w-full rounded-lg border border-[#252f44] bg-[#090c12] px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
            />
            <div className="flex flex-wrap gap-1">
              {(["all", "ok", "error", "fork", "chaos"] as FilterChip[]).map((c) => (
                <button
                  key={c}
                  onClick={() => setChip(c)}
                  className={`rounded-md px-2 py-0.5 text-[10px] font-medium uppercase transition ${
                    chip === c
                      ? "bg-cyan-500/20 text-cyan-200 border border-cyan-500/40"
                      : "bg-[#141a26] text-slate-400 border border-transparent hover:text-slate-200"
                  }`}
                >
                  {c}
                </button>
              ))}
            </div>
          </div>
          <div className="flex-1 divide-y divide-[#181e2c] overflow-y-auto">
            {filteredTraces.length === 0 ? (
              <div className="p-4 text-center text-xs text-slate-500">No traces match filter.</div>
            ) : (
              filteredTraces.map((tr) => {
                const active = tr.id === selectedTraceId;
                return (
                  <button
                    key={tr.id}
                    onClick={() => setSelectedTraceId(tr.id)}
                    className={`w-full px-3 py-2.5 text-left transition ${active ? "bg-cyan-500/10" : "hover:bg-[#131926]"}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className={`truncate font-mono text-xs font-semibold ${tr.parent_trace_id ? "pl-2 text-cyan-200" : "text-white"}`}>
                        {tr.parent_trace_id ? "↳ " : ""}
                        {tr.version_tag}
                      </span>
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          tr.status === "ok" ? "bg-emerald-400" : tr.status === "error" ? "bg-red-400" : "bg-amber-400"
                        }`}
                      />
                    </div>
                    <div className="mt-0.5 flex items-center gap-2 font-mono text-[10px] text-slate-500">
                      <span>{tr.id}</span>
                      <span>· {tr.span_count}sp</span>
                      <span>· {tr.total_tokens_in + tr.total_tokens_out}t</span>
                    </div>
                    {tr.tags.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {tr.tags.map((tg) => (
                          <span
                            key={tg}
                            className={`rounded px-1.5 py-0.5 text-[9px] font-medium ${
                              tg === "chaos"
                                ? "bg-orange-500/20 text-orange-300"
                                : tg === "baseline"
                                  ? "bg-emerald-500/15 text-emerald-300"
                                  : tg === "mcp-proxy"
                                    ? "bg-amber-500/20 text-amber-300"
                                    : "bg-slate-700/50 text-slate-300"
                            }`}
                          >
                            {tg}
                          </span>
                        ))}
                      </div>
                    )}
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* Main Workspace */}
        <section className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex flex-wrap rounded-xl border border-[#1f2636] bg-[#0d1119] p-1 text-xs">
              <TabButton active={tab === "dag"} onClick={() => setTab("dag")} icon={<Activity className="h-3.5 w-3.5" />} label="Trace DAG & Fork" />
              <TabButton active={tab === "diff"} onClick={() => setTab("diff")} icon={<GitCompare className="h-3.5 w-3.5" />} label="Trajectory Diff" />
              <TabButton active={tab === "evals"} onClick={() => setTab("evals")} icon={<ShieldCheck className="h-3.5 w-3.5" />} label="Eval Pyramid" />
              <TabButton active={tab === "chaos"} onClick={() => setTab("chaos")} icon={<Flame className="h-3.5 w-3.5" />} label="Chaos & Cassettes" />
            </div>

            {detail && tab === "dag" && (
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                <span className="font-mono text-slate-300">{detail.trace.id}</span>
                {detail.trace.parent_trace_id && (
                  <button
                    onClick={() => {
                      setBaselineId(detail.trace.parent_trace_id!);
                      setCandidateId(detail.trace.id);
                      setTab("diff");
                    }}
                    className="rounded-md border border-cyan-500/40 bg-cyan-500/10 px-2 py-1 text-[11px] text-cyan-200 hover:bg-cyan-500/20"
                  >
                    Diff vs Parent
                  </button>
                )}
                <button
                  onClick={handleDownloadTrace}
                  title="Download trace JSON"
                  className="inline-flex items-center gap-1 rounded-md border border-[#2a3449] bg-[#131823] px-2 py-1 text-[11px] text-slate-300 hover:bg-[#1b2232]"
                >
                  <Download className="h-3 w-3" /> JSON
                </button>
                <button
                  onClick={() => handleDeleteTrace(detail.trace.id)}
                  title="Delete trace"
                  className="inline-flex items-center gap-1 rounded-md border border-red-500/30 bg-red-500/10 px-2 py-1 text-[11px] text-red-300 hover:bg-red-500/20"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            )}
          </div>

          {tab === "dag" && (
            <div className="grid min-w-0 grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
              <div className="min-w-0 space-y-3">
                <TraceDAG
                  traceKey={detail?.trace.id}
                  spans={detail?.spans || []}
                  selectedSpanId={selectedSpan?.id || null}
                  onSelectSpan={setSelectedSpan}
                />
                {detail && (
                  <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-3">
                    <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Final Trace Output</div>
                    <pre className="mt-1.5 max-h-32 overflow-auto rounded-lg bg-[#090c12] p-2.5 text-[11px] text-slate-200">
                      {JSON.stringify(detail.trace.final_output ?? null, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
              <SpanInspector
                span={selectedSpan}
                redteamSuggestions={redteam}
                busy={busy}
                onFork={handleFork}
                onGenerateRedteam={handleRedteam}
                onExportCassette={handleExportCassette}
              />
            </div>
          )}

          {tab === "diff" && (
            <DiffPanel
              traces={traces}
              baselineId={baselineId}
              candidateId={candidateId}
              diff={diff}
              onChangeBaseline={setBaselineId}
              onChangeCandidate={setCandidateId}
            />
          )}

          {tab === "evals" && (
            <EvalBoard runs={evalRuns} busy={busy} onRunEval={handleRunEval} onFeedback={handleFeedback} />
          )}

          {tab === "chaos" && (
            <ChaosCassettesPanel
              traces={traces}
              selectedTraceId={selectedTraceId}
              cassettes={cassettes}
              sweep={sweep}
              busy={busy}
              onRunSweep={handleRunSweep}
              onDeleteCassette={handleDeleteCassette}
              onInspectFork={(id) => {
                setSelectedTraceId(id);
                setTab("dag");
              }}
            />
          )}
        </section>
      </main>
    </div>
  );
}

function Pill({ label, value, color = "text-slate-100" }: { label: string; value: string; color?: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-md border border-[#1f2636] bg-[#111622] px-2 py-1">
      <span className="text-slate-500">{label}</span>
      <span className={color}>{value}</span>
    </span>
  );
}

function TabButton({ active, onClick, icon, label }: { active: boolean; onClick: () => void; icon: React.ReactNode; label: string }) {
  return (
    <button
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
        active ? "bg-cyan-500/20 text-cyan-200" : "text-slate-400 hover:text-slate-200"
      }`}
    >
      {icon}
      {label}
    </button>
  );
}
