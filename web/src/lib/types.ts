export type SpanType = "agent" | "llm" | "tool" | "mcp" | "retrieval" | "state";

export interface Span {
  id: string;
  trace_id: string;
  parent_span_id: string | null;
  seq: number;
  span_type: SpanType;
  name: string;
  args_hash: string;
  input_data: unknown;
  output_data: unknown;
  error: string | null;
  status: "running" | "ok" | "error";
  latency_ms: number;
  tokens_in: number;
  tokens_out: number;
  model: string | null;
  replayed_from_span_id: string | null;
  chaos_applied: string[];
  metadata: Record<string, unknown>;
  started_at: string;
  ended_at: string | null;
}

export interface Trace {
  id: string;
  agent_name: string;
  version_tag: string;
  parent_trace_id: string | null;
  fork_from_span_id: string | null;
  status: "running" | "ok" | "error";
  input_summary: string;
  final_output: unknown;
  tags: string[];
  metadata: Record<string, unknown>;
  total_latency_ms: number;
  total_tokens_in: number;
  total_tokens_out: number;
  span_count: number;
  created_at: string;
  ended_at: string | null;
}

export interface TraceCost {
  estimated_usd: number;
  actual_free_tier_usd: number;
  replayed_spans: number;
  saved_tool_calls: number;
}

export interface TraceDetail {
  trace: Trace;
  spans: Span[];
  cost?: TraceCost;
}

export interface SpanDiffItem {
  change: "unchanged" | "modified" | "added" | "removed" | "chaos" | "replayed";
  name: string;
  span_type: SpanType;
  baseline_span_id: string | null;
  candidate_span_id: string | null;
  baseline_output: unknown;
  candidate_output: unknown;
  baseline_error: string | null;
  candidate_error: string | null;
  latency_delta_ms: number;
  token_delta: number;
  notes: string[];
}

export interface TraceDiff {
  baseline_trace_id: string;
  candidate_trace_id: string;
  dag_edit_distance: number;
  similarity_score: number;
  baseline_sequence: string[];
  candidate_sequence: string[];
  added_spans: string[];
  removed_spans: string[];
  modified_spans: string[];
  chaos_spans: string[];
  replayed_span_count: number;
  live_span_count: number;
  token_delta: number;
  latency_delta_ms: number;
  output_changed: boolean;
  items: SpanDiffItem[];
}

export interface AssertionResult {
  kind: string;
  passed: boolean;
  message: string;
  expected: unknown;
  actual: unknown;
}

export interface JudgeVerdict {
  score: number;
  passed: boolean;
  reasoning: string;
  position_bias_checked: boolean;
  model: string;
  cached: boolean;
  mode: "gemini" | "heuristic_offline";
}

export interface EvalCaseResult {
  case_id: string;
  case_name: string;
  baseline_trace_id: string | null;
  candidate_trace_id: string | null;
  deterministic_score: number;
  trajectory_score: number;
  judge_score: number | null;
  combined_score: number;
  passed: boolean;
  assertions: AssertionResult[];
  dag_edit_distance: number | null;
  judge_verdict: JudgeVerdict | null;
}

export interface EvalRun {
  id: string;
  suite_name: string;
  git_sha: string | null;
  overall_score: number;
  deterministic_pass_rate: number;
  avg_trajectory_similarity: number;
  avg_judge_score: number | null;
  judge_human_agreement: number | null;
  passed_gate: boolean;
  fail_below: number;
  results: EvalCaseResult[];
  created_at: string;
}

export interface AnalyticsSummary {
  total_traces: number;
  ok_traces: number;
  error_traces: number;
  forked_traces: number;
  avg_latency_ms: number;
  total_tokens: number;
  engine: string;
  judge_human_agreement: number | null;
  cassette_count?: number;
  estimated_total_usd?: number;
  top_spans: { name: string; span_type: string; calls: number; errors: number; avg_ms: number }[];
}

export interface StreamEvent {
  event: "trace_start" | "span_start" | "span_end" | "complete" | "error";
  trace_id?: string;
  span_id?: string;
  seq?: number;
  name?: string;
  span_type?: SpanType;
  status?: "ok" | "error";
  latency_ms?: number;
  tokens_in?: number;
  tokens_out?: number;
  model?: string | null;
  chaos_applied?: string[];
  replayed?: boolean;
  error?: string | null;
  message?: string;
  detail?: TraceDetail;
  cost?: TraceCost;
}

export interface ChatTurn {
  question: string;
  answer: string;
  trace_id: string;
  tokens: number;
  latency_ms: number;
  injection_flagged?: boolean;
}

export interface Cassette {
  id: string;
  name: string;
  source_trace_id: string;
  agent_name: string;
  fixtures: Array<{
    span_id: string;
    seq: number;
    name: string;
    span_type: SpanType;
    args_hash: string;
    output_data: unknown;
  }>;
  chaos_rules: unknown[];
  created_at: string;
}

export interface ChaosSweepRow {
  title: string;
  rationale: string;
  target_name: string;
  fault: string;
  status: "ok" | "error";
  verdict: "error_injected" | "output_changed" | "unchanged";
  dag_edit_distance: number;
  similarity_score: number;
  output_changed: boolean;
  fork_trace_id: string | null;
  summary: string | null;
}

export interface ChaosSweepResult {
  source_trace_id: string;
  preview_only: boolean;
  disclaimer: string;
  total_scenarios: number;
  error_injected: number;
  output_changed: number;
  unchanged: number;
  matrix: ChaosSweepRow[];
}

export interface DeterministicRule {
  kind: string;
  value?: unknown;
  description?: string;
}

export interface EvalCaseDef {
  id: string;
  name: string;
  description?: string;
  baseline_trace_id?: string | null;
  baseline_tag?: string | null;
  candidate_trace_id?: string | null;
  candidate_tag?: string | null;
  rules: DeterministicRule[];
  judge_rubric?: string;
  weight?: number;
}

export interface EvalSuiteDef {
  name: string;
  agent_name: string;
  fail_below: number;
  use_judge: boolean;
  judge_model: string;
  cases: EvalCaseDef[];
}

export interface PlaygroundPreset {
  id: string;
  title: string;
  subtitle: string;
  question: string;
  chaos_rules: Array<{
    target_name: string;
    target_type?: string;
    fault: string;
    params?: Record<string, unknown>;
  }>;
}

export interface PlaygroundPresetsResponse {
  presets: PlaygroundPreset[];
  default_system_prompt: string;
  strict_defense_prompt: string;
  default_model: string;
  models: string[];
}

export interface DiagnosisResult {
  culprit_span: string;
  severity: "low" | "medium" | "high" | "critical";
  plain_english_summary: string;
  root_cause: string;
  fix_summary: string;
  suggested_system_prompt: string;
  suggested_guardrail_code: string;
  mode: "gemini" | "heuristic_offline";
  cached: boolean;
}

export interface ArenaVariantResult {
  label: string;
  model: string;
  trace: Trace;
  output: unknown;
  judge: JudgeVerdict;
  tokens: number;
}

export interface PromptArenaResult {
  source_trace_id: string;
  question: string;
  winner: "A" | "B" | "tie";
  replayed_tool_calls_saved: number;
  token_delta_b_minus_a: number;
  latency_delta_ms_b_minus_a: number;
  variant_a: ArenaVariantResult;
  variant_b: ArenaVariantResult;
}

export interface RedTeamSuggestion {
  title: string;
  rationale: string;
  rule: {
    target_name: string;
    target_type: string;
    fault: string;
    params?: Record<string, unknown>;
  };
}
