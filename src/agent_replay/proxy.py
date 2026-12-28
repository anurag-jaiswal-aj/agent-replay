"""Transparent MCP stdio proxy & experimental HTTP reverse proxy.

MCP stdio proxy intercepts JSON-RPC 2.0 `tools/call`, `resources/read`, and `prompts/get`
between any MCP client and any stdio MCP server — recording scrubbed spans, serving strict
cassettes (returning JSON-RPC error `-32001` on miss without spawning/forwarding upstream),
or injecting chaos faults directly on the wire.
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

from ._version import __version__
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
            # In offline strict replay, answer standard MCP handshake/list requests so clients never deadlock.
            if self.replay is not None and not self.allow_live_fallback and msg_id is not None:
                return None, self._offline_mcp_reply(str(method or ""), msg_id, msg.get("params"))
            if self.replay is not None and not self.allow_live_fallback and msg_id is None:
                return None, None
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

    def _offline_mcp_reply(self, method: str, msg_id: Any, params: Any) -> dict[str, Any]:
        fixtures = self.replay.fixtures if self.replay is not None else []
        if method == "initialize":
            proto = "2024-11-05"
            if isinstance(params, dict) and isinstance(params.get("protocolVersion"), str):
                proto = params["protocolVersion"]
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                    "serverInfo": {"name": f"agentreplay-replay:{self.server_name}", "version": __version__},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            seen = dict.fromkeys(
                s.name for s in fixtures if s.span_type == "mcp" and not s.name.startswith(("resource:", "prompt:"))
            )
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "tools": [
                        {"name": n, "description": "Recorded MCP fixture (offline replay)", "inputSchema": {"type": "object"}}
                        for n in seen
                    ]
                },
            }
        if method == "resources/list":
            seen = dict.fromkeys(s.name[9:] for s in fixtures if s.span_type == "mcp" and s.name.startswith("resource:"))
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": [{"uri": u, "name": u} for u in seen]}}
        if method == "prompts/list":
            seen = dict.fromkeys(s.name[7:] for s in fixtures if s.span_type == "mcp" and s.name.startswith("prompt:"))
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": [{"name": n} for n in seen]}}
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method '{method}' unavailable in offline strict replay"},
        }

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
    # Track partial replies for mixed cached+forwarded JSON-RPC batches using canonical JSON ID strings
    # (safe for unhashable IDs, distinguishes True/1, and merges partial server replies cleanly).
    batch_merges: list[tuple[frozenset[str], list[Any]]] = []

    def _batch_id_keys(items: list[Any]) -> frozenset[str]:
        out: set[str] = set()
        for item in items:
            if isinstance(item, dict) and "id" in item and item["id"] is not None:
                out.add(json.dumps(item["id"], sort_keys=True, separators=(",", ":")))
        return frozenset(out)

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
                key = _batch_id_keys(fwd)
                if key:
                    if len(batch_merges) >= 64:
                        batch_merges.pop(0)
                    batch_merges.append((key, list(immediate)))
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
                    replied_ids = _batch_id_keys(msg)
                    if replied_ids:
                        for idx, (expected_ids, cached) in enumerate(batch_merges):
                            if expected_ids & replied_ids:
                                batch_merges.pop(idx)
                                msg = cached + msg
                                break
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
    """Experimental FastAPI reverse proxy logging traffic as scrubbed spans.

    Requires optional `[server]` extra (`pip install "agentreplay-lab[server]"`).
    """
    try:
        from ._http_proxy import build_http_proxy_app
    except ImportError as exc:
        raise ImportError(
            'FastAPI server dependencies are not installed. Install with: pip install "agentreplay-lab[server]"'
        ) from exc
    return build_http_proxy_app(
        target_base_url,
        store,
        agent_name=agent_name,
        chaos_rules=chaos_rules,
    )
