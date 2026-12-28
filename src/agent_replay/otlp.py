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


def _decode_otlp_value(val_obj: Any, _depth: int = 0) -> Any:
    if _depth > 32:
        raise ValueError("OTLP value nesting depth exceeded")
    if not isinstance(val_obj, dict):
        return val_obj
    if "stringValue" in val_obj:
        return val_obj["stringValue"]
    if "intValue" in val_obj:
        return _parse_int(val_obj["intValue"], "intValue")
    if "doubleValue" in val_obj:
        return float(val_obj["doubleValue"])
    if "boolValue" in val_obj:
        return bool(val_obj["boolValue"])
    if "kvlistValue" in val_obj:
        kv = val_obj["kvlistValue"]
        if isinstance(kv, dict) and isinstance(kv.get("values"), list):
            return _attrs_to_dict(kv["values"], _depth + 1)
    if "arrayValue" in val_obj:
        arr = val_obj["arrayValue"]
        if isinstance(arr, dict) and isinstance(arr.get("values"), list):
            return [_decode_otlp_value(item, _depth + 1) for item in arr["values"]]
    return val_obj


def _attrs_to_dict(attrs: Any, _depth: int = 0) -> dict[str, Any]:
    if _depth > 32:
        raise ValueError("OTLP attribute nesting depth exceeded")
    if attrs is None:
        return {}
    if not isinstance(attrs, list):
        raise ValueError("'attributes' must be a list")
    out: dict[str, Any] = {}
    for item in attrs:
        if not isinstance(item, dict):
            raise ValueError("Each attribute entry must be an object")
        key = item.get("key")
        if not key:
            continue
        out[str(key)] = _decode_otlp_value(item.get("value") or {}, _depth + 1)
    return out


def _scrub_otlp_events(raw_events: Any) -> Any:
    if not isinstance(raw_events, list):
        return scrub_data(raw_events)
    cleaned: list[Any] = []
    for ev in raw_events:
        if not isinstance(ev, dict):
            cleaned.append(scrub_data(ev))
            continue
        ev_copy = {k: v for k, v in ev.items() if k != "attributes"}
        if "attributes" in ev:
            ev_copy["attributes"] = _attrs_to_dict(ev["attributes"])
        cleaned.append(scrub_data(ev_copy))
    return cleaned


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

    # Validate & build ALL Trace/Span objects in memory BEFORE writing in ONE atomic transaction.
    prepared: list[tuple[Trace, list[Span]]] = []
    for otlp_tid, (service_name, raw_spans) in grouped.items():
        tr = Trace(
            agent_name=service_name,
            version_tag="otlp",
            input_summary=f"OTLP trace {otlp_tid[:12]}",
            tags=["otlp", "ingested"],
            metadata={"otlp_trace_id": otlp_tid},
        )

        # Assign deterministic otel_sid BEFORE sorting so missing spanId + out-of-order timestamps never break id_map.
        paired: list[tuple[int, str, dict[str, Any]]] = []
        id_map: dict[str, str] = {}
        for idx, rs in enumerate(raw_spans):
            raw_sid = rs.get("spanId")
            otel_sid = str(raw_sid) if raw_sid not in (None, "") else f"span_{idx}"
            if otel_sid in id_map:
                raise ValueError(f"Duplicate spanId '{otel_sid}' in OTLP trace '{otlp_tid}'")
            scoped = hashlib.sha256(f"{tr.id}:{otel_sid}".encode("utf-8")).hexdigest()[:12]
            id_map[otel_sid] = f"sp_{scoped}"
            st_ns = _parse_int(rs.get("startTimeUnixNano"), "startTimeUnixNano")
            paired.append((st_ns, otel_sid, rs))

        paired.sort(key=lambda item: item[0])
        has_err = False
        new_spans: list[Span] = []
        for seq_idx, (st_ns, otel_sid, rs) in enumerate(paired):
            attrs = _attrs_to_dict(rs.get("attributes"))
            name = str(rs.get("name") or "span")
            en_ns = _parse_int(rs.get("endTimeUnixNano") if rs.get("endTimeUnixNano") is not None else st_ns, "endTimeUnixNano")
            delta_ns = max(0, en_ns - st_ns)
            if delta_ns > 10**20:
                raise ValueError(f"Timestamp duration out of range in span '{otel_sid}'")
            latency_ms = round(delta_ns / 1_000_000.0, 2)
            status_obj = rs.get("status") or {}
            if not isinstance(status_obj, dict):
                raise ValueError("Span 'status' must be an object")
            is_err = status_obj.get("code") in (2, "STATUS_CODE_ERROR", "ERROR")
            if is_err:
                has_err = True

            otel_pid = rs.get("parentSpanId")
            parent_id = id_map.get(str(otel_pid)) if otel_pid else None
            clean_attrs = scrub_data(attrs)
            sp = Span(
                id=id_map[otel_sid],
                trace_id=tr.id,
                parent_span_id=parent_id,
                seq=seq_idx,
                span_type=_infer_span_type(name, attrs),
                name=name,
                args_hash=canonical_hash(name, attrs),
                input_data=clean_attrs,
                output_data={"events": _scrub_otlp_events(rs.get("events"))} if rs.get("events") else None,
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

    return store.save_traces_atomic(prepared)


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
