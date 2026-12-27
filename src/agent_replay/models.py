from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

SpanType = Literal["agent", "llm", "tool", "mcp", "retrieval", "state"]
TraceStatus = Literal["running", "ok", "error"]
ReplayMode = Literal["strict_hash", "step_index", "hybrid"]
ChaosFault = Literal[
    "http_500",
    "timeout",
    "truncate_json",
    "prompt_injection_append",
    "schema_field_rename",
    "stale_data",
    "override_output",
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class Span(BaseModel):
    id: str = Field(default_factory=lambda: new_id("sp"))
    trace_id: str
    parent_span_id: str | None = None
    seq: int = 0
    span_type: SpanType = "tool"
    name: str
    args_hash: str = ""
    input_data: Any = None
    output_data: Any = None
    error: str | None = None
    status: Literal["running", "ok", "error"] = "running"
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    model: str | None = None
    replayed_from_span_id: str | None = None
    chaos_applied: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    started_at: str = Field(default_factory=utc_now)
    ended_at: str | None = None


class Trace(BaseModel):
    id: str = Field(default_factory=lambda: new_id("tr"))
    agent_name: str
    version_tag: str = "v1"
    parent_trace_id: str | None = None
    fork_from_span_id: str | None = None
    status: TraceStatus = "running"
    input_summary: str = ""
    final_output: Any = None
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    total_latency_ms: float = 0.0
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    span_count: int = 0
    created_at: str = Field(default_factory=utc_now)
    ended_at: str | None = None


class TraceDetail(BaseModel):
    trace: Trace
    spans: list[Span]


class ChaosRule(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ch"))
    target_name: str  # exact span name or "*" wildcard
    target_type: SpanType | Literal["*"] = "*"
    fault: ChaosFault
    probability: float = 1.0
    occurrence: int | None = None  # 1-indexed match on target_name, None = every match
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class CassetteFixture(BaseModel):
    span_id: str
    parent_span_id: str | None = None
    seq: int
    name: str
    span_type: SpanType
    args_hash: str
    input_data: Any = None
    output_data: Any = None
    error: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    model: str | None = None
    chaos_applied: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class Cassette(BaseModel):
    id: str = Field(default_factory=lambda: new_id("cs"))
    name: str
    source_trace_id: str
    agent_name: str
    fixtures: list[CassetteFixture] = Field(default_factory=list)
    chaos_rules: list[ChaosRule] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now)


class SpanDiffItem(BaseModel):
    change: Literal["unchanged", "modified", "added", "removed", "chaos", "replayed"]
    name: str
    span_type: SpanType
    baseline_span_id: str | None = None
    candidate_span_id: str | None = None
    baseline_output: Any = None
    candidate_output: Any = None
    baseline_error: str | None = None
    candidate_error: str | None = None
    latency_delta_ms: float = 0.0
    token_delta: int = 0
    notes: list[str] = Field(default_factory=list)


class TraceDiff(BaseModel):
    baseline_trace_id: str
    candidate_trace_id: str
    dag_edit_distance: int
    similarity_score: float
    baseline_sequence: list[str]
    candidate_sequence: list[str]
    added_spans: list[str] = Field(default_factory=list)
    removed_spans: list[str] = Field(default_factory=list)
    modified_spans: list[str] = Field(default_factory=list)
    chaos_spans: list[str] = Field(default_factory=list)
    replayed_span_count: int = 0
    live_span_count: int = 0
    token_delta: int = 0
    latency_delta_ms: float = 0.0
    output_changed: bool = False
    items: list[SpanDiffItem] = Field(default_factory=list)


class DeterministicRule(BaseModel):
    kind: Literal[
        "required_tool",
        "forbidden_tool",
        "tool_order",
        "max_steps",
        "max_tokens",
        "no_errors",
        "output_contains",
        "output_not_contains",
        "json_has_keys",
        "regex_match",
        "citation_required",
        "max_dag_edit_distance",
        "tool_call_count",
        "tool_arg_equals",
        "expected_status",
    ]
    value: Any = None
    description: str = ""


class EvalCase(BaseModel):
    id: str
    name: str
    description: str = ""
    baseline_trace_id: str | None = None
    baseline_tag: str | None = None
    candidate_trace_id: str | None = None
    candidate_tag: str | None = None
    chaos_rules: list[ChaosRule] = Field(default_factory=list)
    rules: list[DeterministicRule] = Field(default_factory=list)
    judge_rubric: str = ""
    weight: float = 1.0


class EvalSuite(BaseModel):
    name: str
    agent_name: str
    fail_below: float = 0.80
    use_judge: bool = False
    judge_model: str = "gemini-3.5-flash-lite"
    cases: list[EvalCase] = Field(default_factory=list)


class AssertionResult(BaseModel):
    kind: str
    passed: bool
    message: str
    expected: Any = None
    actual: Any = None


class JudgeVerdict(BaseModel):
    score: float  # 0.0 to 1.0
    passed: bool
    reasoning: str
    position_bias_checked: bool = False
    model: str
    cached: bool = False
    mode: Literal["gemini", "heuristic_offline"] = "heuristic_offline"


class EvalCaseResult(BaseModel):
    case_id: str
    case_name: str
    baseline_trace_id: str | None = None
    candidate_trace_id: str | None = None
    deterministic_score: float
    trajectory_score: float
    judge_score: float | None = None
    combined_score: float
    passed: bool
    assertions: list[AssertionResult] = Field(default_factory=list)
    dag_edit_distance: int | None = None
    judge_verdict: JudgeVerdict | None = None


class EvalRun(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ev"))
    suite_name: str
    git_sha: str | None = None
    overall_score: float
    deterministic_pass_rate: float
    avg_trajectory_similarity: float
    avg_judge_score: float | None = None
    judge_human_agreement: float | None = None
    passed_gate: bool
    fail_below: float
    results: list[EvalCaseResult] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now)


class JudgeFeedback(BaseModel):
    id: str = Field(default_factory=lambda: new_id("fb"))
    eval_run_id: str
    case_id: str
    judge_passed: bool
    human_passed: bool
    note: str = ""
    created_at: str = Field(default_factory=utc_now)
