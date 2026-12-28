"""Transparent MCP stdio proxy & experimental HTTP reverse proxy.

MCP stdio proxy intercepts JSON-RPC 2.0 `tools/call`, `resources/read`, and `prompts/get`
between any MCP client and any stdio MCP server — recording scrubbed spans, serving strict
cassettes (returning JSON-RPC error `-32001` on miss without spawning/forwarding upstream),
or injecting chaos faults directly on the wire.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shlex
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import yaml
from fastapi import FastAPI, Request, Response

from .api import SecurityGuardMiddleware
from .chaos import ChaosInjector
from .exceptions import ReplayMissError
from .models import ChaosRule, ReplayMode, Span, Trace, utc_now
from .scrubber import canonical_hash, scrub_data, scrub_text
from .store import TraceStore
from .tracer import ReplayContext

INTERCEPTED_MCP_METHODS = {"tools/call", "resources/read", "prompts/get"}


def load_chaos_yaml(path: str | Path | None) -> list[ChaosRule]:
    if not path:
        return []
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not raw:
        return []
    items = raw.get("rules", raw) if isinstance(raw, dict) else raw
    return [ChaosRule.model_validate(item) for item in items]


def _extract_mcp_span_name(method: str, params: dict[str, Any]) -> str:
    if method == "tools/call":
        return str(params.get("name", "mcp_tool"))
    if method == "resources/read":
        return f"resource:{scrub_text(str(params.get('uri', 'unknown')))}"
    if method == "prompts/get":
        return f"prompt:{params.get('name', 'unknown')}"
    return method


class MCPProxySession:
    """Testable JSON-RPC 2.0 interceptor backing the stdio MCP proxy."""

    def __init__(
        self,
        store: TraceStore,
        *,
        server_name: str = "mcp_server",
        replay_trace_id: str | None = None,
        replay_mode: ReplayMode = "strict_hash",
        allow_live_fallback: bool = False,
        chaos_rules: list[ChaosRule] | None = None,
        version_tag: str = "mcp-proxy",
        seed: int = 42,
    ) -> None:
        self.store = store
        self.server_name = server_name
        self.replay_mode = replay_mode
        self.allow_live_fallback = allow_live_fallback
        self.seq = 0
        self.pending: dict[Any, tuple[Span, float, str]] = {}
        self.chaos = ChaosInjector(chaos_rules or [], seed=seed) if chaos_rules else None

        fixtures: list[Span] = []
        tags = ["mcp-proxy"]
        if replay_trace_id is not None:
            detail = store.get_trace_detail(replay_trace_id)
            if not detail:
                raise KeyError(f"Replay trace not found: {replay_trace_id}")
            fixtures = detail.spans
            tags.append("replay")
        if chaos_rules:
            tags.append("chaos")

        # Keep ReplayContext active even when a recorded trace has 0 spans (never silently forward live!).
        self.replay = (
            ReplayContext(
                fixtures=fixtures,
                mode=replay_mode,
                allow_live_fallback=allow_live_fallback,
                chaos=self.chaos,
            )
            if replay_trace_id is not None
            else None
        )
        self.trace = Trace(
            agent_name=server_name,
            version_tag=version_tag,
            parent_trace_id=replay_trace_id,
            input_summary=f"MCP stdio proxy session ({server_name})",
            tags=tags,
            metadata={"transport": "stdio", "replay_from": replay_trace_id, "replay_mode": replay_mode},
        )
        self.store.save_trace(self.trace)

    def handle_client_message(self, msg: Any) -> tuple[Any | None, Any | None]:
        """Process one JSON-RPC message or batch array from client.

        Returns `(forward_to_server, immediate_reply_to_client)`.
        """
        if isinstance(msg, list):
            fwd_batch: list[Any] = []
            reply_batch: list[Any] = []
            for item in msg:
                fwd_item, rep_item = self.handle_client_message(item)
                if fwd_item is not None:
                    fwd_batch.append(fwd_item)
                if rep_item is not None:
                    reply_batch.append(rep_item)
            return (fwd_batch or None), (reply_batch or None)

        if not isinstance(msg, dict):
            return msg, None

        method = msg.get("method")
        msg_id = msg.get("id")
        if method not in INTERCEPTED_MCP_METHODS or msg_id is None:
            return msg, None

        raw_params = msg.get("params")
        if raw_params is None:
            params: dict[str, Any] = {}
        elif isinstance(raw_params, dict):
            params = raw_params
        else:
            return None, {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Invalid params: expected JSON object"},
            }

        name = _extract_mcp_span_name(str(method), params)
        args_hash = canonical_hash(name, params)
        clean_input = scrub_data(params)
        seq = self.seq
        self.seq += 1

        sp = Span(
            trace_id=self.trace.id,
            seq=seq,
            span_type="mcp",
            name=name,
            args_hash=args_hash,
            input_data=clean_input,
            metadata={"jsonrpc_method": method, "server": self.server_name},
        )
        t0 = time.perf_counter()

        if self.replay is not None:
            try:
                match_status, replayed = self.replay.resolve(seq, name, args_hash, "mcp")
            except ReplayMissError as exc:
                sp.error = str(exc)
                sp.status = "error"
                sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                sp.ended_at = utc_now()
                self.store.save_span(sp)
                return None, {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32001, "message": str(exc)},
                }

            if match_status == "replay" and replayed is not None:
                if replayed.metadata.get("redacted_output"):
                    err_text = (
                        f"Cannot faithfully replay MCP span '{name}': recorded output contained redacted secrets."
                    )
                    sp.error = err_text
                    sp.status = "error"
                    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    sp.ended_at = utc_now()
                    self.store.save_span(sp)
                    return None, {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32001, "message": err_text}}

                output = replayed.output_data
                err_text = replayed.error
                chaos_applied: list[str] = []
                extra_ms = 0.0
                if self.chaos and err_text is None:
                    c_out = self.chaos.apply(name, "mcp", output)
                    chaos_applied = c_out.faults_applied
                    extra_ms = c_out.extra_latency_ms
                    if c_out.raise_error:
                        err_text = c_out.raise_error
                        output = None
                    elif c_out.has_override:
                        output = c_out.override_output

                sp.replayed_from_span_id = replayed.id
                sp.chaos_applied = chaos_applied
                sp.output_data = scrub_data(output) if output is not None else None
                sp.error = err_text
                sp.status = "error" if err_text else "ok"
                sp.latency_ms = round(extra_ms + (time.perf_counter() - t0) * 1000.0, 2)
                sp.ended_at = utc_now()
                self.store.save_span(sp)

                if err_text:
                    return None, {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": err_text}}
                return None, {"jsonrpc": "2.0", "id": msg_id, "result": output}
            if match_status == "fallback":
                sp.metadata["replay_fallback"] = True

        if self.chaos:
            matched = self.chaos.next_match(name, "mcp")
            for rule in matched:
                if rule.fault in ("http_500", "timeout"):
                    ms = float(rule.params.get("timeout_ms", 1200)) if rule.fault == "timeout" else 0.0
                    err_msg = rule.params.get("message", f"Chaos {rule.fault} on MCP tool {name}")
                    sp.chaos_applied = [rule.fault]
                    sp.error = err_msg
                    sp.status = "error"
                    sp.latency_ms = round(ms + (time.perf_counter() - t0) * 1000.0, 2)
                    sp.ended_at = utc_now()
                    self.store.save_span(sp)
                    return None, {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": err_msg}}
            if matched:
                sp.metadata["_pending_chaos"] = [
                    r.model_copy(update={"occurrence": None, "probability": 1.0}).model_dump()
                    for r in matched
                ]

        self.store.save_span(sp)
        self.pending[msg_id] = (sp, t0, method)
        return msg, None

    def handle_server_message(self, msg: Any) -> Any:
        """Process one JSON-RPC response or batch array from upstream MCP server."""
        if isinstance(msg, list):
            return [self.handle_server_message(item) for item in msg]
        if not isinstance(msg, dict):
            return msg

        msg_id = msg.get("id")
        if msg_id not in self.pending:
            return msg

        sp, t0, _ = self.pending.pop(msg_id)
        out_msg = dict(msg)
        pending_rules_raw = sp.metadata.pop("_pending_chaos", None)

        if "error" in msg and msg["error"] is not None:
            sp.error = json.dumps(msg["error"], ensure_ascii=False)
            sp.status = "error"
        else:
            result = msg.get("result")
            if pending_rules_raw:
                rules = [ChaosRule.model_validate(r) for r in pending_rules_raw]
                post_inj = ChaosInjector(rules)
                c_out = post_inj.apply(sp.name, "mcp", result)
                sp.chaos_applied = c_out.faults_applied
                if c_out.raise_error:
                    sp.error = c_out.raise_error
                    sp.status = "error"
                    out_msg = {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": c_out.raise_error}}
                elif c_out.has_override:
                    result = c_out.override_output
                    out_msg["result"] = result
                    sp.status = "ok"
                else:
                    sp.status = "ok"
            else:
                sp.status = "ok"
            cleaned_res = scrub_data(result) if sp.error is None else None
            if sp.error is None and result is not None and cleaned_res != result:
                sp.metadata["redacted_output"] = True
            sp.output_data = cleaned_res

        sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        sp.ended_at = utc_now()
        self.store.save_span(sp)
        return out_msg

    def finalize(self) -> Trace:
        spans = self.store.get_spans(self.trace.id)
        has_err = any(s.status == "error" for s in spans)
        final_out = {
            "mcp_calls": len(spans),
            "errors": sum(1 for s in spans if s.status == "error"),
            "replayed": sum(1 for s in spans if s.replayed_from_span_id),
        }
        saved = self.store.finalize_trace_rollups(
            self.trace.id,
            "error" if has_err else "ok",
            final_out,
            utc_now(),
        )
        assert saved is not None
        return saved


async def run_mcp_stdio_proxy(
    command: str,
    store: TraceStore,
    *,
    server_name: str = "mcp_server",
    replay_trace_id: str | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    replay_mode: ReplayMode = "strict_hash",
    allow_live_fallback: bool = False,
) -> Trace:
    """Spawn an MCP stdio server (skipped in strict offline replay) and proxy JSON-RPC lines."""
    session = MCPProxySession(
        store,
        server_name=server_name,
        replay_trace_id=replay_trace_id,
        replay_mode=replay_mode,
        allow_live_fallback=allow_live_fallback,
        chaos_rules=chaos_rules,
    )
    stdout_lock = asyncio.Lock()
    loop = asyncio.get_running_loop()

    async def write_client(payload: Any) -> None:
        async with stdout_lock:
            sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    # In strict replay with no live fallback, never even spawn the upstream server!
    if replay_trace_id is not None and not allow_live_fallback:
        try:
            while True:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                except json.JSONDecodeError:
                    await write_client({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                    continue
                _fwd, immediate = session.handle_client_message(msg)
                if immediate is not None:
                    await write_client(immediate)
        finally:
            saved = session.finalize()
            print(f"[agentreplay] mcp-proxy strict-replay trace saved: {saved.id} ({saved.span_count} spans)", file=sys.stderr)
        return saved

    argv = shlex.split(command)
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=sys.stderr,
    )
    assert proc.stdin is not None and proc.stdout is not None
    # Track partial replies for mixed cached+forwarded JSON-RPC batches to preserve single-array framing.
    batch_merges: dict[tuple[Any, ...], list[Any]] = {}

    async def pump_client_to_server() -> None:
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            try:
                msg = json.loads(stripped)
            except json.JSONDecodeError:
                proc.stdin.write((stripped + "\n").encode("utf-8"))
                await proc.stdin.drain()
                continue
            fwd, immediate = session.handle_client_message(msg)
            if isinstance(msg, list) and fwd and immediate:
                key = tuple(item.get("id") for item in fwd if isinstance(item, dict))
                batch_merges[key] = list(immediate)
                proc.stdin.write((json.dumps(fwd, ensure_ascii=False) + "\n").encode("utf-8"))
                await proc.stdin.drain()
                continue
            if immediate is not None:
                await write_client(immediate)
            if fwd is not None:
                proc.stdin.write((json.dumps(fwd, ensure_ascii=False) + "\n").encode("utf-8"))
                await proc.stdin.drain()
        if proc.stdin and not proc.stdin.is_closing():
            proc.stdin.close()

    async def pump_server_to_client() -> None:
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
                msg = session.handle_server_message(msg)
                if isinstance(msg, list):
                    key = tuple(item.get("id") for item in msg if isinstance(item, dict))
                    cached = batch_merges.pop(key, None)
                    if cached:
                        msg = cached + msg
                await write_client(msg)
            except json.JSONDecodeError:
                async with stdout_lock:
                    sys.stdout.write(text + "\n")
                    sys.stdout.flush()

    try:
        await asyncio.gather(pump_client_to_server(), pump_server_to_client())
        await proc.wait()
    finally:
        if proc.returncode is None:
            proc.terminate()
        saved = session.finalize()
        print(f"[agentreplay] mcp-proxy trace saved: {saved.id} ({saved.span_count} spans)", file=sys.stderr)
    return saved


_HOP_BY_HOP_HEADERS = frozenset(
    {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "content-length", "content-encoding"}
)


def create_http_proxy_app(
    target_base_url: str,
    store: TraceStore,
    *,
    agent_name: str = "http_proxy_agent",
    chaos_rules: list[ChaosRule] | None = None,
) -> FastAPI:
    """Experimental FastAPI reverse proxy logging traffic as scrubbed spans.

    Does NOT forward proxy auth headers (`Authorization`, `X-API-Key`) to upstream,
    and executes hard chaos faults (`http_500`, `timeout`) BEFORE calling upstream.
    """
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

        # Check hard chaos faults BEFORE sending any request to upstream!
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

        # Strip hop-by-hop headers; strip proxy auth headers only when proxy auth token is enabled.
        strip_headers = {"host", "content-length"}
        if os.environ.get("AGENT_REPLAY_API_TOKEN", "").strip():
            strip_headers.update({"authorization", "x-api-key"})
        fwd_headers = {
            k: v for k, v in request.headers.items() if k.lower() not in strip_headers
        }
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
        resp_headers = [
            (k, v) for k, v in upstream.headers.multi_items() if k.lower() not in _HOP_BY_HOP_HEADERS
        ]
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
                if isinstance(resp_json, str):
                    resp_content = resp_json.encode("utf-8")
                else:
                    resp_content = json.dumps(resp_json).encode("utf-8")

        if isinstance(resp_json, dict):
            usage = resp_json.get("usageMetadata") or resp_json.get("usage") or {}
            if isinstance(usage, dict):
                sp.tokens_in = int(
                    usage.get("promptTokenCount") or usage.get("input_tokens") or usage.get("prompt_tokens") or 0
                )
                sp.tokens_out = int(
                    usage.get("candidatesTokenCount") or usage.get("output_tokens") or usage.get("completion_tokens") or 0
                )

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
