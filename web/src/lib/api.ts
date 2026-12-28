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
const LATIN1_HEADER_SAFE = /^[\x21-\x7E\xA0-\xFF]+$/;

export function isValidHeaderToken(token: string): boolean {
  const trimmed = token.trim();
  return trimmed.length === 0 || LATIN1_HEADER_SAFE.test(trimmed);
}

export function getSessionApiToken(): string {
  if (typeof window === "undefined") return "";
  try {
    const raw = (window.sessionStorage.getItem(SESSION_TOKEN_KEY) || "").trim();
    if (raw && !LATIN1_HEADER_SAFE.test(raw)) {
      window.sessionStorage.removeItem(SESSION_TOKEN_KEY);
      return "";
    }
    return raw;
  } catch {
    return "";
  }
}

export function setSessionApiToken(token: string): boolean {
  if (typeof window === "undefined") return false;
  const trimmed = token.trim();
  if (trimmed && !LATIN1_HEADER_SAFE.test(trimmed)) {
    return false;
  }
  try {
    if (trimmed) window.sessionStorage.setItem(SESSION_TOKEN_KEY, trimmed);
    else window.sessionStorage.removeItem(SESSION_TOKEN_KEY);
    return true;
  } catch {
    return false;
  }
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Defer revocation so Safari/Firefox finish reading the Blob before invalidation.
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

function enc(segment: string): string {
  return encodeURIComponent(segment);
}

function authHeaders(hasBody: boolean, extra?: HeadersInit): HeadersInit {
  const token = getSessionApiToken();
  return {
    ...(hasBody ? { "Content-Type": "application/json" } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(extra || {}),
  };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const hasBody = init?.body !== undefined && init?.body !== null;
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: authHeaders(hasBody, init?.headers),
    cache: "no-store",
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API ${res.status}: ${text}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; version?: string; db: string; gemini_configured: boolean }>("/api/health"),
  analytics: () => request<AnalyticsSummary>("/api/analytics"),
  listTraces: () => request<Trace[]>("/api/traces"),
  getTrace: (id: string) => request<TraceDetail>(`/api/traces/${enc(id)}`),
  exportOtel: (id: string) => request<Record<string, unknown>>(`/api/traces/${enc(id)}/otel`),
  deleteTrace: (id: string) => request<{ deleted: boolean }>(`/api/traces/${enc(id)}`, { method: "DELETE" }),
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
    request<EvalSuiteDef>(`/api/evals/cases/${enc(caseId)}`, { method: "DELETE" }),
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
    request<DiagnosisResult>(`/api/traces/${enc(traceId)}/diagnose`, { method: "POST" }),
  async downloadReport(traceId: string): Promise<void> {
    const res = await fetch(`${BASE}/api/traces/${enc(traceId)}/report`, {
      headers: authHeaders(false),
      cache: "no-store",
    });
    if (!res.ok) {
      const text = await res.text();
      throw new Error(`API ${res.status}: ${text}`);
    }
    const blob = await res.blob();
    triggerBlobDownload(blob, `${traceId.replace(/[^a-zA-Z0-9._-]/g, "_")}.report.html`);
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
    onEvent: (evt: StreamEvent) => void,
    signal?: AbortSignal
  ): Promise<void> {
    const res = await fetch(`${BASE}/api/playground/stream`, {
      method: "POST",
      headers: authHeaders(true),
      body: JSON.stringify(body),
      signal,
    });
    if (!res.ok || !res.body) {
      const text = await res.text().catch(() => "");
      throw new Error(`API ${res.status}: ${text || "Stream failed"}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    const dispatchChunk = (chunk: string) => {
      const line = chunk.split(/\r?\n/).find((l) => l.startsWith("data: "));
      if (!line) return;
      try {
        onEvent(JSON.parse(line.slice(6)) as StreamEvent);
      } catch (err) {
        onEvent({
          event: "error",
          message: `Malformed SSE chunk: ${err instanceof Error ? err.message : String(err)}`,
        });
      }
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || "";
      for (const chunk of parts) dispatchChunk(chunk);
    }
    if (buffer.trim()) dispatchChunk(buffer);
  },
  chaosSweep: (id: string, opts?: { max_rules?: number; persist_forks?: boolean; use_gemini?: boolean }) =>
    request<ChaosSweepResult>(`/api/traces/${enc(id)}/chaos-sweep`, {
      method: "POST",
      body: JSON.stringify({ max_rules: 8, persist_forks: false, use_gemini: false, ...(opts || {}) }),
    }),
  listCassettes: () => request<Cassette[]>("/api/cassettes"),
  deleteCassette: (id: string) => request<{ deleted: boolean }>(`/api/cassettes/${enc(id)}`, { method: "DELETE" }),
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
    request<TraceDetail>(`/api/traces/${enc(id)}/fork`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  diff: (baseline: string, candidate: string) =>
    request<TraceDiff>(`/api/diff?baseline=${enc(baseline)}&candidate=${enc(candidate)}`),
  redteam: (id: string, useGemini = false) =>
    request<RedTeamSuggestion[]>(`/api/traces/${enc(id)}/redteam`, {
      method: "POST",
      body: JSON.stringify({ use_gemini: useGemini }),
    }),
  exportCassette: (id: string) =>
    request<{ id: string; name: string }>(`/api/traces/${enc(id)}/cassette`, { method: "POST" }),
  listEvals: () => request<EvalRun[]>("/api/evals"),
  runEval: (useJudge = false) =>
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
