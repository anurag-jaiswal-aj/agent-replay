"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type {
  AnalyticsSummary,
  Cassette,
  ChaosSweepResult,
  ChatTurn,
  DiagnosisResult,
  EvalCaseDef,
  EvalRun,
  EvalSuiteDef,
  PlaygroundPreset,
  PlaygroundPresetsResponse,
  PromptArenaResult,
  RedTeamSuggestion,
  Span,
  StreamEvent,
  Trace,
  TraceDetail,
  TraceDiff,
} from "@/lib/types";
import type { FilterChip } from "@/components/TraceSidebar";

export type Tab = "overview" | "playground" | "dag" | "arena" | "diff" | "evals" | "chaos";
const VALID_TABS: Tab[] = ["overview", "playground", "dag", "arena", "diff", "evals", "chaos"];

export function useAgentReplay() {
  const [tab, setTabState] = useState<Tab>("overview");
  const [loading, setLoading] = useState(true);
  const [traces, setTraces] = useState<Trace[]>([]);
  const [selectedTraceId, setSelectedTraceId] = useState("");
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [lastLiveRun, setLastLiveRun] = useState<TraceDetail | null>(null);
  const [liveEvents, setLiveEvents] = useState<StreamEvent[]>([]);
  const [chatSessionId, setChatSessionId] = useState("");
  const [chatTurns, setChatTurns] = useState<ChatTurn[]>([]);
  const [selectedSpan, setSelectedSpan] = useState<Span | null>(null);
  const [redteam, setRedteam] = useState<RedTeamSuggestion[]>([]);
  const [diagnosis, setDiagnosis] = useState<DiagnosisResult | null>(null);
  const [baselineId, setBaselineId] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [diff, setDiff] = useState<TraceDiff | null>(null);
  const [evalRuns, setEvalRuns] = useState<EvalRun[]>([]);
  const [suite, setSuite] = useState<EvalSuiteDef | null>(null);
  const [cassettes, setCassettes] = useState<Cassette[]>([]);
  const [sweep, setSweep] = useState<ChaosSweepResult | null>(null);
  const [pgConfig, setPgConfig] = useState<PlaygroundPresetsResponse | null>(null);
  const [arenaResult, setArenaResult] = useState<PromptArenaResult | null>(null);
  const [arenaTraceId, setArenaTraceId] = useState("");
  const [arenaPromptB, setArenaPromptB] = useState<string | undefined>(undefined);
  const [analytics, setAnalytics] = useState<AnalyticsSummary | null>(null);
  const [geminiReady, setGeminiReady] = useState(false);
  const [filter, setFilter] = useState("");
  const [chip, setChip] = useState<FilterChip>("all");
  const [busy, setBusy] = useState(false);
  const [evalModalOpen, setEvalModalOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const selectedTraceIdRef = useRef("");
  const hydratedRef = useRef(false);

  useEffect(() => {
    selectedTraceIdRef.current = selectedTraceId;
  }, [selectedTraceId]);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 4000);
  }, []);

  // Hydrate initial tab + trace ID from URL query string and sync Back/Forward (M8).
  useEffect(() => {
    if (typeof window === "undefined") return;
    const applyFromUrl = () => {
      const params = new URLSearchParams(window.location.search);
      const t = params.get("tab") as Tab | null;
      setTabState(t && VALID_TABS.includes(t) ? t : "overview");
      const tr = params.get("trace") || "";
      selectedTraceIdRef.current = tr;
      if (tr) setSelectedTraceId(tr);
    };
    if (!hydratedRef.current) {
      hydratedRef.current = true;
      applyFromUrl();
    }
    window.addEventListener("popstate", applyFromUrl);
    return () => window.removeEventListener("popstate", applyFromUrl);
  }, []);

  const syncUrl = useCallback((nextTab: Tab, nextTrace: string) => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    url.searchParams.set("tab", nextTab);
    if (nextTrace) url.searchParams.set("trace", nextTrace);
    else url.searchParams.delete("trace");
    if (url.toString() !== window.location.href) {
      window.history.pushState({}, "", url.toString());
    }
  }, []);

  const setTab = useCallback(
    (next: Tab) => {
      setTabState(next);
      syncUrl(next, selectedTraceIdRef.current);
    },
    [syncUrl]
  );

  const selectTrace = useCallback(
    (id: string, switchToDag = false) => {
      selectedTraceIdRef.current = id;
      setSelectedTraceId(id);
      const targetTab = switchToDag ? "dag" : tab;
      if (switchToDag) setTabState("dag");
      syncUrl(targetTab, id);
    },
    [tab, syncUrl]
  );

  const loadAll = useCallback(async () => {
    try {
      setError(null);
      const urlTrace =
        typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("trace") || "" : "";
      const [h, an, trs, evs, cs, st, pg] = await Promise.all([
        api.health(),
        api.analytics(),
        api.listTraces(),
        api.listEvals(),
        api.listCassettes(),
        api.getDefaultSuite().catch(() => null),
        api.playgroundPresets().catch(() => null),
      ]);
      setGeminiReady(h.gemini_configured);
      setAnalytics(an);
      setTraces(trs);
      setEvalRuns(evs);
      setCassettes(cs);
      setSuite(st);
      if (pg) setPgConfig(pg);
      if (trs.length) {
        const preferred =
          trs.find((t) => t.agent_name === "live_research_agent") ||
          trs.find((t) => t.tags.includes("baseline")) ||
          trs[0];
        const currentId = selectedTraceIdRef.current || urlTrace;
        const keepCurrent = Boolean(currentId && trs.some((t) => t.id === currentId));
        if (!keepCurrent) {
          selectedTraceIdRef.current = preferred.id;
          setSelectedTraceId(preferred.id);
        }
        setBaselineId((prev) => prev || (keepCurrent ? currentId : preferred.id));
        setCandidateId((prev) => {
          if (prev) return prev;
          const anchor = keepCurrent ? currentId : preferred.id;
          const fork = trs.find((t) => t.parent_trace_id === anchor) || trs[0];
          return fork.id;
        });
        setArenaTraceId((prev) => prev || (keepCurrent ? currentId : preferred.id));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reach AgentReplay backend on :8000");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!selectedTraceId) return;
    let cancelled = false;
    api
      .getTrace(selectedTraceId)
      .then((d) => {
        if (cancelled) return;
        setDetail(d);
        setSelectedSpan(d.spans[0] || null);
        setRedteam([]);
        setDiagnosis(null);
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [selectedTraceId]);

  useEffect(() => {
    if (!baselineId || !candidateId) return;
    api.diff(baselineId, candidateId).then(setDiff).catch(() => setDiff(null));
  }, [baselineId, candidateId]);

  const handlePlaygroundRun = async (opts: {
    question: string;
    systemPrompt: string;
    model: string;
    versionTag: string;
    chaosRules: PlaygroundPreset["chaos_rules"];
    isFollowUp: boolean;
  }) => {
    setBusy(true);
    setError(null);
    setLiveEvents([]);
    const activeSession = opts.isFollowUp && chatSessionId ? chatSessionId : `sess_${Date.now().toString(36)}`;
    if (!opts.isFollowUp) setChatTurns([]);
    setChatSessionId(activeSession);
    const historyPayload = opts.isFollowUp ? chatTurns.map((t) => ({ question: t.question, answer: t.answer })) : [];

    try {
      let completed: TraceDetail | null = null;
      await api.playgroundStream(
        {
          question: opts.question,
          system_prompt: opts.systemPrompt,
          model: opts.model,
          version_tag: opts.versionTag,
          session_id: activeSession,
          history: historyPayload,
          chaos_rules: opts.chaosRules,
        },
        (evt) => {
          setLiveEvents((prev) => [...prev, evt]);
          if (evt.event === "complete" && evt.detail) completed = { ...evt.detail, cost: evt.cost };
          else if (evt.event === "error") setError(evt.message || "Streaming run failed");
        }
      );
      if (completed) {
        const done: TraceDetail = completed;
        setLastLiveRun(done);
        const outObj = done.trace.final_output as { summary?: string; injection_flagged?: boolean } | null;
        setChatTurns((prev) => [
          ...prev,
          {
            question: opts.question,
            answer: outObj?.summary || JSON.stringify(done.trace.final_output || ""),
            trace_id: done.trace.id,
            tokens: done.trace.total_tokens_in + done.trace.total_tokens_out,
            latency_ms: done.trace.total_latency_ms,
            injection_flagged: outObj?.injection_flagged,
          },
        ]);
        await loadAll();
        selectTrace(done.trace.id);
        setArenaTraceId(done.trace.id);
        notify(`Streamed live trace ${done.trace.id} (${done.trace.span_count} steps)`);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Live Gemini stream failed");
    } finally {
      setBusy(false);
    }
  };

  const handleRaceArena = async (opts: {
    sourceTraceId: string;
    promptA: string;
    promptB: string;
    modelA: string;
    modelB: string;
    labelA: string;
    labelB: string;
  }) => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.promptArena({
        source_trace_id: opts.sourceTraceId,
        prompt_a: opts.promptA,
        prompt_b: opts.promptB,
        model_a: opts.modelA,
        model_b: opts.modelB,
        label_a: opts.labelA,
        label_b: opts.labelB,
      });
      setArenaResult(res);
      await loadAll();
      notify(`Arena finished — Winner: ${res.winner === "tie" ? "Tie" : `Variant ${res.winner}`} (${res.replayed_tool_calls_saved} tools replayed free!)`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Prompt Arena failed");
    } finally {
      setBusy(false);
    }
  };

  const handleDiagnose = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      const res = await api.diagnoseTrace(detail.trace.id);
      setDiagnosis(res);
      notify(`Root-cause diagnosis ready (${res.mode}${res.cached ? ", cached" : ""})`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Diagnosis failed");
    } finally {
      setBusy(false);
    }
  };

  const handleFork = async (opts: { fault: string; overrideJson: string; versionTag: string }) => {
    if (!detail || !selectedSpan) return;
    setBusy(true);
    try {
      const overrides = opts.fault ? {} : { [selectedSpan.id]: JSON.parse(opts.overrideJson) };
      const chaosRules = opts.fault ? [{ target_name: selectedSpan.name, target_type: selectedSpan.span_type, fault: opts.fault }] : [];
      const isLiveResearch = detail.trace.agent_name === "live_research_agent";
      const created = isLiveResearch
        ? await api.playgroundFork({
            source_trace_id: detail.trace.id,
            fork_from_span_id: selectedSpan.id,
            system_prompt: String(detail.trace.metadata?.system_prompt || pgConfig?.default_system_prompt || ""),
            model: String(detail.trace.metadata?.model || pgConfig?.default_model || "gemini-3.5-flash-lite"),
            span_overrides: overrides,
            chaos_rules: chaosRules,
            version_tag: opts.versionTag || "live-fork",
          })
        : await api.forkTrace(detail.trace.id, {
            fork_from_span_id: selectedSpan.id,
            span_overrides: overrides,
            chaos_rules: chaosRules,
            version_tag: opts.versionTag || "ui-fork",
          });
      await loadAll();
      setBaselineId(detail.trace.id);
      setCandidateId(created.trace.id);
      selectTrace(created.trace.id);
      notify(`${isLiveResearch ? "Live Gemini fork" : "Snapshot fork"} ${created.trace.id} (${created.trace.status})`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Fork failed");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveEvalCase = async (evalCase: EvalCaseDef) => {
    setBusy(true);
    try {
      setSuite(await api.upsertEvalCase(evalCase));
      setEvalModalOpen(false);
      setTab("evals");
      notify(`Saved eval case "${evalCase.name}"`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save eval case");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteEvalCase = async (caseId: string) => {
    setBusy(true);
    try {
      setSuite(await api.deleteEvalCase(caseId));
      notify(`Removed eval case ${caseId}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete case failed");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteTrace = async (id: string) => {
    setBusy(true);
    try {
      await api.deleteTrace(id);
      setDetail(null);
      selectedTraceIdRef.current = "";
      setSelectedTraceId("");
      await loadAll();
      notify(`Deleted trace ${id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadOtel = async () => {
    if (!detail) return;
    const otlp = await api.exportOtel(detail.trace.id);
    const blob = new Blob([JSON.stringify(otlp, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${detail.trace.id}.otlp.json`;
    a.click();
    URL.revokeObjectURL(url);
    notify(`Exported OTLP/JSON for ${detail.trace.id}`);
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
      notify(`Snapshot preview ready (${result.total_scenarios} scenarios, ${result.error_injected} errors injected — agent not re-run)`);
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

  return {
    tab, setTab, loading, traces, selectedTraceId, selectTrace, detail,
    lastLiveRun, liveEvents, chatTurns, setChatTurns, setChatSessionId, setLiveEvents,
    selectedSpan, setSelectedSpan, redteam, diagnosis, setDiagnosis,
    baselineId, setBaselineId, candidateId, setCandidateId, diff,
    evalRuns, suite, cassettes, sweep, pgConfig, arenaResult, arenaTraceId, setArenaTraceId,
    arenaPromptB, setArenaPromptB, analytics, geminiReady, filter, setFilter, chip, setChip,
    busy, evalModalOpen, setEvalModalOpen, toast, error, notify, loadAll,
    handlePlaygroundRun, handleRaceArena, handleDiagnose, handleFork,
    handleSaveEvalCase, handleDeleteEvalCase, handleDeleteTrace, handleDownloadOtel,
    handleRedteam, handleExportCassette, handleRunSweep, handleDeleteCassette,
    handleRunEval, handleFeedback,
  };
}
