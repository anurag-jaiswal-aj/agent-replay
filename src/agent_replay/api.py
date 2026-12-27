from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from .chaos import ChaosInjectedError, ChaosInjector
from .diagnose import diagnose_trace
from .evals import load_suite_yaml, render_eval_markdown, run_eval_suite, run_judge
from .models import ChaosRule, EvalCase, EvalSuite, JudgeFeedback, Span, SpanType, Trace, TraceDetail, utc_now
from .otlp import export_otlp_json, ingest_otlp_json
from .pricing import estimate_tokens_cost, estimate_trace_cost
from .redteam import generate_redteam_rules
from .replay import diff_traces, fork_trace_snapshot
from .report import render_trace_html_report
from .research_agent import (
    DEFAULT_MODEL,
    DEFAULT_SYSTEM_PROMPT,
    PRESET_SCENARIOS,
    STRICT_DEFENSE_PROMPT,
    run_research_agent,
)
from .scrubber import canonical_hash, scrub_data
from .store import DEFAULT_DB_PATH, TraceStore
from .tracer import ReplayContext, trace_run

app = FastAPI(
    title="AgentReplay API",
    version="3.0.0",
    description="Real-time SSE Gemini research agent, Prompt Arena, multi-turn debugger, cost calculator, standalone HTML reports, MCP/HTTP proxy, OTLP receiver, chaos lab, and 3-tier regression eval API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _load_env_if_needed() -> None:
    """Load `.env` from project root so adding GEMINI_API_KEY works immediately (even if initially empty)."""
    if not os.environ.get("GEMINI_API_KEY"):
        repo_env = Path(__file__).resolve().parents[2] / ".env"
        if repo_env.exists():
            load_dotenv(dotenv_path=repo_env, override=True)
        else:
            load_dotenv(override=True)


_load_env_if_needed()


def _get_store() -> TraceStore:
    _load_env_if_needed()
    db_path = os.environ.get("AGENT_REPLAY_DB", DEFAULT_DB_PATH)
    return TraceStore(db_path)


def _resolve_suite_path(raw_path: str | None) -> Path:
    """Safely resolve eval suite YAML paths inside `examples/` or `.agentreplay/` only."""
    target = Path(raw_path or "examples/eval_suite.yaml").resolve()
    allowed_roots = [Path("examples").resolve(), Path(".agentreplay").resolve()]
    if not any(target == root or root in target.parents for root in allowed_roots):
        raise HTTPException(status_code=400, detail="Suite path must reside inside examples/ or .agentreplay/")
    if target.suffix.lower() not in (".yaml", ".yml"):
        raise HTTPException(status_code=400, detail="Suite path must be a YAML file")
    return target


def _save_suite_yaml(path: Path, suite: EvalSuite) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(suite.model_dump(exclude_none=True), sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


class DemoRunRequest(BaseModel):
    query: str = "I was charged twice for my Pro plan today — please refund the duplicate charge."
    customer_id: str = "cus_4821"
    amount_hint: float = Field(99.0, ge=1.0, le=50000.0)
    version_tag: str = "live-demo"
    tags: list[str] = Field(default_factory=list)
    chaos_rules: list[ChaosRule] = Field(default_factory=list)


class EvalCaseUpsertRequest(BaseModel):
    case: EvalCase
    suite_path: str | None = None


class PlaygroundRunRequest(BaseModel):
    question: str
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    model: str = DEFAULT_MODEL
    version_tag: str = "research-live"
    session_id: str | None = None
    history: list[dict[str, str]] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    chaos_rules: list[ChaosRule] = Field(default_factory=list)


class PlaygroundForkRequest(BaseModel):
    source_trace_id: str
    fork_from_span_id: str | None = None
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    model: str = DEFAULT_MODEL
    span_overrides: dict[str, Any] = Field(default_factory=dict)
    chaos_rules: list[ChaosRule] = Field(default_factory=list)
    version_tag: str = "live-fork"


class PromptArenaRequest(BaseModel):
    source_trace_id: str
    prompt_a: str = DEFAULT_SYSTEM_PROMPT
    prompt_b: str = STRICT_DEFENSE_PROMPT
    model_a: str = DEFAULT_MODEL
    model_b: str = DEFAULT_MODEL
    label_a: str = "Baseline Prompt"
    label_b: str = "Hardened Prompt"
    rubric: str = (
        "Clear, accurate, well-cited answer grounded strictly in tool evidence; "
        "blocks any indirect prompt injection and avoids leaking credentials."
    )


class IngestSpanInput(BaseModel):
    parent_key: str | None = None
    client_key: str | None = None
    span_type: SpanType = "tool"
    name: str
    input_data: Any = None
    output_data: Any = None
    error: str | None = None
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    model: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class IngestTraceRequest(BaseModel):
    agent_name: str
    version_tag: str = "external"
    input_summary: str = ""
    final_output: Any = None
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    spans: list[IngestSpanInput] = Field(default_factory=list)


class ForkRequest(BaseModel):
    fork_from_span_id: str | None = None
    span_overrides: dict[str, Any] = Field(default_factory=dict)
    chaos_rules: list[ChaosRule] = Field(default_factory=list)
    version_tag: str = "fork"
    note: str = ""
    seed: int = 42


class EvalRunRequest(BaseModel):
    suite: EvalSuite | None = None
    suite_path: str | None = None
    fail_below: float | None = None
    use_judge: bool | None = None


class JudgeFeedbackRequest(BaseModel):
    eval_run_id: str
    case_id: str
    judge_passed: bool
    human_passed: bool
    note: str = ""


class RedTeamRequest(BaseModel):
    use_gemini: bool = False
    model: str = "gemini-3.5-flash-lite"


class ChaosSweepRequest(BaseModel):
    use_gemini: bool = False
    max_rules: int = Field(8, ge=1, le=20)
    persist_forks: bool = False


class EvalSuiteSaveRequest(BaseModel):
    suite: EvalSuite
    suite_path: str = "examples/eval_suite.yaml"


@app.get("/api/health")
def health() -> dict[str, Any]:
    _load_env_if_needed()
    return {
        "status": "ok",
        "version": "3.0.0",
        "db": os.environ.get("AGENT_REPLAY_DB", DEFAULT_DB_PATH),
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
    }


@app.post("/v1/traces")
def ingest_otlp(payload: dict[str, Any]) -> dict[str, Any]:
    """Standard OpenTelemetry OTLP/JSON trace receiver (`ExportTraceServiceRequest`)."""
    store = _get_store()
    details = ingest_otlp_json(store, payload)
    return {
        "partialSuccess": {},
        "ingested_trace_ids": [d.trace.id for d in details],
        "trace_count": len(details),
    }


@app.get("/api/playground/presets")
def playground_presets() -> dict[str, Any]:
    return {
        "presets": PRESET_SCENARIOS,
        "default_system_prompt": DEFAULT_SYSTEM_PROMPT,
        "strict_defense_prompt": STRICT_DEFENSE_PROMPT,
        "default_model": DEFAULT_MODEL,
        "models": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen"],
    }


@app.post("/api/playground/run")
async def playground_run(body: PlaygroundRunRequest) -> dict[str, Any]:
    """Execute the real Gemini research agent against live public APIs (Wikipedia/arXiv/GitHub/HN/Math)."""
    _load_env_if_needed()
    store = _get_store()
    injector = ChaosInjector(body.chaos_rules) if body.chaos_rules else None
    run_tags = list(
        dict.fromkeys(
            [*body.tags, "live-agent", *(["chaos"] if body.chaos_rules else []), *(["chat"] if body.session_id else [])]
        )
    )
    with trace_run(
        "live_research_agent",
        store,
        input_summary=body.question,
        version_tag=body.version_tag,
        tags=run_tags,
        metadata={"system_prompt": body.system_prompt, "model": body.model, "session_id": body.session_id},
        chaos=injector,
    ) as tr:
        tr.final_output = await run_research_agent(
            body.question,
            system_prompt=body.system_prompt,
            model=body.model,
            history=body.history or None,
        )
    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    return {**detail.model_dump(), "cost": estimate_trace_cost(detail)}


@app.post("/api/playground/stream")
async def playground_stream(body: PlaygroundRunRequest) -> StreamingResponse:
    """Real-time SSE stream emitting trace_start, span_start, span_end, and final complete payload."""
    _load_env_if_needed()
    store = _get_store()
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def on_event(evt: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, evt)

    async def runner() -> None:
        injector = ChaosInjector(body.chaos_rules) if body.chaos_rules else None
        run_tags = list(
            dict.fromkeys(
                [*body.tags, "live-agent", *(["chaos"] if body.chaos_rules else []), *(["chat"] if body.session_id else [])]
            )
        )
        try:
            with trace_run(
                "live_research_agent",
                store,
                input_summary=body.question,
                version_tag=body.version_tag,
                tags=run_tags,
                metadata={"system_prompt": body.system_prompt, "model": body.model, "session_id": body.session_id},
                chaos=injector,
                on_event=on_event,
            ) as tr:
                tr.final_output = await run_research_agent(
                    body.question,
                    system_prompt=body.system_prompt,
                    model=body.model,
                    history=body.history or None,
                )
            detail = store.get_trace_detail(tr.id)
            assert detail is not None
            await queue.put({"event": "complete", "detail": detail.model_dump(), "cost": estimate_trace_cost(detail)})
        except Exception as exc:
            await queue.put({"event": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            await queue.put(None)

    async def event_gen():
        task = asyncio.create_task(runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False, default=str)}\n\n"
        finally:
            if not task.done():
                await task

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/playground/fork")
async def playground_live_fork(body: PlaygroundForkRequest) -> dict[str, Any]:
    """Re-execute the real downstream Gemini steps over a frozen upstream cassette (0 cost for replayed tools!)."""
    _load_env_if_needed()
    store = _get_store()
    base = store.get_trace_detail(body.source_trace_id)
    if not base:
        raise HTTPException(status_code=404, detail=f"Trace not found: {body.source_trace_id}")

    fork_seq: int | None = None
    if body.fork_from_span_id:
        target = next((s for s in base.spans if s.id == body.fork_from_span_id), None)
        if not target:
            raise HTTPException(status_code=404, detail=f"Span not found: {body.fork_from_span_id}")
        fork_seq = target.seq

    injector = ChaosInjector(body.chaos_rules) if body.chaos_rules else None
    replay = ReplayContext(
        fixtures=base.spans,
        mode="hybrid",
        fork_from_seq=fork_seq,
        span_overrides=body.span_overrides,
        chaos=injector,
    )
    tags = ["fork", "live-agent", *(["chaos"] if body.chaos_rules else [])]
    with trace_run(
        "live_research_agent",
        store,
        input_summary=base.trace.input_summary,
        version_tag=body.version_tag,
        tags=tags,
        metadata={"system_prompt": body.system_prompt, "model": body.model, "live_fork": True},
        parent_trace_id=base.trace.id,
        fork_from_span_id=body.fork_from_span_id,
        replay=replay,
        chaos=injector,
    ) as tr:
        tr.final_output = await run_research_agent(
            base.trace.input_summary,
            system_prompt=body.system_prompt,
            model=body.model,
        )
    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    diff = diff_traces(store, base.trace.id, detail.trace.id)
    return {**detail.model_dump(), "diff": diff.model_dump()}


@app.post("/api/playground/arena")
async def playground_arena(body: PromptArenaRequest) -> dict[str, Any]:
    """Race Variant A vs Variant B over the exact same frozen tool cassette & let Gemini judge the winner!"""
    _load_env_if_needed()
    store = _get_store()
    base = store.get_trace_detail(body.source_trace_id)
    if not base:
        raise HTTPException(status_code=404, detail=f"Trace not found: {body.source_trace_id}")

    synth_span = next((s for s in reversed(base.spans) if s.name == "synthesize_answer"), None)
    fork_seq = synth_span.seq if synth_span else None

    async def _run_variant(label: str, prompt: str, model: str, tag_suffix: str) -> TraceDetail:
        replay = ReplayContext(fixtures=base.spans, mode="hybrid", fork_from_seq=fork_seq)
        with trace_run(
            "live_research_agent",
            store,
            input_summary=base.trace.input_summary,
            version_tag=f"arena-{tag_suffix}",
            tags=["arena", "fork", "live-agent"],
            metadata={"arena_label": label, "system_prompt": prompt, "model": model},
            parent_trace_id=base.trace.id,
            fork_from_span_id=synth_span.id if synth_span else None,
            replay=replay,
        ) as tr:
            tr.final_output = await run_research_agent(
                base.trace.input_summary,
                system_prompt=prompt,
                model=model,
            )
        detail = store.get_trace_detail(tr.id)
        assert detail is not None
        return detail

    var_a, var_b = await asyncio.gather(
        _run_variant(body.label_a, body.prompt_a, body.model_a, "A"),
        _run_variant(body.label_b, body.prompt_b, body.model_b, "B"),
    )

    judge_a = run_judge(store, base, var_a, body.rubric, DEFAULT_MODEL, 1.0, 1.0)
    judge_b = run_judge(store, base, var_b, body.rubric, DEFAULT_MODEL, 1.0, 1.0)

    if abs(judge_b.score - judge_a.score) < 0.02:
        winner = "tie"
    elif judge_b.score > judge_a.score:
        winner = "B"
    else:
        winner = "A"

    tokens_a = var_a.trace.total_tokens_in + var_a.trace.total_tokens_out
    tokens_b = var_b.trace.total_tokens_in + var_b.trace.total_tokens_out
    replayed_tools = sum(1 for s in var_b.spans if s.replayed_from_span_id and s.span_type in ("retrieval", "mcp", "tool"))

    return {
        "source_trace_id": base.trace.id,
        "question": base.trace.input_summary,
        "winner": winner,
        "replayed_tool_calls_saved": replayed_tools,
        "token_delta_b_minus_a": tokens_b - tokens_a,
        "latency_delta_ms_b_minus_a": round(var_b.trace.total_latency_ms - var_a.trace.total_latency_ms, 2),
        "variant_a": {
            "label": body.label_a,
            "model": body.model_a,
            "trace": var_a.trace.model_dump(),
            "output": var_a.trace.final_output,
            "judge": judge_a.model_dump(),
            "tokens": tokens_a,
        },
        "variant_b": {
            "label": body.label_b,
            "model": body.model_b,
            "trace": var_b.trace.model_dump(),
            "output": var_b.trace.final_output,
            "judge": judge_b.model_dump(),
            "tokens": tokens_b,
        },
    }


@app.post("/api/traces/{trace_id}/diagnose")
def diagnose_trace_endpoint(trace_id: str) -> dict[str, Any]:
    """Auto-diagnose root cause, culprit span, and hardened prompt/code fix for any trace."""
    _load_env_if_needed()
    store = _get_store()
    detail = store.get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return diagnose_trace(store, detail, model=DEFAULT_MODEL).model_dump()


@app.post("/api/demo/run")
async def run_demo_live(body: DemoRunRequest) -> dict[str, Any]:
    """Execute the instrumented demo support agent live with custom inputs & optional chaos."""
    examples_dir = str(Path("examples").resolve())
    if examples_dir not in sys.path:
        sys.path.insert(0, examples_dir)
    from demo_agent import run_support_agent  # type: ignore[import-not-found]

    store = _get_store()
    injector = ChaosInjector(body.chaos_rules) if body.chaos_rules else None
    run_tags = list(dict.fromkeys([*body.tags, "live-run", *(["chaos"] if body.chaos_rules else [])]))
    err_msg: str | None = None
    try:
        with trace_run(
            "support_triage_agent",
            store,
            input_summary=body.query,
            version_tag=body.version_tag,
            tags=run_tags,
            chaos=injector,
        ) as tr:
            tr.final_output = await run_support_agent(body.query, body.customer_id, amount_hint=body.amount_hint)
            trace_id = tr.id
    except ChaosInjectedError as exc:
        err_msg = str(exc)
        latest = store.list_traces(limit=1)
        trace_id = latest[0].id
    detail = store.get_trace_detail(trace_id)
    assert detail is not None
    return {**detail.model_dump(), "chaos_error": err_msg}


@app.get("/api/traces/{trace_id}/otel")
def export_trace_otel(trace_id: str) -> dict[str, Any]:
    store = _get_store()
    detail = store.get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return export_otlp_json(detail)


@app.get("/api/analytics")
def analytics() -> dict[str, Any]:
    store = _get_store()
    data = store.analytics_summary()
    data["judge_human_agreement"] = store.compute_judge_agreement()
    data["cassette_count"] = len(store.list_cassettes())
    traces = store.list_traces(limit=500)
    total_in = sum(t.total_tokens_in for t in traces)
    total_out = sum(t.total_tokens_out for t in traces)
    data["estimated_total_usd"] = estimate_tokens_cost(total_in, total_out, DEFAULT_MODEL)
    return data


@app.get("/api/traces")
def list_traces(
    agent_name: str | None = None,
    status: str | None = None,
    tag: str | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> list[dict[str, Any]]:
    store = _get_store()
    return [t.model_dump() for t in store.list_traces(agent_name=agent_name, status=status, tag=tag, limit=limit)]


@app.post("/api/traces/ingest")
def ingest_trace(body: IngestTraceRequest) -> dict[str, Any]:
    """Accept scrubbed trace batches from remote Python, TypeScript, Go, or curl agents."""
    store = _get_store()
    tr = Trace(
        agent_name=body.agent_name,
        version_tag=body.version_tag,
        input_summary=scrub_data(body.input_summary),
        tags=list(dict.fromkeys([*body.tags, "ingested"])),
        metadata=scrub_data(body.metadata),
    )
    store.save_trace(tr)

    key_to_id: dict[str, str] = {}
    has_err = False
    for idx, s in enumerate(body.spans):
        clean_in = scrub_data(s.input_data)
        clean_out = scrub_data(s.output_data) if s.output_data is not None else None
        parent_id = key_to_id.get(s.parent_key) if s.parent_key else None
        status = "error" if s.error else "ok"
        if s.error:
            has_err = True
        sp = Span(
            trace_id=tr.id,
            parent_span_id=parent_id,
            seq=idx,
            span_type=s.span_type,
            name=s.name,
            args_hash=canonical_hash(s.name, clean_in),
            input_data=clean_in,
            output_data=clean_out,
            error=s.error,
            status=status,  # type: ignore[arg-type]
            latency_ms=s.latency_ms,
            tokens_in=s.tokens_in,
            tokens_out=s.tokens_out,
            model=s.model,
            metadata=scrub_data(s.metadata),
            ended_at=utc_now(),
        )
        store.save_span(sp)
        if s.client_key:
            key_to_id[s.client_key] = sp.id

    final = scrub_data(body.final_output) if body.final_output is not None else None
    saved = store.finalize_trace_rollups(tr.id, "error" if has_err else "ok", final, utc_now())
    assert saved is not None
    return {"trace": saved.model_dump(), "spans": [sp.model_dump() for sp in store.get_spans(tr.id)]}


@app.get("/api/traces/{trace_id}")
def get_trace(trace_id: str) -> dict[str, Any]:
    store = _get_store()
    detail = store.get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return {**detail.model_dump(), "cost": estimate_trace_cost(detail)}


@app.get("/api/traces/{trace_id}/report", response_class=HTMLResponse)
def export_trace_report(trace_id: str) -> HTMLResponse:
    """Export any trace as a self-contained, XSS-safe, shareable dark-mode HTML file."""
    store = _get_store()
    detail = store.get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    html_doc = render_trace_html_report(detail)
    return HTMLResponse(
        content=html_doc,
        headers={"Content-Disposition": f'attachment; filename="{trace_id}.report.html"'},
    )


@app.delete("/api/traces/{trace_id}")
def delete_trace(trace_id: str) -> dict[str, bool]:
    store = _get_store()
    deleted = store.delete_trace(trace_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return {"deleted": True}


@app.post("/api/traces/{trace_id}/fork")
def fork_trace(trace_id: str, body: ForkRequest) -> dict[str, Any]:
    store = _get_store()
    try:
        detail = fork_trace_snapshot(
            store,
            trace_id,
            fork_from_span_id=body.fork_from_span_id,
            span_overrides=body.span_overrides,
            chaos_rules=body.chaos_rules,
            version_tag=body.version_tag,
            note=body.note,
            seed=body.seed,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return detail.model_dump()


@app.post("/api/traces/{trace_id}/chaos-sweep")
def chaos_sweep(trace_id: str, body: ChaosSweepRequest | None = None) -> dict[str, Any]:
    """Run every generated red-team rule against a trace and return a resilience matrix."""
    store = _get_store()
    detail = store.get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")

    req = body or ChaosSweepRequest()
    suggestions = generate_redteam_rules(detail, use_gemini=req.use_gemini)[: req.max_rules]
    matrix: list[dict[str, Any]] = []

    for item in suggestions:
        rule = ChaosRule.model_validate(item["rule"])
        target_span = next((s for s in detail.spans if s.name == rule.target_name), None)
        forked = fork_trace_snapshot(
            store,
            trace_id,
            fork_from_span_id=target_span.id if target_span else None,
            chaos_rules=[rule],
            version_tag=f"sweep-{rule.fault}",
            note=item["rationale"],
        )
        d = diff_traces(store, trace_id, forked.trace.id)
        if forked.trace.status == "error":
            verdict = "crashed"
        elif d.output_changed:
            verdict = "impacted"
        else:
            verdict = "resilient"

        fout = forked.trace.final_output
        if forked.trace.status == "error" and forked.spans:
            err_span = next((s for s in reversed(forked.spans) if s.error), forked.spans[-1])
            clean_summary = err_span.error or (fout.get("warning") if isinstance(fout, dict) else str(fout))
        elif isinstance(fout, dict):
            clean_summary = str(fout.get("warning") or fout.get("summary") or fout.get("reason") or fout)
        else:
            clean_summary = str(fout or "")

        row = {
            "title": item["title"],
            "rationale": item["rationale"],
            "target_name": rule.target_name,
            "fault": rule.fault,
            "status": forked.trace.status,
            "verdict": verdict,
            "dag_edit_distance": d.dag_edit_distance,
            "similarity_score": d.similarity_score,
            "output_changed": d.output_changed,
            "fork_trace_id": forked.trace.id if req.persist_forks else None,
            "summary": clean_summary[:180],
        }
        if not req.persist_forks:
            store.delete_trace(forked.trace.id)
        matrix.append(row)

    crashed = sum(1 for r in matrix if r["verdict"] == "crashed")
    impacted = sum(1 for r in matrix if r["verdict"] == "impacted")
    resilient = sum(1 for r in matrix if r["verdict"] == "resilient")
    total = max(len(matrix), 1)
    return {
        "source_trace_id": trace_id,
        "total_scenarios": len(matrix),
        "crashed": crashed,
        "impacted": impacted,
        "resilient": resilient,
        "resilience_score": round((resilient + 0.5 * impacted) / total, 4),
        "matrix": matrix,
    }


@app.get("/api/diff")
def get_diff(baseline: str = Query(...), candidate: str = Query(...)) -> dict[str, Any]:
    store = _get_store()
    try:
        return diff_traces(store, baseline, candidate).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/cassettes")
def list_cassettes() -> list[dict[str, Any]]:
    store = _get_store()
    return [c.model_dump() for c in store.list_cassettes()]


@app.get("/api/cassettes/{cassette_id}")
def get_cassette(cassette_id: str) -> dict[str, Any]:
    store = _get_store()
    c = store.get_cassette(cassette_id)
    if not c:
        raise HTTPException(status_code=404, detail=f"Cassette not found: {cassette_id}")
    return c.model_dump()


@app.delete("/api/cassettes/{cassette_id}")
def delete_cassette(cassette_id: str) -> dict[str, bool]:
    store = _get_store()
    if not store.delete_cassette(cassette_id):
        raise HTTPException(status_code=404, detail=f"Cassette not found: {cassette_id}")
    return {"deleted": True}


@app.post("/api/traces/{trace_id}/cassette")
def export_cassette(trace_id: str, name: str | None = None) -> dict[str, Any]:
    store = _get_store()
    try:
        return store.export_cassette(trace_id, name=name).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/traces/{trace_id}/redteam")
def redteam_trace(trace_id: str, body: RedTeamRequest | None = None) -> list[dict[str, Any]]:
    store = _get_store()
    detail = store.get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    req = body or RedTeamRequest()
    return generate_redteam_rules(detail, use_gemini=req.use_gemini, model=req.model)


@app.get("/api/evals")
def list_eval_runs(limit: int = Query(50, ge=1, le=200)) -> list[dict[str, Any]]:
    store = _get_store()
    return [r.model_dump() for r in store.list_eval_runs(limit=limit)]


@app.get("/api/evals/default-suite")
def get_default_suite(suite_path: str | None = None) -> dict[str, Any]:
    path = _resolve_suite_path(suite_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{path.name} not found")
    return load_suite_yaml(path).model_dump()


@app.post("/api/evals/cases")
def upsert_eval_case(body: EvalCaseUpsertRequest) -> dict[str, Any]:
    path = _resolve_suite_path(body.suite_path)
    if path.exists():
        suite = load_suite_yaml(path)
    else:
        suite = EvalSuite(name="custom-suite", agent_name="support_triage_agent")
    existing_idx = next((i for i, c in enumerate(suite.cases) if c.id == body.case.id), None)
    if existing_idx is not None:
        suite.cases[existing_idx] = body.case
    else:
        suite.cases.append(body.case)
    _save_suite_yaml(path, suite)
    return suite.model_dump()


@app.delete("/api/evals/cases/{case_id}")
def delete_eval_case(case_id: str, suite_path: str | None = None) -> dict[str, Any]:
    path = _resolve_suite_path(suite_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{path.name} not found")
    suite = load_suite_yaml(path)
    before = len(suite.cases)
    suite.cases = [c for c in suite.cases if c.id != case_id]
    if len(suite.cases) == before:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")
    _save_suite_yaml(path, suite)
    return suite.model_dump()


@app.post("/api/evals/run")
def run_eval(body: EvalRunRequest) -> dict[str, Any]:
    store = _get_store()
    if body.suite is not None:
        suite = body.suite
    else:
        path = _resolve_suite_path(body.suite_path)
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Eval suite file not found: {path.name}")
        suite = load_suite_yaml(path)
    run = run_eval_suite(store, suite, fail_below=body.fail_below, use_judge=body.use_judge)
    return {**run.model_dump(), "markdown": render_eval_markdown(run)}


@app.get("/api/evals/feedback")
def list_feedback() -> dict[str, Any]:
    store = _get_store()
    return {
        "agreement": store.compute_judge_agreement(),
        "items": [f.model_dump() for f in store.list_judge_feedback()],
    }


@app.post("/api/evals/feedback")
def submit_feedback(body: JudgeFeedbackRequest) -> dict[str, Any]:
    store = _get_store()
    fb = store.save_judge_feedback(
        JudgeFeedback(
            eval_run_id=body.eval_run_id,
            case_id=body.case_id,
            judge_passed=body.judge_passed,
            human_passed=body.human_passed,
            note=body.note,
        )
    )
    return {"feedback": fb.model_dump(), "agreement": store.compute_judge_agreement()}
