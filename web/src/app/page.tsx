"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { BookmarkPlus, Check, Copy, Download, FileCode2, GitCompare, Link2, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAgentReplay, type Tab } from "@/hooks/useAgentReplay";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { TraceSidebar, filterTracesList } from "@/components/TraceSidebar";
import { CommandPalette } from "@/components/CommandPalette";
import { PlaygroundPanel } from "@/components/PlaygroundPanel";
import { PromptArenaPanel } from "@/components/PromptArenaPanel";
import { DiagnosisCard } from "@/components/DiagnosisCard";
import { SpanWaterfall } from "@/components/SpanWaterfall";
import { TraceDAG } from "@/components/TraceDAG";
import { SpanInspector } from "@/components/SpanInspector";
import { DiffPanel } from "@/components/DiffPanel";
import { EvalBoard } from "@/components/EvalBoard";
import { ChaosCassettesPanel } from "@/components/ChaosCassettesPanel";
import { AddEvalCaseModal } from "@/components/AddEvalCaseModal";
import { formatDuration } from "@/lib/time";

const TABS: Array<{ id: Tab; label: string; key: string }> = [
  { id: "playground", label: "Playground", key: "1" },
  { id: "arena", label: "Arena", key: "2" },
  { id: "dag", label: "Traces", key: "3" },
  { id: "diff", label: "Diff", key: "4" },
  { id: "evals", label: "Evals", key: "5" },
  { id: "chaos", label: "Chaos", key: "6" },
];

export default function HomePage() {
  const ar = useAgentReplay();
  const [cmdOpen, setCmdOpen] = useState(false);
  const [traceView, setTraceView] = useState<"waterfall" | "graph">("waterfall");
  const [showOutput, setShowOutput] = useState(true);
  const [linkCopied, setLinkCopied] = useState(false);
  const filterRef = useRef<HTMLInputElement>(null);

  const copyShareLink = useCallback(() => {
    if (typeof window === "undefined") return;
    navigator.clipboard.writeText(window.location.href).catch(() => {});
    setLinkCopied(true);
    ar.notify("Copied trace permalink");
    setTimeout(() => setLinkCopied(false), 1600);
  }, [ar.notify]);

  // Global keyboard shortcuts (Cmd/Ctrl+K, /, 1-6, j/k/ArrowUp/ArrowDown)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((o) => !o);
        return;
      }
      if (cmdOpen || ar.evalModalOpen) return;
      const el = document.activeElement;
      const typing = el && ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
      if (typing) return;

      if (e.key === "/") {
        e.preventDefault();
        filterRef.current?.focus();
      } else if (e.key >= "1" && e.key <= "6") {
        const match = TABS[Number(e.key) - 1];
        if (match) ar.setTab(match.id);
      } else if (e.key === "j" || e.key === "ArrowDown" || e.key === "k" || e.key === "ArrowUp") {
        const list = filterTracesList(ar.traces, ar.chip, ar.filter);
        if (!list.length) return;
        e.preventDefault();
        const idx = list.findIndex((t) => t.id === ar.selectedTraceId);
        const delta = e.key === "j" || e.key === "ArrowDown" ? 1 : -1;
        const nextIdx = idx === -1 ? 0 : Math.max(0, Math.min(list.length - 1, idx + delta));
        ar.selectTrace(list[nextIdx].id, ar.tab === "playground");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cmdOpen, ar.evalModalOpen, ar.traces, ar.chip, ar.filter, ar.selectedTraceId, ar.tab, ar.setTab, ar.selectTrace]);

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#0a0a0b] text-zinc-100">
      <WorkspaceHeader
        geminiReady={ar.geminiReady}
        analytics={ar.analytics}
        cassetteCount={ar.cassettes.length}
        onRefresh={ar.loadAll}
        onOpenCommand={() => setCmdOpen(true)}
      />

      <CommandPalette
        open={cmdOpen}
        traces={ar.traces}
        hasActiveTrace={Boolean(ar.detail)}
        onClose={() => setCmdOpen(false)}
        onNavigate={ar.setTab}
        onSelectTrace={(id) => ar.selectTrace(id, true)}
        onRunEval={ar.handleRunEval}
        onDiagnose={ar.handleDiagnose}
        onCopyLink={copyShareLink}
        onNewThread={() => {
          ar.setChatTurns([]);
          ar.setChatSessionId("");
          ar.setLiveEvents([]);
          ar.setTab("playground");
        }}
      />

      <AddEvalCaseModal
        open={ar.evalModalOpen}
        trace={ar.detail?.trace || null}
        busy={ar.busy}
        onClose={() => ar.setEvalModalOpen(false)}
        onSave={ar.handleSaveEvalCase}
      />

      {ar.error && (
        <div className="shrink-0 border-b border-red-500/30 bg-red-500/10 px-4 py-1.5 text-xs text-red-300">
          {ar.error}
        </div>
      )}
      {ar.toast && (
        <div className="fixed bottom-4 right-4 z-50 rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-100 shadow-xl">
          {ar.toast}
        </div>
      )}

      {/* Full-viewport IDE split shell */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="hidden h-full w-[264px] shrink-0 lg:block">
          <TraceSidebar
            traces={ar.traces}
            loading={ar.loading}
            selectedTraceId={ar.selectedTraceId}
            filter={ar.filter}
            chip={ar.chip}
            inputRef={filterRef}
            onChangeFilter={ar.setFilter}
            onChangeChip={ar.setChip}
            onSelectTrace={(id) => ar.selectTrace(id, ar.tab === "playground")}
          />
        </div>

        <section className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {/* Crisp top view tab strip */}
          <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-zinc-800/90 bg-[#0d0d0f] px-4">
            <nav className="flex h-full items-center gap-0.5" aria-label="Workspace views">
              {TABS.map((t) => {
                const active = ar.tab === t.id;
                return (
                  <button
                    key={t.id}
                    onClick={() => ar.setTab(t.id)}
                    className={`group relative flex h-full items-center gap-1.5 px-3 text-[12px] font-medium transition ${
                      active ? "text-zinc-100" : "text-zinc-500 hover:text-zinc-200"
                    }`}
                  >
                    <span>{t.label}</span>
                    <span className="hidden font-mono text-[9px] text-zinc-700 group-hover:inline">{t.key}</span>
                    {active && <span className="absolute inset-x-1 bottom-0 h-[1.5px] bg-zinc-100" />}
                  </button>
                );
              })}
            </nav>

            {ar.detail && ar.tab === "dag" && (
              <div className="flex items-center gap-1">
                <button
                  onClick={copyShareLink}
                  title="Copy trace permalink"
                  className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
                >
                  {linkCopied ? <Check className="h-3 w-3 text-emerald-400" /> : <Link2 className="h-3 w-3" />}
                  <span className="hidden xl:inline">{linkCopied ? "Copied" : "Link"}</span>
                </button>
                <button
                  onClick={ar.handleDiagnose}
                  disabled={ar.busy}
                  className="rounded px-2 py-1 text-[11px] font-medium text-zinc-300 transition hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-40"
                >
                  Diagnose
                </button>
                {ar.detail.trace.parent_trace_id && (
                  <button
                    onClick={() => {
                      ar.setBaselineId(ar.detail!.trace.parent_trace_id!);
                      ar.setCandidateId(ar.detail!.trace.id);
                      ar.setTab("diff");
                    }}
                    className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
                  >
                    <GitCompare className="h-3 w-3" /> <span className="hidden xl:inline">Diff parent</span>
                  </button>
                )}
                <button
                  onClick={() => ar.setEvalModalOpen(true)}
                  className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
                >
                  <BookmarkPlus className="h-3 w-3" /> <span className="hidden xl:inline">Eval</span>
                </button>
                <a
                  href={api.reportUrl(ar.detail.trace.id)}
                  title="Download HTML report"
                  className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
                >
                  <FileCode2 className="h-3 w-3" /> <span className="hidden xl:inline">HTML</span>
                </a>
                <button
                  onClick={ar.handleDownloadOtel}
                  title="Export OTLP/JSON"
                  className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
                >
                  <Download className="h-3 w-3" /> <span className="hidden xl:inline">OTLP</span>
                </button>
                <button
                  onClick={() => ar.handleDeleteTrace(ar.detail!.trace.id)}
                  title="Delete trace"
                  className="inline-flex items-center rounded p-1 text-zinc-500 transition hover:bg-red-500/10 hover:text-red-400"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            )}
          </div>

          {/* Active View Body */}
          {ar.tab === "dag" ? (
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              {/* Trace summary breadcrumb bar */}
              {ar.detail && (
                <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-zinc-800/80 bg-[#0a0a0b] px-4 py-2">
                  <div className="flex min-w-0 items-center gap-2 text-xs">
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        ar.detail.trace.status === "ok"
                          ? "bg-emerald-500"
                          : ar.detail.trace.status === "error"
                            ? "bg-red-500"
                            : "bg-amber-500"
                      }`}
                    />
                    {ar.detail.trace.parent_trace_id && (
                      <>
                        <button
                          onClick={() => ar.selectTrace(ar.detail!.trace.parent_trace_id!)}
                          className="font-mono text-[11px] text-zinc-500 hover:text-zinc-200"
                        >
                          {ar.detail.trace.parent_trace_id}
                        </button>
                        <span className="text-zinc-700">/</span>
                      </>
                    )}
                    <span className="font-mono text-[12px] font-medium text-zinc-100">
                      {ar.detail.trace.version_tag}
                    </span>
                    <span className="hidden truncate text-[11px] text-zinc-500 md:inline">
                      {ar.detail.trace.input_summary}
                    </span>
                  </div>

                  <div className="flex shrink-0 items-center gap-3">
                    <div className="hidden items-center gap-2.5 font-mono text-[10.5px] text-zinc-500 tabular-nums sm:flex">
                      <span>{formatDuration(ar.detail.trace.total_latency_ms)}</span>
                      <span>{ar.detail.trace.total_tokens_in + ar.detail.trace.total_tokens_out}t</span>
                      {ar.detail.cost && <span>${ar.detail.cost.estimated_usd.toFixed(5)}</span>}
                    </div>
                    <div className="flex rounded-md border border-zinc-800 bg-[#0d0d0f] p-0.5 text-[11px]">
                      <button
                        onClick={() => setTraceView("waterfall")}
                        className={`rounded px-2 py-0.5 font-medium transition ${
                          traceView === "waterfall" ? "bg-zinc-800 text-zinc-100" : "text-zinc-500 hover:text-zinc-300"
                        }`}
                      >
                        Waterfall
                      </button>
                      <button
                        onClick={() => setTraceView("graph")}
                        className={`rounded px-2 py-0.5 font-medium transition ${
                          traceView === "graph" ? "bg-zinc-800 text-zinc-100" : "text-zinc-500 hover:text-zinc-300"
                        }`}
                      >
                        Graph
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* Split Waterfall/Graph + Docked Inspector */}
              <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden xl:grid-cols-[minmax(0,1fr)_364px]">
                <div className="flex min-h-0 min-w-0 flex-col overflow-hidden">
                  <div className="min-h-0 flex-1 overflow-hidden">
                    {traceView === "waterfall" ? (
                      <SpanWaterfall
                        spans={ar.detail?.spans || []}
                        selectedSpanId={ar.selectedSpan?.id || null}
                        onSelectSpan={ar.setSelectedSpan}
                      />
                    ) : (
                      <TraceDAG
                        traceKey={ar.detail?.trace.id}
                        spans={ar.detail?.spans || []}
                        selectedSpanId={ar.selectedSpan?.id || null}
                        onSelectSpan={ar.setSelectedSpan}
                      />
                    )}
                  </div>

                  {ar.diagnosis && (
                    <div className="max-h-[42%] shrink-0 overflow-y-auto border-t border-zinc-800/90 bg-[#0d0d0f] p-3">
                      <DiagnosisCard
                        diagnosis={ar.diagnosis}
                        onClose={() => ar.setDiagnosis(null)}
                        onTestFixInArena={(suggested) => {
                          if (ar.detail) ar.setArenaTraceId(ar.detail.trace.id);
                          ar.setArenaPromptB(suggested);
                          ar.setTab("arena");
                        }}
                      />
                    </div>
                  )}

                  {ar.detail && (
                    <div className="shrink-0 border-t border-zinc-800/90 bg-[#0d0d0f]">
                      <div className="flex items-center justify-between px-4 py-1.5">
                        <button
                          onClick={() => setShowOutput((s) => !s)}
                          className="text-[11px] font-medium text-zinc-400 hover:text-zinc-200"
                        >
                          {showOutput ? "▾" : "▸"} Output · <span className="font-mono text-zinc-500">{ar.detail.trace.agent_name}</span>
                        </button>
                        <button
                          onClick={() => {
                            navigator.clipboard.writeText(JSON.stringify(ar.detail!.trace.final_output ?? null, null, 2)).catch(() => {});
                            ar.notify("Copied final output JSON");
                          }}
                          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-zinc-500 hover:bg-zinc-800 hover:text-zinc-200"
                        >
                          <Copy className="h-2.5 w-2.5" /> Copy JSON
                        </button>
                      </div>
                      {showOutput && (
                        <pre className="max-h-32 overflow-auto border-t border-zinc-800/60 bg-[#09090b] px-4 py-2.5 text-[11px] leading-relaxed text-zinc-300 whitespace-pre-wrap break-all">
                          {JSON.stringify(ar.detail.trace.final_output ?? null, null, 2)}
                        </pre>
                      )}
                    </div>
                  )}
                </div>

                <SpanInspector
                  span={ar.selectedSpan}
                  redteamSuggestions={ar.redteam}
                  busy={ar.busy}
                  onFork={ar.handleFork}
                  onGenerateRedteam={ar.handleRedteam}
                  onExportCassette={ar.handleExportCassette}
                />
              </div>
            </div>
          ) : (
            <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
              <div className="mx-auto max-w-6xl">
                {ar.tab === "playground" && (
                  <PlaygroundPanel
                    config={ar.pgConfig}
                    lastRun={ar.lastLiveRun}
                    liveEvents={ar.liveEvents}
                    chatTurns={ar.chatTurns}
                    busy={ar.busy}
                    onRun={ar.handlePlaygroundRun}
                    onNewChat={() => {
                      ar.setChatTurns([]);
                      ar.setChatSessionId("");
                      ar.setLiveEvents([]);
                      ar.notify("Started new thread");
                    }}
                    onOpenDag={(id) => ar.selectTrace(id, true)}
                    onSendToArena={(id) => {
                      ar.setArenaTraceId(id);
                      ar.setTab("arena");
                    }}
                  />
                )}

                {ar.tab === "arena" && (
                  <PromptArenaPanel
                    traces={ar.traces}
                    config={ar.pgConfig}
                    initialTraceId={ar.arenaTraceId}
                    initialPromptB={ar.arenaPromptB}
                    result={ar.arenaResult}
                    busy={ar.busy}
                    onRace={ar.handleRaceArena}
                  />
                )}

                {ar.tab === "diff" && (
                  <DiffPanel
                    traces={ar.traces}
                    baselineId={ar.baselineId}
                    candidateId={ar.candidateId}
                    diff={ar.diff}
                    onChangeBaseline={ar.setBaselineId}
                    onChangeCandidate={ar.setCandidateId}
                  />
                )}

                {ar.tab === "evals" && (
                  <EvalBoard
                    runs={ar.evalRuns}
                    suite={ar.suite}
                    busy={ar.busy}
                    onRunEval={ar.handleRunEval}
                    onFeedback={ar.handleFeedback}
                    onDeleteCase={ar.handleDeleteEvalCase}
                  />
                )}

                {ar.tab === "chaos" && (
                  <ChaosCassettesPanel
                    traces={ar.traces}
                    selectedTraceId={ar.selectedTraceId}
                    cassettes={ar.cassettes}
                    sweep={ar.sweep}
                    busy={ar.busy}
                    onRunSweep={ar.handleRunSweep}
                    onDeleteCassette={ar.handleDeleteCassette}
                    onInspectFork={(id) => ar.selectTrace(id, true)}
                  />
                )}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
