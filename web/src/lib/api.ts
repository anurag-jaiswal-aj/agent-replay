import type {
  AnalyticsSummary,
  Cassette,
  ChaosSweepResult,
  DiagnosisResult,
  EvalCaseDef,
  EvalRun,
  EvalSuiteDef,
  PlaygroundPresetsResponse,
  PromptArenaResult,
  RedTeamSuggestion,
  StreamEvent,
  Trace,
  TraceDetail,
  TraceDiff,
} from "./types";

const BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
const SESSION_TOKEN_KEY = "ar-api-token";

export function getSessionApiToken(): string {
  if (typeof window === "undefined") return "";
  try {
    return window.sessionStorage.getItem(SESSION_TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setSessionApiToken(token: string): void {
  if (typeof window === "undefined") return;
  try {
    if (token.trim()) window.sessionStorage.setItem(SESSION_TOKEN_KEY, token.trim());
    else window.sessionStorage.removeItem(SESSION_TOKEN_KEY);
  } catch {
    // Ignore storage errors in restricted browsing contexts.
  }
}

function authHeaders(extra?: HeadersInit): HeadersInit {
  const token = getSessionApiToken();
  return {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(extra || {}),
  };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: authHeaders(init?.headers),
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
  exportOtel: (id: string) => request<Record<string, unknown>>(`/api/traces/${id}/otel`),
  deleteTrace: (id: string) => request<{ deleted: boolean }>(`/api/traces/${id}`, { method: "DELETE" }),
  runDemo: (body: {
    query: string;
    customer_id?: string;
    amount_hint?: number;
    version_tag?: string;
    chaos_rules?: Array<{ target_name: string; target_type?: string; fault: string }>;
  }) =>
    request<TraceDetail & { chaos_error?: string | null }>("/api/demo/run", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getDefaultSuite: () => request<EvalSuiteDef>("/api/evals/default-suite"),
  upsertEvalCase: (c: EvalCaseDef) =>
    request<EvalSuiteDef>("/api/evals/cases", {
      method: "POST",
      body: JSON.stringify({ case: c }),
    }),
  deleteEvalCase: (caseId: string) =>
    request<EvalSuiteDef>(`/api/evals/cases/${encodeURIComponent(caseId)}`, { method: "DELETE" }),
  playgroundPresets: () => request<PlaygroundPresetsResponse>("/api/playground/presets"),
  playgroundRun: (body: {
    question: string;
    system_prompt?: string;
    model?: string;
    version_tag?: string;
    chaos_rules?: Array<{ target_name: string; target_type?: string; fault: string; params?: Record<string, unknown> }>;
  }) =>
    request<TraceDetail>("/api/playground/run", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  playgroundFork: (body: {
    source_trace_id: string;
    fork_from_span_id?: string | null;
    system_prompt?: string;
    model?: string;
    span_overrides?: Record<string, unknown>;
    chaos_rules?: Array<{ target_name: string; target_type?: string; fault: string; params?: Record<string, unknown> }>;
    version_tag?: string;
  }) =>
    request<TraceDetail & { diff: TraceDiff }>("/api/playground/fork", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  promptArena: (body: {
    source_trace_id: string;
    prompt_a: string;
    prompt_b: string;
    model_a?: string;
    model_b?: string;
    label_a?: string;
    label_b?: string;
  }) =>
    request<PromptArenaResult>("/api/playground/arena", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  diagnoseTrace: (traceId: string) =>
    request<DiagnosisResult>(`/api/traces/${traceId}/diagnose`, { method: "POST" }),
  reportUrl: (traceId: string) => `${BASE}/api/traces/${traceId}/report`,
  async downloadReport(traceId: string): Promise<void> {
    const res = await fetch(`${BASE}/api/traces/${traceId}/report`, {
      headers: authHeaders(),
      cache: "no-store",
    });
    if (!res.ok) {
      const text = await res.text();
      throw new Error(`API ${res.status}: ${text}`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${traceId}.report.html`;
    a.click();
    URL.revokeObjectURL(url);
  },
  async playgroundStream(
    body: {
      question: string;
      system_prompt?: string;
      model?: string;
      version_tag?: string;
      session_id?: string;
      history?: Array<{ question: string; answer: string }>;
      chaos_rules?: Array<{ target_name: string; target_type?: string; fault: string; params?: Record<string, unknown> }>;
    },
    onEvent: (evt: StreamEvent) => void
  ): Promise<void> {
    const res = await fetch(`${BASE}/api/playground/stream`, {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify(body),
    });
    if (!res.ok || !res.body) {
      throw new Error(`Stream failed: HTTP ${res.status}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const chunk of parts) {
        const line = chunk.split("\n").find((l) => l.startsWith("data: "));
        if (line) {
          onEvent(JSON.parse(line.slice(6)) as StreamEvent);
        }
      }
    }
  },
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
