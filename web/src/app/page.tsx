"use client";

import React from "react";
import { Activity, BookmarkPlus, Download, FileCode2, Flame, GitCompare, ShieldCheck, Sparkles, Stethoscope, Swords, Trash2 } from "lucide-react";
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

const TABS: Array<{ id: Tab; label: string; icon: React.ReactNode }> = [
  { id: "playground", label: "Live AI Agent", icon: <Sparkles className="h-3.5 w-3.5" /> },
  { id: "arena", label: "Prompt Arena", icon: <Swords className="h-3.5 w-3.5" /> },
  { id: "dag", label: "Trace Steps", icon: <Activity className="h-3.5 w-3.5" /> },
  { id: "diff", label: "Compare Runs", icon: <GitCompare className="h-3.5 w-3.5" /> },
  { id: "evals", label: "Grades", icon: <ShieldCheck className="h-3.5 w-3.5" /> },
  { id: "chaos", label: "Crash Lab", icon: <Flame className="h-3.5 w-3.5" /> },
];

export default function HomePage() {
  const ar = useAgentReplay();

  return (
    <div className="min-h-screen bg-[#090b10] text-slate-100">
      <WorkspaceHeader
        geminiReady={ar.geminiReady}
        analytics={ar.analytics}
        cassetteCount={ar.cassettes.length}
        onRefresh={ar.loadAll}
      />

      {ar.error && (
        <div className="mx-auto mt-3 max-w-[1600px] px-5">
          <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-2 text-xs text-red-200">{ar.error}</div>
        </div>
      )}
      {ar.toast && (
        <div className="fixed bottom-5 right-5 z-50 rounded-lg border border-cyan-500/40 bg-[#0f1623] px-4 py-2 text-xs text-cyan-200 shadow-lg">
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

      <main className="mx-auto grid max-w-[1600px] grid-cols-1 gap-4 overflow-x-hidden px-5 py-4 lg:grid-cols-[268px_minmax(0,1fr)]">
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
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex flex-wrap rounded-xl border border-[#1f2636] bg-[#0d1119] p-1 text-xs">
              {TABS.map((t) => (
                <button
                  key={t.id}
                  onClick={() => ar.setTab(t.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 font-medium transition ${
                    ar.tab === t.id ? "bg-cyan-500/20 text-cyan-200" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {t.icon}
                  {t.label}
                </button>
              ))}
            </div>

            {ar.detail && ar.tab === "dag" && (
              <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-400">
                <button
                  onClick={ar.handleDiagnose}
                  disabled={ar.busy}
                  className="inline-flex items-center gap-1 rounded-md border border-fuchsia-500/40 bg-fuchsia-500/15 px-2.5 py-1 text-[11px] font-medium text-fuchsia-200 hover:bg-fuchsia-500/25 disabled:opacity-50"
                >
                  <Stethoscope className="h-3 w-3" /> Diagnose (AI)
                </button>
                {ar.detail.trace.parent_trace_id && (
                  <button
                    onClick={() => {
                      ar.setBaselineId(ar.detail!.trace.parent_trace_id!);
                      ar.setCandidateId(ar.detail!.trace.id);
                      ar.setTab("diff");
                    }}
                    className="rounded-md border border-cyan-500/40 bg-cyan-500/10 px-2 py-1 text-[11px] text-cyan-200 hover:bg-cyan-500/20"
                  >
                    Diff vs Parent
                  </button>
                )}
                <button
                  onClick={() => ar.setEvalModalOpen(true)}
                  className="inline-flex items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-1 text-[11px] text-emerald-300 hover:bg-emerald-500/20"
                >
                  <BookmarkPlus className="h-3 w-3" /> Add Eval
                </button>
                <a
                  href={api.reportUrl(ar.detail.trace.id)}
                  title="Download shareable HTML report"
                  className="inline-flex items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-1 text-[11px] text-sky-200 hover:bg-sky-500/20"
                >
                  <FileCode2 className="h-3 w-3" /> HTML
                </a>
                <button
                  onClick={ar.handleDownloadOtel}
                  title="Export OpenTelemetry OTLP/JSON"
                  className="inline-flex items-center gap-1 rounded-md border border-violet-500/35 bg-violet-500/10 px-2 py-1 text-[11px] text-violet-200 hover:bg-violet-500/20"
                >
                  <Download className="h-3 w-3" /> OTLP
                </button>
                <button
                  onClick={() => ar.handleDeleteTrace(ar.detail!.trace.id)}
                  title="Delete trace"
                  className="inline-flex items-center gap-1 rounded-md border border-red-500/30 bg-red-500/10 px-2 py-1 text-[11px] text-red-300 hover:bg-red-500/20"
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
                ar.notify("Started fresh conversation thread");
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
              <div className="grid min-w-0 grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
                <div className="min-w-0 space-y-3">
                  <TraceDAG
                    traceKey={ar.detail?.trace.id}
                    spans={ar.detail?.spans || []}
                    selectedSpanId={ar.selectedSpan?.id || null}
                    onSelectSpan={ar.setSelectedSpan}
                  />
                  {ar.detail && (
                    <div className="rounded-xl border border-[#1f2636] bg-[#0d1119] p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                          Final Answer ({ar.detail.trace.agent_name})
                        </span>
                        <div className="flex items-center gap-2 font-mono text-[10px]">
                          {ar.detail.cost && (
                            <span className="text-emerald-300">
                              est. ${ar.detail.cost.estimated_usd.toFixed(5)} ($0 free tier)
                              {ar.detail.cost.replayed_spans > 0 ? ` · ${ar.detail.cost.replayed_spans} replayed` : ""}
                            </span>
                          )}
                          <span className="text-slate-500">{ar.detail.trace.id}</span>
                        </div>
                      </div>
                      <pre className="mt-1.5 max-h-36 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-[#090c12] p-2.5 text-[11px] text-slate-200">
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
