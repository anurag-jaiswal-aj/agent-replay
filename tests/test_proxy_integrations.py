from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from agent_replay import (
    ChaosRule,
    MCPProxySession,
    TraceStore,
    instrument_httpx_client,
    trace,
    trace_run,
    wrap_gemini,
)
from agent_replay.api import app
from agent_replay.proxy import create_http_proxy_app


def test_mcp_proxy_record_replay_and_chaos(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "mcp.db")

    # 1. Record a tool call + response via MCPProxySession.
    rec = MCPProxySession(store, server_name="commerce-mcp")
    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "lookup_order", "arguments": {"order_id": "ORD-77", "api_key": "secret-val"}},
    }
    fwd, immediate = rec.handle_client_message(req)
    assert fwd == req
    assert immediate is None

    resp = rec.handle_server_message(
        {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"text": "delivered"}]}}
    )
    assert resp["result"]["content"][0]["text"] == "delivered"
    tr = rec.finalize()
    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    assert detail.spans[0].input_data["arguments"]["api_key"] == "[REDACTED]"

    # 2. Replay the exact same call from cassette (0 upstream forwarding!).
    rep = MCPProxySession(store, server_name="commerce-mcp", replay_trace_id=tr.id)
    fwd2, immediate2 = rep.handle_client_message(req)
    assert fwd2 is None
    assert immediate2 is not None
    assert immediate2["result"]["content"][0]["text"] == "delivered"
    rep_tr = rep.finalize()
    assert rep_tr.status == "ok"

    # 3. Chaos HTTP 500 short-circuits upstream and returns JSON-RPC error.
    ch = MCPProxySession(
        store,
        server_name="commerce-mcp",
        chaos_rules=[ChaosRule(target_name="lookup_order", target_type="mcp", fault="http_500")],
    )
    fwd3, immediate3 = ch.handle_client_message(req)
    assert fwd3 is None
    assert immediate3 is not None and "error" in immediate3
    assert ch.finalize().status == "error"

    # 4. Post-response schema drift chaos respects `occurrence=2`.
    ch2 = MCPProxySession(
        store,
        server_name="commerce-mcp",
        chaos_rules=[
            ChaosRule(
                target_name="lookup_order",
                target_type="mcp",
                fault="schema_field_rename",
                occurrence=2,
                params={"old_key": "status", "new_key": "state_v2"},
            )
        ],
    )
    ch2.handle_client_message({"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "lookup_order"}})
    clean_r = ch2.handle_server_message({"jsonrpc": "2.0", "id": 10, "result": {"status": "ok"}})
    assert "status" in clean_r["result"]

    ch2.handle_client_message({"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "lookup_order"}})
    drifted_r = ch2.handle_server_message({"jsonrpc": "2.0", "id": 11, "result": {"status": "ok"}})
    assert "state_v2" in drifted_r["result"]
    ch2.finalize()


def test_mcp_stdio_proxy_end_to_end_with_mock_server(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    mock_srv = root / "examples" / "mock_mcp_server.py"
    db_file = tmp_path / "stdio.db"
    rpc_lines = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "lookup_order", "arguments": {"order_id": "ORD-42"}},
                }
            ),
        ]
    ) + "\n"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_replay.cli",
            "mcp-proxy",
            "--command",
            f"{sys.executable} {mock_srv}",
            "--name",
            "commerce-stdio",
            "--db",
            str(db_file),
        ],
        input=rpc_lines,
        text=True,
        capture_output=True,
        timeout=15,
        check=True,
    )
    replies = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(replies) == 2
    assert "ORD-42" in replies[1]["result"]["content"][0]["text"]

    store = TraceStore(db_file)
    traces = store.list_traces()
    assert len(traces) == 1
    assert traces[0].span_count == 1
    assert "mcp-proxy" in traces[0].tags


def test_wrap_gemini_and_httpx_instrumentation(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "sdk.db")
    calls = {"n": 0}

    class FakeInteractions:
        def create(self, **kwargs):
            calls["n"] += 1
            return SimpleNamespace(
                output_text=f"reply:{kwargs['input']}",
                usage={"input_tokens": 11, "output_tokens": 7},
            )

    wrapped = wrap_gemini(SimpleNamespace(interactions=FakeInteractions()))
    with trace_run("sdk_agent", store) as base:
        out = wrapped.interactions.create(model="gemini-3.8-flash", input="hello")
        base.final_output = out.output_text

    assert calls["n"] == 1
    detail = store.get_trace_detail(base.id)
    assert detail is not None
    assert detail.spans[0].tokens_in == 11
    assert detail.spans[0].tokens_out == 7

    # Instrument httpx client via mock transport.
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))
    http_client = instrument_httpx_client(httpx.Client(transport=transport))
    with trace_run("http_agent", store) as tr_http:
        r = http_client.get("https://example.test/v1/items", headers={"Authorization": "Bearer secret-token-1234567890"})
        tr_http.final_output = r.json()
    http_detail = store.get_trace_detail(tr_http.id)
    assert http_detail is not None
    assert http_detail.spans[0].input_data["headers"]["authorization"] == "[REDACTED]"


def test_ingest_chaos_sweep_and_cassette_crud(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "v2.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    client = TestClient(app)

    ing = client.post(
        "/api/traces/ingest",
        json={
            "agent_name": "remote_ts_agent",
            "version_tag": "ts-v1",
            "input_summary": "fetch profile",
            "final_output": {"summary": "done [KB-1]"},
            "spans": [
                {"client_key": "root", "span_type": "agent", "name": "remote_root"},
                {
                    "parent_key": "root",
                    "span_type": "tool",
                    "name": "fetch_user",
                    "input_data": {"api_key": "leak-me", "user": "u1"},
                    "output_data": {"email": "a@example.com"},
                    "latency_ms": 14.5,
                    "tokens_in": 20,
                    "tokens_out": 8,
                },
                {
                    "parent_key": "root",
                    "span_type": "retrieval",
                    "name": "docs_search",
                    "output_data": {"documents": [{"text": "Policy text"}]},
                },
            ],
        },
    )
    assert ing.status_code == 200
    tr_id = ing.json()["trace"]["id"]
    assert ing.json()["spans"][1]["input_data"]["api_key"] == "[REDACTED]"

    # Chaos sweep runs without persisting temporary forks.
    before_count = len(client.get("/api/traces").json())
    sweep = client.post(f"/api/traces/{tr_id}/chaos-sweep", json={"max_rules": 5, "persist_forks": False})
    assert sweep.status_code == 200
    sdata = sweep.json()
    assert sdata["total_scenarios"] == 5
    assert sdata["preview_only"] is True
    assert "error_injected" in sdata and "disclaimer" in sdata
    assert "resilience_score" not in sdata
    assert len(client.get("/api/traces").json()) == before_count

    # Cassette create -> get -> delete lifecycle.
    cs = client.post(f"/api/traces/{tr_id}/cassette", params={"name": "remote-cs"}).json()
    assert client.get(f"/api/cassettes/{cs['id']}").status_code == 200
    assert client.delete(f"/api/cassettes/{cs['id']}").status_code == 200
    assert client.get(f"/api/cassettes/{cs['id']}").status_code == 404

    # Delete trace cleanly.
    assert client.delete(f"/api/traces/{tr_id}").status_code == 200
    assert client.get(f"/api/traces/{tr_id}").status_code == 404
