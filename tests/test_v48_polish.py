"""Regression tests for v4.8.0 polish items: offline MCP handshake, httpx SSE streaming, and optional [server] extra."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx

from agent_replay import (
    MCPProxySession,
    TraceStore,
    instrument_httpx_client,
    replay_trace,
    trace_run,
)
from agent_replay._version import __version__


def test_v48_offline_mcp_handshake_and_lists(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "mcp_hs.db")

    # Record a tool call, a resource read, and a prompt get.
    rec = MCPProxySession(store, server_name="demo_mcp")
    for req_id, method, params, res in [
        (1, "tools/call", {"name": "search", "arguments": {"q": "ai"}}, {"hits": [1]}),
        (2, "resources/read", {"uri": "docs://guide"}, {"text": "hello"}),
        (3, "prompts/get", {"name": "summarize"}, {"messages": []}),
    ]:
        fwd, imm = rec.handle_client_message({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        assert fwd is not None and imm is None
        rec.handle_server_message({"jsonrpc": "2.0", "id": req_id, "result": res})
    saved = rec.finalize()

    # Offline strict replay answers handshake/list/ping without forwarding upstream.
    rep = MCPProxySession(store, server_name="demo_mcp", replay_trace_id=saved.id, allow_live_fallback=False)

    fwd, init_rep = rep.handle_client_message(
        {"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
    )
    assert fwd is None and init_rep is not None
    assert init_rep["result"]["protocolVersion"] == "2025-03-26"
    assert init_rep["result"]["serverInfo"]["version"] == __version__

    # Notification gets neither forward nor reply.
    assert rep.handle_client_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) == (None, None)

    assert rep.handle_client_message({"jsonrpc": "2.0", "id": 11, "method": "ping"})[1] == {
        "jsonrpc": "2.0",
        "id": 11,
        "result": {},
    }

    tools_rep = rep.handle_client_message({"jsonrpc": "2.0", "id": 12, "method": "tools/list"})[1]
    assert tools_rep is not None and [t["name"] for t in tools_rep["result"]["tools"]] == ["search"]

    res_rep = rep.handle_client_message({"jsonrpc": "2.0", "id": 13, "method": "resources/list"})[1]
    assert res_rep is not None and res_rep["result"]["resources"][0]["uri"] == "docs://guide"

    prm_rep = rep.handle_client_message({"jsonrpc": "2.0", "id": 14, "method": "prompts/list"})[1]
    assert prm_rep is not None and prm_rep["result"]["prompts"][0]["name"] == "summarize"

    unk_rep = rep.handle_client_message({"jsonrpc": "2.0", "id": 15, "method": "custom/unknown"})[1]
    assert unk_rep is not None and unk_rep["error"]["code"] == -32601

    # Strict tool call hit replays and miss returns -32001.
    hit = rep.handle_client_message(
        {"jsonrpc": "2.0", "id": 16, "method": "tools/call", "params": {"name": "search", "arguments": {"q": "ai"}}}
    )[1]
    assert hit is not None and hit["result"] == {"hits": [1]}
    store.close()


def test_v48_httpx_sync_and_async_sse_streaming_record_and_replay(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "sse.db")
    live_hits = {"n": 0}

    class SyncSSEStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"data: chunk1\n\n"
            yield b"data: chunk2\n\n"

    def sync_handler(req: httpx.Request) -> httpx.Response:
        live_hits["n"] += 1
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=SyncSSEStream())

    client = instrument_httpx_client(httpx.Client(transport=httpx.MockTransport(sync_handler)))
    with trace_run("sse_sync", store) as tr:
        with client.stream("GET", "https://example.test/events") as resp:
            lines1 = [line for line in resp.iter_lines() if line]
    assert lines1 == ["data: chunk1", "data: chunk2"]
    assert live_hits["n"] == 1

    def replay_fn() -> list[str]:
        with client.stream("GET", "https://example.test/events") as resp:
            return [line for line in resp.iter_lines() if line]

    _, lines2 = replay_trace(store, tr.id, replay_fn)
    assert lines2 == ["data: chunk1", "data: chunk2"]
    assert live_hits["n"] == 1
    store.close()


async def test_v48_httpx_async_sse_streaming_record_and_replay(tmp_path: Path) -> None:
    from agent_replay import areplay_trace

    store = TraceStore(tmp_path / "sse_async.db")
    live_hits = {"n": 0}

    class AsyncSSEStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"data: a1\n\n"
            yield b"data: a2\n\n"

    async def async_handler(req: httpx.Request) -> httpx.Response:
        live_hits["n"] += 1
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=AsyncSSEStream())

    client = instrument_httpx_client(httpx.AsyncClient(transport=httpx.MockTransport(async_handler)))
    with trace_run("sse_async", store) as tr:
        async with client.stream("GET", "https://example.test/events") as resp:
            lines1 = [line async for line in resp.aiter_lines() if line]
    assert lines1 == ["data: a1", "data: a2"]
    assert live_hits["n"] == 1

    async def replay_fn() -> list[str]:
        async with client.stream("GET", "https://example.test/events") as resp:
            return [line async for line in resp.aiter_lines() if line]

    _, lines2 = await areplay_trace(store, tr.id, replay_fn)
    assert lines2 == ["data: a1", "data: a2"]
    assert live_hits["n"] == 1
    await client.aclose()
    store.close()


def test_v48_core_imports_do_not_require_fastapi_or_uvicorn() -> None:
    code = (
        "import sys, agent_replay, agent_replay.cli, agent_replay.proxy; "
        "assert 'fastapi' not in sys.modules, 'fastapi imported eagerly'; "
        "assert 'uvicorn' not in sys.modules, 'uvicorn imported eagerly'; "
        "print('OK')"
    )
    out = subprocess.check_output([sys.executable, "-c", code], text=True).strip()
    assert out == "OK"
