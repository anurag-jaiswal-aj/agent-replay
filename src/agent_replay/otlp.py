"""OpenTelemetry (OTLP/JSON) ingestion & export converters for zero-friction interoperability.

Accepts standard `resourceSpans -> scopeSpans -> spans` payloads on `POST /v1/traces`
and exports any recorded AgentReplay trace back to OTLP/JSON (`GET /api/traces/{id}/otel`).
"""
from __future__ import annotations

import hashlib
import time
from typing import Any

from ._version import __version__
from .models import Span, SpanType, Trace, TraceDetail, utc_now
from .scrubber import canonical_hash, scrub_data
from .store import TraceStore


def _attrs_to_dict(attrs: list[dict[str, Any]] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in attrs or []:
        key = item.get("key")
        val_obj = item.get("value") or {}
        if not key:
            continue
        if "stringValue" in val_obj:
            out[key] = val_obj["stringValue"]
        elif "intValue" in val_obj:
            out[key] = int(val_obj["intValue"])
        elif "doubleValue" in val_obj:
            out[key] = float(val_obj["doubleValue"])
        elif "boolValue" in val_obj:
            out[key] = bool(val_obj["boolValue"])
        else:
            out[key] = str(val_obj)
    return out


def _infer_span_type(name: str, attrs: dict[str, Any]) -> SpanType:
    explicit = str(attrs.get("agentreplay.span_type") or attrs.get("gen_ai.operation.name") or "").lower()
    if explicit in ("agent", "llm", "tool", "mcp", "retrieval", "state"):
        return explicit  # type: ignore[return-value]
    if "chat" in explicit or "generate" in explicit or "gen_ai.request.model" in attrs:
        return "llm"
    low = name.lower()
    if "mcp" in low:
        return "mcp"
    if "retriev" in low or "search" in low or "rag" in low or "embed" in low:
        return "retrieval"
    if "agent" in low or "orchestr" in low:
        return "agent"
    if "policy" in low or "guard" in low or "state" in low:
        return "state"
    return "tool"


def _parse_int(raw: Any, field_name: str) -> int:
    if raw is None or raw == "":
        return 0
    if isinstance(raw, bool):
        raise ValueError(f"Expected integer for '{field_name}', got bool")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer for '{field_name}': {raw!r}") from exc


def ingest_otlp_json(store: TraceStore, payload: dict[str, Any]) -> list[TraceDetail]:
    """Validate and atomically persist an OTLP/JSON `ExportTraceServiceRequest` (S7 fix)."""
    if not isinstance(payload, dict):
        raise ValueError("OTLP payload must be a JSON object")

    res_spans_raw = payload.get("resourceSpans")
    if res_spans_raw is None:
        return []
    if not isinstance(res_spans_raw, list):
        raise ValueError("'resourceSpans' must be a list")

    grouped: dict[str, tuple[str, list[dict[str, Any]]]] = {}

    for res_span in res_spans_raw:
        if not isinstance(res_span, dict):
            raise ValueError("Each entry in 'resourceSpans' must be an object")
        resource = res_span.get("resource")
        if resource is not None and not isinstance(resource, dict):
            raise ValueError("'resource' must be an object")
        res_attrs = _attrs_to_dict((resource or {}).get("attributes"))
        service_name = str(res_attrs.get("service.name") or "otlp_agent")

        scope_spans = res_span.get("scopeSpans") or []
        if not isinstance(scope_spans, list):
            raise ValueError("'scopeSpans' must be a list")
        for scope_span in scope_spans:
            if not isinstance(scope_span, dict):
                raise ValueError("Each entry in 'scopeSpans' must be an object")
            raw_list = scope_span.get("spans") or []
            if not isinstance(raw_list, list):
                raise ValueError("'spans' must be a list")
            for sp in raw_list:
                if not isinstance(sp, dict):
                    raise ValueError("Each span entry must be an object")
                tid = str(sp.get("traceId") or "default")
                grouped.setdefault(tid, (service_name, []))[1].append(sp)

    # Validate & build ALL Trace/Span objects in memory BEFORE writing to SQLite.
    prepared: list[tuple[Trace, list[Span]]] = []
    for otlp_tid, (service_name, raw_spans) in grouped.items():
        tr = Trace(
            agent_name=service_name,
            version_tag="otlp",
            input_summary=f"OTLP trace {otlp_tid[:12]}",
            tags=["otlp", "ingested"],
            metadata={"otlp_trace_id": otlp_tid},
        )

        id_map: dict[str, str] = {}
        for idx, rs in enumerate(raw_spans):
            otel_sid = str(rs.get("spanId") or f"span_{idx}")
            scoped = hashlib.sha256(f"{tr.id}:{otel_sid}".encode("utf-8")).hexdigest()[:12]
            id_map[otel_sid] = f"sp_{scoped}"

        raw_spans_sorted = sorted(raw_spans, key=lambda r: _parse_int(r.get("startTimeUnixNano"), "startTimeUnixNano"))
        has_err = False
        new_spans: list[Span] = []
        for idx, rs in enumerate(raw_spans_sorted):
            attrs_list = rs.get("attributes")
            if attrs_list is not None and not isinstance(attrs_list, list):
                raise ValueError("Span 'attributes' must be a list")
            attrs = _attrs_to_dict(attrs_list)
            name = str(rs.get("name") or "span")
            st_ns = _parse_int(rs.get("startTimeUnixNano"), "startTimeUnixNano")
            en_ns = _parse_int(rs.get("endTimeUnixNano") if rs.get("endTimeUnixNano") is not None else st_ns, "endTimeUnixNano")
            latency_ms = round(max(0, en_ns - st_ns) / 1_000_000.0, 2)
            status_obj = rs.get("status") or {}
            if not isinstance(status_obj, dict):
                raise ValueError("Span 'status' must be an object")
            is_err = status_obj.get("code") in (2, "STATUS_CODE_ERROR", "ERROR")
            if is_err:
                has_err = True

            otel_sid = str(rs.get("spanId") or f"span_{idx}")
            otel_pid = rs.get("parentSpanId")
            parent_id = id_map.get(str(otel_pid)) if otel_pid else None
            clean_attrs = scrub_data(attrs)
            sp = Span(
                id=id_map[otel_sid],
                trace_id=tr.id,
                parent_span_id=parent_id,
                seq=idx,
                span_type=_infer_span_type(name, attrs),
                name=name,
                args_hash=canonical_hash(name, attrs),
                input_data=clean_attrs,
                output_data=scrub_data({"events": rs.get("events")}) if rs.get("events") else None,
                error=str(status_obj.get("message") or "OTLP error") if is_err else None,
                status="error" if is_err else "ok",
                latency_ms=latency_ms,
                tokens_in=_parse_int(attrs.get("gen_ai.usage.input_tokens"), "gen_ai.usage.input_tokens"),
                tokens_out=_parse_int(attrs.get("gen_ai.usage.output_tokens"), "gen_ai.usage.output_tokens"),
                model=str(attrs["gen_ai.request.model"]) if "gen_ai.request.model" in attrs else None,
                metadata={"otlp_span_id": otel_sid},
                ended_at=utc_now(),
            )
            new_spans.append(sp)

        tr.status = "error" if has_err else "ok"
        tr.final_output = {"otlp_spans_ingested": len(new_spans)}
        tr.ended_at = utc_now()
        prepared.append((tr, new_spans))

    return [store.save_trace_atomic(tr, spans) for tr, spans in prepared]


def export_otlp_json(detail: TraceDetail) -> dict[str, Any]:
    """Export an AgentReplay trace to standard OTLP/JSON (`ExportTraceServiceRequest`)."""
    base_ns = int(time.time() * 1_000_000_000)
    otlp_tid = detail.trace.id.replace("tr_", "").ljust(32, "0")[:32]
    cursor_ns = base_ns
    spans_out: list[dict[str, Any]] = []

    for sp in detail.spans:
        dur_ns = int(max(sp.latency_ms, 0.1) * 1_000_000)
        start_ns = cursor_ns
        end_ns = cursor_ns + dur_ns
        cursor_ns = end_ns
        attrs = [
            {"key": "agentreplay.span_type", "value": {"stringValue": sp.span_type}},
            {"key": "agentreplay.args_hash", "value": {"stringValue": sp.args_hash}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": str(sp.tokens_in)}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": str(sp.tokens_out)}},
        ]
        if sp.model:
            attrs.append({"key": "gen_ai.request.model", "value": {"stringValue": sp.model}})
        if sp.chaos_applied:
            attrs.append({"key": "agentreplay.chaos", "value": {"stringValue": ",".join(sp.chaos_applied)}})
        if sp.replayed_from_span_id:
            attrs.append({"key": "agentreplay.replayed", "value": {"boolValue": True}})

        spans_out.append(
            {
                "traceId": otlp_tid,
                "spanId": sp.id.replace("sp_", "").ljust(16, "0")[:16],
                "parentSpanId": sp.parent_span_id.replace("sp_", "").ljust(16, "0")[:16] if sp.parent_span_id else "",
                "name": sp.name,
                "kind": 1,
                "startTimeUnixNano": str(start_ns),
                "endTimeUnixNano": str(end_ns),
                "attributes": attrs,
                "status": {"code": 2 if sp.status == "error" else 1, "message": sp.error or ""},
            }
        )

    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": detail.trace.agent_name}},
                        {"key": "service.version", "value": {"stringValue": detail.trace.version_tag}},
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "agent-replay", "version": __version__},
                        "spans": spans_out,
                    }
                ],
            }
        ]
    }
