from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .evals import load_suite_yaml, render_eval_markdown, run_eval_suite
from .models import ChaosRule, EvalSuite, JudgeFeedback, Span, SpanType, Trace, utc_now
from .redteam import generate_redteam_rules
from .replay import diff_traces, fork_trace_snapshot
from .scrubber import canonical_hash, scrub_data
from .store import DEFAULT_DB_PATH, TraceStore

app = FastAPI(
    title="AgentReplay API",
    version="0.2.0",
    description="Deterministic flight recorder, MCP/HTTP proxy, chaos tester, and 3-tier regression eval API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_store() -> TraceStore:
    db_path = os.environ.get("AGENT_REPLAY_DB", DEFAULT_DB_PATH)
    return TraceStore(db_path)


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
    model: str = "gemini-3.8-flash"


class ChaosSweepRequest(BaseModel):
    use_gemini: bool = False
    max_rules: int = Field(8, ge=1, le=20)
    persist_forks: bool = False


class EvalSuiteSaveRequest(BaseModel):
    suite: EvalSuite
    suite_path: str = "examples/eval_suite.yaml"


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": "0.2.0",
        "db": os.environ.get("AGENT_REPLAY_DB", DEFAULT_DB_PATH),
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
    }


@app.get("/api/analytics")
def analytics() -> dict[str, Any]:
    store = _get_store()
    data = store.analytics_summary()
    data["judge_human_agreement"] = store.compute_judge_agreement()
    data["cassette_count"] = len(store.list_cassettes())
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
    return detail.model_dump()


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
def get_default_suite() -> dict[str, Any]:
    suite_path = Path("examples/eval_suite.yaml")
    if not suite_path.exists():
        raise HTTPException(status_code=404, detail="examples/eval_suite.yaml not found")
    return load_suite_yaml(suite_path).model_dump()


@app.post("/api/evals/run")
def run_eval(body: EvalRunRequest) -> dict[str, Any]:
    store = _get_store()
    if body.suite is not None:
        suite = body.suite
    else:
        path = body.suite_path or "examples/eval_suite.yaml"
        if not Path(path).exists():
            raise HTTPException(status_code=404, detail=f"Eval suite file not found: {path}")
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
