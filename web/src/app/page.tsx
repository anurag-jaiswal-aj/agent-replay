"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { BookmarkPlus, Check, Copy, Download, FileCode2, GitCompare, Link2, Trash2 } from "lucide-react";
import { getSessionApiToken, setSessionApiToken } from "@/lib/api";
import { useAgentReplay, type Tab } from "@/hooks/useAgentReplay";
import { useTheme } from "@/hooks/useTheme";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { OverviewPanel } from "@/components/OverviewPanel";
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

const TAB_KEYS: Tab[] = ["overview", "playground", "dag", "arena", "diff", "evals", "chaos"];

export default function HomePage() {
  const ar = useAgentReplay();
  const { theme, toggleTheme } = useTheme();
  const [cmdOpen, setCmdOpen] = useState(false);
  const [traceView, setTraceView] = useState<"waterfall" | "graph">("waterfall");
  const [showOutput, setShowOutput] = useState(true);
  const [linkCopied, setLinkCopied] = useState(false);
  const [tokenInput, setTokenInput] = useState("");
  const [tokenNotice, setTokenNotice] = useState<string | null>(null);
  const filterRef = useRef<HTMLInputElement>(null);
  const linkTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (linkTimerRef.current !== null) window.clearTimeout(linkTimerRef.current);
    };
  }, []);

  const copyShareLink = useCallback(() => {
    if (typeof window === "undefined") return;
    navigator.clipboard.writeText(window.location.href).catch(() => {});
    setLinkCopied(true);
    ar.notify("Copied trace permalink");
    if (linkTimerRef.current !== null) window.clearTimeout(linkTimerRef.current);
    linkTimerRef.current = window.setTimeout(() => setLinkCopied(false), 1600);
  }, [ar.notify]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((o) => !o);
        return;
      }
      if (cmdOpen || ar.evalModalOpen || e.metaKey || e.ctrlKey || e.altKey) return;
      const el = document.activeElement as HTMLElement | null;
      const typing = el && (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable);
      if (typing) return;

      if (e.key === "/" && ar.tab === "dag") {
        e.preventDefault();
        filterRef.current?.focus();
      } else if (e.key >= "1" && e.key <= "7") {
        const match = TAB_KEYS[Number(e.key) - 1];
        if (match) ar.setTab(match);
      } else if (ar.tab === "dag" && (e.key === "j" || e.key === "ArrowDown" || e.key === "k" || e.key === "ArrowUp")) {
        const list = filterTracesList(ar.traces, ar.chip, ar.filter);
        if (!list.length) return;
        e.preventDefault();
        const idx = list.findIndex((t) => t.id === ar.selectedTraceId);
        const delta = e.key === "j" || e.key === "ArrowDown" ? 1 : -1;
        const nextIdx = idx === -1 ? 0 : Math.max(0, Math.min(list.length - 1, idx + delta));
        ar.selectTrace(list[nextIdx].id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cmdOpen, ar.evalModalOpen, ar.traces, ar.chip, ar.filter, ar.selectedTraceId, ar.tab, ar.setTab, ar.selectTrace]);

  return (
    <div className={ar.tab === "dag" ? "flex h-screen flex-col overflow-hidden bg-canvas text-ink" : "min-h-screen bg-canvas text-ink"}>
      <WorkspaceHeader
        tab={ar.tab}
        theme={theme}
        geminiReady={ar.geminiReady}
        apiVersion={ar.apiVersion}
        onSelectTab={ar.setTab}
        onToggleTheme={toggleTheme}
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
        onRunEval={() => {
          if (!ar.busy) ar.handleRunEval();
        }}
        onDiagnose={() => {
          if (!ar.busy) ar.handleDiagnose();
        }}
        onCopyLink={copyShareLink}
        onToggleTheme={toggleTheme}
        onNewThread={() => {
          if (ar.busy) return;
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
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-err-line bg-err-soft px-5 py-2 text-xs text-err">
          <span>{ar.error}</span>
          <div className="flex flex-wrap items-center gap-2">
            {tokenNotice && <span className="text-[11px] font-medium text-warn">{tokenNotice}</span>}
            {ar.error.includes("API 401") && (
              <form
                className="flex items-center gap-1.5"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!setSessionApiToken(tokenInput)) {
                    setTokenNotice("Token must contain only ASCII / ISO-8859-1 characters without spaces.");
                    return;
                  }
                  setTokenNotice(null);
                  setTokenInput("");
                  ar.loadAll();
                }}
              >
                <input
                  type="password"
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  aria-label="Session API token"
                  placeholder="Enter session API token…"
                  className="rounded border border-err-line bg-surface px-2 py-0.5 text-[11px] text-ink placeholder:text-ink-subtle focus:outline-none"
                />
                <button
                  type="submit"
                  className="rounded bg-accent px-2 py-0.5 text-[11px] font-medium text-white hover:bg-accent-hover"
                >
                  Unlock
                </button>
              </form>
            )}
            {Boolean(getSessionApiToken()) && (
              <button
                onClick={ar.clearApiToken}
                className="rounded border border-err-line bg-surface px-2 py-0.5 text-[11px] font-medium text-ink hover:bg-subtle"
              >
                Clear token
              </button>
            )}
          </div>
        </div>
      )}
      {ar.toast && (
        <div className="fixed bottom-4 right-4 z-50 rounded-md border border-line-strong bg-surface px-3.5 py-2 text-xs font-medium text-ink shadow-lg">
          {ar.toast}
        </div>
      )}

      {ar.tab === "dag" ? (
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
              onSelectTrace={(id) => ar.selectTrace(id)}
            />
          </div>

          <section className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
            {/* Compact trace selector on narrow viewports where sidebar is hidden */}
            {ar.traces.length > 0 && (
              <div className="flex items-center gap-2 border-b border-line bg-surface px-4 py-2 lg:hidden">
                <label htmlFor="mobile-trace-select" className="text-[11px] font-medium text-ink-muted">
                  Trace
                </label>
                <select
                  id="mobile-trace-select"
                  value={ar.selectedTraceId}
                  onChange={(e) => ar.selectTrace(e.target.value)}
                  className="min-w-0 flex-1 rounded-md border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink"
                >
                  {ar.traces.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.version_tag} ({t.id})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {/* Trace summary + view toggle + action bar */}
            {ar.detail && (
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-line bg-surface px-4 py-2">
                <div className="flex min-w-0 items-center gap-2 text-xs">
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${
                      ar.detail.trace.status === "ok"
                        ? "bg-ok"
                        : ar.detail.trace.status === "error"
                          ? "bg-err"
                          : "bg-warn"
                    }`}
                  />
                  {ar.detail.trace.parent_trace_id && (
                    <>
                      <button
                        onClick={() => ar.selectTrace(ar.detail!.trace.parent_trace_id!)}
                        className="font-mono text-[11px] text-ink-subtle hover:text-accent hover:underline"
                      >
                        {ar.detail.trace.parent_trace_id}
                      </button>
                      <span className="text-line-strong">/</span>
                    </>
                  )}
                  <span className="font-mono text-[12px] font-semibold text-ink">{ar.detail.trace.version_tag}</span>
                  <span className="hidden truncate text-[11.5px] text-ink-muted md:inline">
                    {ar.detail.trace.input_summary}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <div className="hidden items-center gap-2.5 font-mono text-[10.5px] text-ink-subtle tabular-nums sm:flex">
                    <span>{formatDuration(ar.detail.trace.total_latency_ms)}</span>
                    <span>{ar.detail.trace.total_tokens_in + ar.detail.trace.total_tokens_out}t</span>
                    {ar.detail.cost && <span>${ar.detail.cost.estimated_usd.toFixed(5)}</span>}
                  </div>

                  <div className="flex rounded-md border border-line bg-canvas p-0.5 text-[11px]">
                    <button
                      onClick={() => setTraceView("waterfall")}
                      className={`rounded px-2 py-0.5 font-medium transition ${
                        traceView === "waterfall" ? "bg-surface text-ink shadow-xs" : "text-ink-muted hover:text-ink"
                      }`}
                    >
                      Waterfall
                    </button>
                    <button
                      onClick={() => setTraceView("graph")}
                      className={`rounded px-2 py-0.5 font-medium transition ${
                        traceView === "graph" ? "bg-surface text-ink shadow-xs" : "text-ink-muted hover:text-ink"
                      }`}
                    >
                      Graph
                    </button>
                  </div>

                  <div className="flex items-center gap-1 border-l border-line pl-2">
                    <button
                      onClick={copyShareLink}
                      title="Copy permalink"
                      aria-label="Copy trace permalink"
                      className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-ink-muted hover:bg-subtle hover:text-ink"
                    >
                      {linkCopied ? <Check className="h-3 w-3 text-ok" /> : <Link2 className="h-3 w-3" />}
                    </button>
                    <button
                      onClick={ar.handleDiagnose}
                      disabled={ar.busy}
                      className="rounded border border-line bg-surface px-2 py-1 text-[11px] font-medium text-ink hover:bg-subtle disabled:opacity-40"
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
                        title="Diff against parent trace"
                        aria-label="Diff against parent trace"
                        className="inline-flex items-center gap-1 rounded border border-line bg-surface px-2 py-1 text-[11px] text-ink-muted hover:bg-subtle hover:text-ink"
                      >
                        <GitCompare className="h-3 w-3" />
                      </button>
                    )}
                    <button
                      onClick={() => ar.setEvalModalOpen(true)}
                      title="Save as eval case"
                      aria-label="Save trace as eval case"
                      className="inline-flex items-center gap-1 rounded border border-line bg-surface px-2 py-1 text-[11px] text-ink-muted hover:bg-subtle hover:text-ink"
                    >
                      <BookmarkPlus className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => ar.handleDownloadReport(ar.detail!.trace.id)}
                      title="Download HTML report"
                      aria-label="Download HTML report"
                      className="inline-flex items-center rounded border border-line bg-surface p-1 text-ink-muted hover:bg-subtle hover:text-ink"
                    >
                      <FileCode2 className="h-3 w-3" />
                    </button>
                    <button
                      onClick={ar.handleDownloadOtel}
                      title="Export OTLP/JSON"
                      aria-label="Export OTLP JSON"
                      className="inline-flex items-center rounded border border-line bg-surface p-1 text-ink-muted hover:bg-subtle hover:text-ink"
                    >
                      <Download className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => ar.handleDeleteTrace(ar.detail!.trace.id)}
                      disabled={ar.busy}
                      title="Delete trace"
                      aria-label="Delete trace"
                      className="inline-flex items-center rounded border border-line bg-surface p-1 text-ink-subtle hover:border-err-line hover:bg-err-soft hover:text-err disabled:opacity-40"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              </div>
            )}

            <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden xl:grid-cols-[minmax(0,1fr)_372px]">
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
                  <div className="max-h-[42%] shrink-0 overflow-y-auto border-t border-line bg-surface p-3">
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
                  <div className="shrink-0 border-t border-line bg-surface">
                    <div className="flex items-center justify-between px-4 py-1.5">
                      <button
                        onClick={() => setShowOutput((s) => !s)}
                        className="text-[11px] font-medium text-ink-muted hover:text-ink"
                      >
                        {showOutput ? "▾" : "▸"} Final output ·{" "}
                        <span className="font-mono text-ink-subtle">{ar.detail.trace.agent_name}</span>
                      </button>
                      <button
                        onClick={() => {
                          navigator.clipboard.writeText(JSON.stringify(ar.detail!.trace.final_output ?? null, null, 2)).catch(() => {});
                          ar.notify("Copied final output JSON");
                        }}
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-ink-subtle hover:bg-subtle hover:text-ink"
                      >
                        <Copy className="h-2.5 w-2.5" /> Copy JSON
                      </button>
                    </div>
                    {showOutput && (
                      <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-all border-t border-line bg-canvas px-4 py-2.5 text-[11px] leading-relaxed text-ink-muted">
                        {JSON.stringify(ar.detail.trace.final_output ?? null, null, 2)}
                      </pre>
                    )}
                  </div>
                )}
              </div>

              <SpanInspector
                span={ar.selectedSpan}
                allSpans={ar.detail?.spans || []}
                isLiveResearch={ar.detail?.trace.agent_name === "live_research_agent"}
                redteamSuggestions={ar.redteam}
                busy={ar.busy}
                onSelectSpan={ar.setSelectedSpan}
                onFork={ar.handleFork}
                onGenerateRedteam={ar.handleRedteam}
                onExportCassette={ar.handleExportCassette}
              />
            </div>
          </section>
        </div>
      ) : (
        <main className="mx-auto max-w-[1440px] px-5 py-6">
          {ar.tab === "overview" && (
            <OverviewPanel
              traces={ar.traces}
              analytics={ar.analytics}
              evalRuns={ar.evalRuns}
              cassetteCount={ar.cassettes.length}
              loading={ar.loading}
              busy={ar.busy}
              onSelectTrace={(id) => ar.selectTrace(id, true)}
              onOpenPlayground={() => ar.setTab("playground")}
              onOpenEvals={() => ar.setTab("evals")}
              onRunEval={ar.handleRunEval}
            />
          )}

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
              onDownloadReport={ar.handleDownloadReport}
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
        </main>
      )}
    </div>
  );
}
