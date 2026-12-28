"""Optional FastAPI-backed experimental HTTP reverse proxy (requires `[server]` extra)."""
from __future__ import annotations

import base64
import json
import os
import time
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response

from .api import SecurityGuardMiddleware
from .chaos import ChaosInjector
from .models import ChaosRule, Span, Trace, utc_now
from .scrubber import canonical_hash, scrub_data, scrub_text
from .store import TraceStore

_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "content-encoding",
    }
)


def build_http_proxy_app(
    target_base_url: str,
    store: TraceStore,
    *,
    agent_name: str = "http_proxy_agent",
    chaos_rules: list[ChaosRule] | None = None,
) -> FastAPI:
    proxy_app = FastAPI(title="AgentReplay HTTP Proxy (Experimental)")
    proxy_app.add_middleware(SecurityGuardMiddleware, exempt_paths=set())

    injector = ChaosInjector(chaos_rules or []) if chaos_rules else None
    trace = Trace(
        agent_name=agent_name,
        version_tag="http-proxy",
        input_summary=f"HTTP proxy -> {target_base_url}",
        tags=["http-proxy", *(["chaos"] if chaos_rules else [])],
    )
    store.save_trace(trace)
    seq_counter = {"n": 0}
    has_error_state = {"any": False}

    @proxy_app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
    async def forward(full_path: str, request: Request) -> Response:
        body_bytes = await request.body()
        try:
            req_hash_body: Any = json.loads(body_bytes.decode("utf-8")) if body_bytes else None
            req_preview = req_hash_body
        except Exception:
            req_hash_body = {"raw_b64": base64.b64encode(body_bytes).decode("ascii")}
            req_preview = {"raw_len": len(body_bytes), "non_json": True}

        seq = seq_counter["n"]
        seq_counter["n"] += 1
        span_name = f"{request.method} /{full_path}"
        is_llm = any(tok in full_path.lower() for tok in ("interactions", "generatecontent", "chat/completions", "messages"))
        span_type = "llm" if is_llm else "tool"
        raw_input = {"headers": dict(request.headers), "body": req_hash_body, "query": request.url.query}
        args_hash = canonical_hash(span_name, raw_input)
        clean_input = scrub_data({"headers": dict(request.headers), "body": req_preview, "query": request.url.query})

        sp = Span(
            trace_id=trace.id,
            seq=seq,
            span_type=span_type,  # type: ignore[arg-type]
            name=span_name,
            args_hash=args_hash,
            input_data=clean_input,
            model=req_preview.get("model") if isinstance(req_preview, dict) else None,
        )
        t0 = time.perf_counter()

        pending_post_rules: list[ChaosRule] = []
        if injector:
            matched = injector.next_match(span_name, span_type)  # type: ignore[arg-type]
            for rule in matched:
                if rule.fault in ("http_500", "timeout"):
                    ms = float(rule.params.get("timeout_ms", 1200)) if rule.fault == "timeout" else 0.0
                    err_msg = rule.params.get("message", f"Chaos {rule.fault} on {span_name}")
                    sp.chaos_applied = [rule.fault]
                    sp.error = scrub_text(err_msg)
                    sp.status = "error"
                    sp.latency_ms = round(ms + (time.perf_counter() - t0) * 1000.0, 2)
                    sp.ended_at = utc_now()
                    has_error_state["any"] = True
                    store.save_span(sp)
                    store.finalize_trace_rollups(trace.id, "error", {"error": sp.error}, utc_now())
                    return Response(content=json.dumps({"error": err_msg}), status_code=500, media_type="application/json")
                pending_post_rules.append(rule.model_copy(update={"occurrence": None, "probability": 1.0}))

        strip_headers = {"host", "content-length"} | _HOP_BY_HOP_HEADERS
        if os.environ.get("AGENT_REPLAY_API_TOKEN", "").strip():
            strip_headers.update({"authorization", "x-api-key"})
        fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in strip_headers}
        url = f"{target_base_url.rstrip('/')}/{full_path}"
        if request.url.query:
            url += f"?{request.url.query}"

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                upstream = await client.request(request.method, url, headers=fwd_headers, content=body_bytes)
        except Exception as exc:
            sp.error = scrub_text(f"{type(exc).__name__}: {exc}")
            sp.status = "error"
            sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            sp.ended_at = utc_now()
            has_error_state["any"] = True
            store.save_span(sp)
            store.finalize_trace_rollups(trace.id, "error", {"error": sp.error}, utc_now())
            return Response(content=json.dumps({"error": sp.error}), status_code=502, media_type="application/json")

        resp_content = upstream.content
        status_code = upstream.status_code
        resp_headers = [(k, v) for k, v in upstream.headers.multi_items() if k.lower() not in _HOP_BY_HOP_HEADERS]
        try:
            resp_json: Any = upstream.json()
        except Exception:
            resp_json = upstream.text[:4000]

        if pending_post_rules:
            c_out = ChaosInjector(pending_post_rules).apply(span_name, span_type, resp_json)  # type: ignore[arg-type]
            sp.chaos_applied = c_out.faults_applied
            if c_out.raise_error:
                sp.error = scrub_text(c_out.raise_error)
                sp.status = "error"
                sp.latency_ms = round(c_out.extra_latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
                sp.ended_at = utc_now()
                has_error_state["any"] = True
                store.save_span(sp)
                store.finalize_trace_rollups(trace.id, "error", {"error": sp.error}, utc_now())
                return Response(content=json.dumps({"error": c_out.raise_error}), status_code=500, media_type="application/json")
            if c_out.has_override:
                resp_json = c_out.override_output
                resp_content = resp_json.encode("utf-8") if isinstance(resp_json, str) else json.dumps(resp_json).encode("utf-8")

        if isinstance(resp_json, dict):
            usage = resp_json.get("usageMetadata") or resp_json.get("usage") or {}
            if isinstance(usage, dict):
                try:
                    sp.tokens_in = int(
                        usage.get("promptTokenCount") or usage.get("input_tokens") or usage.get("prompt_tokens") or 0
                    )
                except (TypeError, ValueError):
                    sp.tokens_in = 0
                try:
                    sp.tokens_out = int(
                        usage.get("candidatesTokenCount") or usage.get("output_tokens") or usage.get("completion_tokens") or 0
                    )
                except (TypeError, ValueError):
                    sp.tokens_out = 0

        sp.output_data = scrub_data(resp_json)
        sp.status = "error" if status_code >= 400 else "ok"
        if status_code >= 400:
            sp.error = f"HTTP {status_code}"
            has_error_state["any"] = True
        sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        sp.ended_at = utc_now()
        store.save_span(sp)
        store.finalize_trace_rollups(trace.id, "error" if has_error_state["any"] else "ok", sp.output_data, utc_now())

        resp = Response(content=resp_content, status_code=status_code)
        for k, v in resp_headers:
            resp.headers.append(k, v)
        return resp

    return proxy_app
