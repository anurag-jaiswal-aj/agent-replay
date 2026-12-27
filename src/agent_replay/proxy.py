"""Transparent MCP stdio proxy & HTTP reverse proxy for zero-code-change agent recording.

MCP stdio proxy intercepts JSON-RPC 2.0 `tools/call`, `resources/read`, and `prompts/get`
between any MCP client (Cursor, Claude Desktop, Antigravity, LangGraph, custom scripts)
and any stdio MCP server — recording scrubbed spans, serving frozen cassettes, or
injecting chaos faults directly on the wire.
"""
from __future__ import annotations

import asyncio
import json
import shlex
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import yaml

from .chaos import ChaosInjector
from .models import ChaosRule, ReplayMode, Span, Trace, utc_now
from .scrubber import canonical_hash, scrub_data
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
        return f"resource:{params.get('uri', 'unknown')}"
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
        replay_mode: ReplayMode = "hybrid",
        chaos_rules: list[ChaosRule] | None = None,
        version_tag: str = "mcp-proxy",
        seed: int = 42,
    ) -> None:
        self.store = store
        self.server_name = server_name
        self.replay_mode = replay_mode
        self.seq = 0
        self.pending: dict[Any, tuple[Span, float, str]] = {}
        self.chaos = ChaosInjector(chaos_rules or [], seed=seed) if chaos_rules else None

        fixtures: list[Span] = []
        tags = ["mcp-proxy"]
        if replay_trace_id:
            detail = store.get_trace_detail(replay_trace_id)
            if not detail:
                raise KeyError(f"Replay trace not found: {replay_trace_id}")
            fixtures = detail.spans
            tags.append("replay")
        if chaos_rules:
            tags.append("chaos")

        self.replay = ReplayContext(fixtures=fixtures, mode=replay_mode, chaos=self.chaos) if fixtures else None
        self.trace = Trace(
            agent_name=server_name,
            version_tag=version_tag,
            parent_trace_id=replay_trace_id,
            input_summary=f"MCP stdio proxy session ({server_name})",
            tags=tags,
            metadata={"transport": "stdio", "replay_from": replay_trace_id},
        )
        self.store.save_trace(self.trace)

    def handle_client_message(self, msg: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Process one JSON-RPC message from client.

        Returns `(forward_to_server, immediate_reply_to_client)`.
        When a cassette hit or hard chaos fault triggers, `forward_to_server` is None and
        `immediate_reply_to_client` is sent straight back without calling the real server.
        """
        method = msg.get("method")
        msg_id = msg.get("id")
        if method not in INTERCEPTED_MCP_METHODS or msg_id is None:
            return msg, None

        params = msg.get("params") or {}
        name = _extract_mcp_span_name(str(method), params)
        clean_input = scrub_data(params)
        args_hash = canonical_hash(name, clean_input)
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

        # Check cassette replay first.
        replayed = self.replay.match(seq, name, args_hash, "mcp") if self.replay else None
        if replayed is not None:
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
                return None, {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32000, "message": err_text},
                }
            return None, {"jsonrpc": "2.0", "id": msg_id, "result": output}

        # No replay hit: check hard chaos fault BEFORE forwarding to upstream server.
        if self.chaos:
            # Peek only for hard failures (http_500/timeout) by matching once.
            matched = self.chaos.next_match(name, "mcp")
            for rule in matched:
                if rule.fault in ("http_500", "timeout"):
                    ms = float(rule.params.get("timeout_ms", 1200)) if rule.fault == "timeout" else 0.0
                    err_msg = rule.params.get(
                        "message",
                        f"Chaos {rule.fault} on MCP tool {name}",
                    )
                    sp.chaos_applied = [rule.fault]
                    sp.error = err_msg
                    sp.status = "error"
                    sp.latency_ms = round(ms + (time.perf_counter() - t0) * 1000.0, 2)
                    sp.ended_at = utc_now()
                    self.store.save_span(sp)
                    return None, {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32000, "message": err_msg},
                    }
            # Store matched post-response mutation rules with occurrence cleared
            # because occurrence matching already happened on the request side.
            if matched:
                sp.metadata["_pending_chaos"] = [
                    r.model_copy(update={"occurrence": None, "probability": 1.0}).model_dump()
                    for r in matched
                ]

        self.store.save_span(sp)
        self.pending[msg_id] = (sp, t0, method)
        return msg, None

    def handle_server_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Process one JSON-RPC response from upstream MCP server."""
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
                    out_msg = {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32000, "message": c_out.raise_error},
                    }
                elif c_out.has_override:
                    result = c_out.override_output
                    out_msg["result"] = result
                    sp.status = "ok"
                else:
                    sp.status = "ok"
            else:
                sp.status = "ok"
            sp.output_data = scrub_data(result) if sp.error is None else None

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
    replay_mode: ReplayMode = "hybrid",
) -> Trace:
    """Spawn an MCP stdio server and transparently proxy JSON-RPC lines via stdin/stdout."""
    argv = shlex.split(command)
    session = MCPProxySession(
        store,
        server_name=server_name,
        replay_trace_id=replay_trace_id,
        replay_mode=replay_mode,
        chaos_rules=chaos_rules,
    )
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=sys.stderr,
    )
    assert proc.stdin is not None and proc.stdout is not None

    stdout_lock = asyncio.Lock()

    async def write_client(payload: dict[str, Any]) -> None:
        async with stdout_lock:
            sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    loop = asyncio.get_running_loop()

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
            if immediate is not None:
                await write_client(immediate)
            elif fwd is not None:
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


def create_http_proxy_app(
    target_base_url: str,
    store: TraceStore,
    *,
    agent_name: str = "http_proxy_agent",
    chaos_rules: list[ChaosRule] | None = None,
) -> Any:
    """Create a FastAPI reverse proxy that logs HTTP LLM/tool traffic as scrubbed spans."""
    from fastapi import FastAPI, Request, Response

    proxy_app = FastAPI(title="AgentReplay HTTP Proxy")
    injector = ChaosInjector(chaos_rules or []) if chaos_rules else None
    trace = Trace(
        agent_name=agent_name,
        version_tag="http-proxy",
        input_summary=f"HTTP proxy -> {target_base_url}",
        tags=["http-proxy", *(["chaos"] if chaos_rules else [])],
    )
    store.save_trace(trace)
    seq_counter = {"n": 0}

    @proxy_app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def forward(full_path: str, request: Request) -> Response:
        body_bytes = await request.body()
        try:
            req_json = json.loads(body_bytes.decode("utf-8")) if body_bytes else None
        except Exception:
            req_json = {"raw_len": len(body_bytes)}

        seq = seq_counter["n"]
        seq_counter["n"] += 1
        span_name = f"{request.method} /{full_path}"
        is_llm = any(tok in full_path.lower() for tok in ("interactions", "generatecontent", "chat/completions", "messages"))
        span_type = "llm" if is_llm else "tool"
        clean_headers = scrub_data(dict(request.headers))
        clean_input = scrub_data({"headers": clean_headers, "body": req_json})

        sp = Span(
            trace_id=trace.id,
            seq=seq,
            span_type=span_type,  # type: ignore[arg-type]
            name=span_name,
            args_hash=canonical_hash(span_name, clean_input),
            input_data=clean_input,
            model=req_json.get("model") if isinstance(req_json, dict) else None,
        )
        t0 = time.perf_counter()

        # Pass through safe headers only.
        fwd_headers = {
            k: v for k, v in request.headers.items() if k.lower() not in ("host", "content-length")
        }
        url = f"{target_base_url.rstrip('/')}/{full_path}"
        if request.url.query:
            url += f"?{request.url.query}"

        async with httpx.AsyncClient(timeout=60.0) as client:
            upstream = await client.request(
                request.method,
                url,
                headers=fwd_headers,
                content=body_bytes,
            )

        resp_content = upstream.content
        status_code = upstream.status_code
        try:
            resp_json: Any = upstream.json()
        except Exception:
            resp_json = upstream.text[:4000]

        if injector:
            c_out = injector.apply(span_name, span_type, resp_json)  # type: ignore[arg-type]
            sp.chaos_applied = c_out.faults_applied
            if c_out.raise_error:
                sp.error = c_out.raise_error
                sp.status = "error"
                sp.latency_ms = round(c_out.extra_latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
                sp.ended_at = utc_now()
                store.save_span(sp)
                store.finalize_trace_rollups(trace.id, "error", {"error": c_out.raise_error}, utc_now())
                return Response(
                    content=json.dumps({"error": c_out.raise_error}),
                    status_code=500,
                    media_type="application/json",
                )
            if c_out.has_override:
                resp_json = c_out.override_output
                resp_content = json.dumps(resp_json).encode("utf-8")

        # Auto-extract token usage from common Gemini / OpenAI response shapes.
        if isinstance(resp_json, dict):
            usage = resp_json.get("usageMetadata") or resp_json.get("usage") or {}
            if isinstance(usage, dict):
                sp.tokens_in = int(
                    usage.get("promptTokenCount")
                    or usage.get("input_tokens")
                    or usage.get("prompt_tokens")
                    or 0
                )
                sp.tokens_out = int(
                    usage.get("candidatesTokenCount")
                    or usage.get("output_tokens")
                    or usage.get("completion_tokens")
                    or 0
                )

        sp.output_data = scrub_data(resp_json)
        sp.status = "error" if status_code >= 400 else "ok"
        if status_code >= 400:
            sp.error = f"HTTP {status_code}"
        sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        sp.ended_at = utc_now()
        store.save_span(sp)
        store.finalize_trace_rollups(trace.id, sp.status, sp.output_data, utc_now())

        return Response(
            content=resp_content,
            status_code=status_code,
            media_type=upstream.headers.get("content-type", "application/json"),
        )

    return proxy_app
