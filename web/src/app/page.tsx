"use client";

import React from "react";
import { BookmarkPlus, Download, FileCode2, GitCompare, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAgentReplay, type Tab } from "@/hooks/useAgentReplay";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { TraceSidebar } from "@/components/TraceSidebar";
import { PlaygroundPanel } from "@/components/PlaygroundPanel";
import { PromptArenaPanel } from "@/components/PromptArenaPanel";
import { DiagnosisCard } from "@/components/DiagnosisCard";
import { TraceDAG } from "@/components/TraceDAG";
import { SpanInspector } from "@/components/SpanInspector";
import { DiffPanel } from "@/components/DiffPanel";
import { EvalBoard } from "@/components/EvalBoard";
import { ChaosCassettesPanel } from "@/components/ChaosCassettesPanel";
import { AddEvalCaseModal } from "@/components/AddEvalCaseModal";

const TABS: Array<{ id: Tab; label: string }> = [
  { id: "playground", label: "Playground" },
  { id: "arena", label: "Arena" },
  { id: "dag", label: "Traces" },
  { id: "diff", label: "Diff" },
  { id: "evals", label: "Evals" },
  { id: "chaos", label: "Chaos" },
];

export default function HomePage() {
  const ar = useAgentReplay();

  return (
    <div className="min-h-screen bg-[#0a0a0b] text-zinc-100">
      <WorkspaceHeader
        geminiReady={ar.geminiReady}
        analytics={ar.analytics}
        cassetteCount={ar.cassettes.length}
        onRefresh={ar.loadAll}
      />

      {ar.error && (
        <div className="mx-auto mt-3 max-w-[1600px] px-5">
          <div className="rounded-md border border-red-500/30 bg-red-500/10 px-3.5 py-2 text-xs text-red-300">{ar.error}</div>
        </div>
      )}
      {ar.toast && (
        <div className="fixed bottom-5 right-5 z-50 rounded-md border border-zinc-700 bg-zinc-900 px-3.5 py-2 text-xs text-zinc-100 shadow-lg">
          {ar.toast}
        </div>
      )}

      <AddEvalCaseModal
        open={ar.evalModalOpen}
        trace={ar.detail?.trace || null}
        busy={ar.busy}
        onClose={() => ar.setEvalModalOpen(false)}
        onSave={ar.handleSaveEvalCase}
      />

      <main className="mx-auto grid max-w-[1600px] grid-cols-1 gap-4 overflow-x-hidden px-5 py-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <TraceSidebar
          traces={ar.traces}
          loading={ar.loading}
          selectedTraceId={ar.selectedTraceId}
          filter={ar.filter}
          chip={ar.chip}
          onChangeFilter={ar.setFilter}
          onChangeChip={ar.setChip}
          onSelectTrace={(id) => ar.selectTrace(id, ar.tab === "playground")}
        />

        <section className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800/90">
            <nav className="flex items-center gap-1" aria-label="Workspace views">
              {TABS.map((t) => {
                const active = ar.tab === t.id;
                return (
                  <button
                    key={t.id}
                    onClick={() => ar.setTab(t.id)}
                    className={`-mb-px border-b-2 px-3 py-2 text-[12px] font-medium transition ${
                      active
                        ? "border-zinc-100 text-zinc-100"
                        : "border-transparent text-zinc-500 hover:border-zinc-700 hover:text-zinc-200"
                    }`}
                  >
                    {t.label}
                  </button>
                );
              })}
            </nav>

            {ar.detail && ar.tab === "dag" && (
              <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                <button
                  onClick={ar.handleDiagnose}
                  disabled={ar.busy}
                  className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] font-medium text-zinc-200 transition hover:border-zinc-700 hover:bg-zinc-800 disabled:opacity-50"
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
                    className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
                  >
                    <GitCompare className="h-3 w-3" /> Diff parent
                  </button>
                )}
                <button
                  onClick={() => ar.setEvalModalOpen(true)}
                  className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
                >
                  <BookmarkPlus className="h-3 w-3" /> Save eval
                </button>
                <a
                  href={api.reportUrl(ar.detail.trace.id)}
                  title="Download HTML report"
                  className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
                >
                  <FileCode2 className="h-3 w-3" /> HTML
                </a>
                <button
                  onClick={ar.handleDownloadOtel}
                  title="Export OTLP/JSON"
                  className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
                >
                  <Download className="h-3 w-3" /> OTLP
                </button>
                <button
                  onClick={() => ar.handleDeleteTrace(ar.detail!.trace.id)}
                  title="Delete trace"
                  className="inline-flex items-center rounded-md border border-zinc-800 bg-zinc-900 p-1 text-zinc-500 transition hover:border-red-500/40 hover:bg-red-500/10 hover:text-red-400"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            )}
          </div>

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

          {ar.tab === "dag" && (
            <div className="space-y-4">
              <div className="grid min-w-0 grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_356px]">
                <div className="min-w-0 space-y-3">
                  <TraceDAG
                    traceKey={ar.detail?.trace.id}
                    spans={ar.detail?.spans || []}
                    selectedSpanId={ar.selectedSpan?.id || null}
                    onSelectSpan={ar.setSelectedSpan}
                  />
                  {ar.detail && (
                    <div className="rounded-lg border border-zinc-800/90 bg-[#111113] p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] font-medium text-zinc-400">
                          Output · <span className="font-mono text-zinc-300">{ar.detail.trace.agent_name}</span>
                        </span>
                        <div className="flex items-center gap-2.5 font-mono text-[10px] tabular-nums">
                          {ar.detail.cost && (
                            <span className="text-zinc-400">
                              est. ${ar.detail.cost.estimated_usd.toFixed(5)}
                              {ar.detail.cost.replayed_spans > 0 ? ` · ${ar.detail.cost.replayed_spans} replayed` : ""}
                            </span>
                          )}
                          <span className="text-zinc-600">{ar.detail.trace.id}</span>
                        </div>
                      </div>
                      <pre className="mt-2 max-h-36 overflow-auto whitespace-pre-wrap break-all rounded-md border border-zinc-800/70 bg-[#0c0c0e] p-2.5 text-[11px] text-zinc-300">
                        {JSON.stringify(ar.detail.trace.final_output ?? null, null, 2)}
                      </pre>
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
              {ar.diagnosis && (
                <DiagnosisCard
                  diagnosis={ar.diagnosis}
                  onClose={() => ar.setDiagnosis(null)}
                  onTestFixInArena={(suggested) => {
                    if (ar.detail) ar.setArenaTraceId(ar.detail.trace.id);
                    ar.setArenaPromptB(suggested);
                    ar.setTab("arena");
                  }}
                />
              )}
            </div>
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
        </section>
      </main>
    </div>
  );
}
