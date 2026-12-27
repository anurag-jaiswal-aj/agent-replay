import type {
  AnalyticsSummary,
  Cassette,
  ChaosSweepResult,
  EvalRun,
  RedTeamSuggestion,
  Trace,
  TraceDetail,
  TraceDiff,
} from "./types";

const BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    cache: "no-store",
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API ${res.status}: ${text}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; db: string; gemini_configured: boolean }>("/api/health"),
  analytics: () => request<AnalyticsSummary>("/api/analytics"),
  listTraces: () => request<Trace[]>("/api/traces"),
  getTrace: (id: string) => request<TraceDetail>(`/api/traces/${id}`),
  deleteTrace: (id: string) => request<{ deleted: boolean }>(`/api/traces/${id}`, { method: "DELETE" }),
  chaosSweep: (id: string, opts?: { max_rules?: number; persist_forks?: boolean; use_gemini?: boolean }) =>
    request<ChaosSweepResult>(`/api/traces/${id}/chaos-sweep`, {
      method: "POST",
      body: JSON.stringify({ max_rules: 8, persist_forks: false, use_gemini: false, ...(opts || {}) }),
    }),
  listCassettes: () => request<Cassette[]>("/api/cassettes"),
  deleteCassette: (id: string) => request<{ deleted: boolean }>(`/api/cassettes/${id}`, { method: "DELETE" }),
  forkTrace: (
    id: string,
    body: {
      fork_from_span_id?: string | null;
      span_overrides?: Record<string, unknown>;
      chaos_rules?: Array<{ target_name: string; target_type?: string; fault: string; params?: Record<string, unknown> }>;
      version_tag?: string;
      note?: string;
    }
  ) =>
    request<TraceDetail>(`/api/traces/${id}/fork`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  diff: (baseline: string, candidate: string) =>
    request<TraceDiff>(`/api/diff?baseline=${encodeURIComponent(baseline)}&candidate=${encodeURIComponent(candidate)}`),
  redteam: (id: string, useGemini = false) =>
    request<RedTeamSuggestion[]>(`/api/traces/${id}/redteam`, {
      method: "POST",
      body: JSON.stringify({ use_gemini: useGemini }),
    }),
  exportCassette: (id: string) =>
    request<{ id: string; name: string }>(`/api/traces/${id}/cassette`, { method: "POST" }),
  listEvals: () => request<EvalRun[]>("/api/evals"),
  runEval: (useJudge = true) =>
    request<EvalRun & { markdown: string }>("/api/evals/run", {
      method: "POST",
      body: JSON.stringify({ use_judge: useJudge }),
    }),
  submitFeedback: (body: {
    eval_run_id: string;
    case_id: string;
    judge_passed: boolean;
    human_passed: boolean;
    note?: string;
  }) =>
    request<{ agreement: number | null }>("/api/evals/feedback", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};
