from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .._version import __version__
from ..diagnose import diagnose_trace
from ..models import ChaosRule, Span, SpanType, Trace, utc_now
from ..otlp import export_otlp_json, ingest_otlp_json
from ..pricing import estimate_tokens_cost, estimate_trace_cost
from ..redteam import generate_redteam_rules
from ..replay import diff_traces, fork_trace_snapshot
from ..report import render_trace_html_report
from ..research_agent import DEFAULT_MODEL
from ..scrubber import canonical_hash, scrub_data
from ..store import DEFAULT_DB_PATH
from .deps import get_store, load_env_if_needed

router = APIRouter()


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


class RedTeamRequest(BaseModel):
    use_gemini: bool = False
    model: str = "gemini-3.5-flash-lite"


class ChaosSweepRequest(BaseModel):
    use_gemini: bool = False
    max_rules: int = Field(8, ge=1, le=20)
    persist_forks: bool = False


@router.get("/api/health")
def health() -> dict[str, Any]:
    load_env_if_needed()
    return {
        "status": "ok",
        "version": __version__,
        "db": os.environ.get("AGENT_REPLAY_DB", DEFAULT_DB_PATH),
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
    }


@router.get("/api/analytics")
def analytics() -> dict[str, Any]:
    store = get_store()
    data = store.analytics_summary()
    data["judge_human_agreement"] = store.compute_judge_agreement()
    data["cassette_count"] = len(store.list_cassettes())
    tokens_in, tokens_out = store.total_token_counts()
    data["estimated_total_usd"] = estimate_tokens_cost(tokens_in, tokens_out, DEFAULT_MODEL)
    return data


@router.post("/v1/traces")
def ingest_otlp(payload: dict[str, Any]) -> dict[str, Any]:
    """Standard OpenTelemetry OTLP/JSON trace receiver (`ExportTraceServiceRequest`)."""
    details = ingest_otlp_json(get_store(), payload)
    return {
        "partialSuccess": {},
        "ingested_trace_ids": [d.trace.id for d in details],
        "trace_count": len(details),
    }


@router.get("/api/traces")
def list_traces(
    agent_name: str | None = None,
    status: str | None = None,
    tag: str | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return [t.model_dump() for t in get_store().list_traces(agent_name=agent_name, status=status, tag=tag, limit=limit)]


@router.post("/api/traces/ingest")
def ingest_trace(body: IngestTraceRequest) -> dict[str, Any]:
    """Accept scrubbed trace batches from remote Python, TypeScript, Go, or curl agents."""
    store = get_store()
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
            status="error" if s.error else "ok",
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


@router.get("/api/traces/{trace_id}")
def get_trace(trace_id: str) -> dict[str, Any]:
    detail = get_store().get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return {**detail.model_dump(), "cost": estimate_trace_cost(detail)}


@router.delete("/api/traces/{trace_id}")
def delete_trace(trace_id: str) -> dict[str, bool]:
    if not get_store().delete_trace(trace_id):
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return {"deleted": True}


@router.get("/api/traces/{trace_id}/otel")
def export_trace_otel(trace_id: str) -> dict[str, Any]:
    detail = get_store().get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return export_otlp_json(detail)


@router.get("/api/traces/{trace_id}/report", response_class=HTMLResponse)
def export_trace_report(trace_id: str) -> HTMLResponse:
    detail = get_store().get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return HTMLResponse(
        content=render_trace_html_report(detail),
        headers={"Content-Disposition": f'attachment; filename="{trace_id}.report.html"'},
    )


@router.post("/api/traces/{trace_id}/fork")
def fork_trace(trace_id: str, body: ForkRequest) -> dict[str, Any]:
    try:
        detail = fork_trace_snapshot(
            get_store(),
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


@router.post("/api/traces/{trace_id}/diagnose")
def diagnose_trace_endpoint(trace_id: str) -> dict[str, Any]:
    load_env_if_needed()
    store = get_store()
    detail = store.get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return diagnose_trace(store, detail, model=DEFAULT_MODEL).model_dump()


@router.post("/api/traces/{trace_id}/redteam")
def redteam_trace(trace_id: str, body: RedTeamRequest | None = None) -> list[dict[str, Any]]:
    detail = get_store().get_trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    req = body or RedTeamRequest()
    return generate_redteam_rules(detail, use_gemini=req.use_gemini, model=req.model)


@router.post("/api/traces/{trace_id}/chaos-sweep")
def chaos_sweep(trace_id: str, body: ChaosSweepRequest | None = None) -> dict[str, Any]:
    store = get_store()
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
        verdict = (
            "error_injected"
            if forked.trace.status == "error"
            else ("output_changed" if d.output_changed else "unchanged")
        )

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

    error_injected = sum(1 for r in matrix if r["verdict"] == "error_injected")
    output_changed = sum(1 for r in matrix if r["verdict"] == "output_changed")
    unchanged = sum(1 for r in matrix if r["verdict"] == "unchanged")
    return {
        "source_trace_id": trace_id,
        "preview_only": True,
        "disclaimer": (
            "Snapshot preview only — agent code was NOT re-executed. "
            "Use `agentreplay run --target module:fn --replay <trace_id> --chaos rules.yaml` "
            "to test real retry/recovery behavior."
        ),
        "total_scenarios": len(matrix),
        "error_injected": error_injected,
        "output_changed": output_changed,
        "unchanged": unchanged,
        "matrix": matrix,
    }


@router.get("/api/diff")
def get_diff(baseline: str = Query(...), candidate: str = Query(...)) -> dict[str, Any]:
    try:
        return diff_traces(get_store(), baseline, candidate).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
