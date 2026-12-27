"""Regression tests for EVERY bug caught in Gemini Neon's v4.3.0 static audit."""
from __future__ import annotations

import asyncio
import enum
import json
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_replay import (
    ChaosRule,
    MCPProxySession,
    ReplayMissError,
    TraceStore,
    UnreplayableValueError,
    areplay_trace,
    instrument_httpx_client,
    replay_cassette,
    replay_trace,
    trace,
    trace_run,
    wrap_gemini,
)
from agent_replay.api import app
from agent_replay.evals import evaluate_rule, run_eval_suite
from agent_replay.models import DeterministicRule, EvalCase, EvalSuite, Span, Trace, TraceDetail
from agent_replay.otlp import ingest_otlp_json
from agent_replay.proxy import create_http_proxy_app
from agent_replay.replay import fork_trace_snapshot
from agent_replay.routers.deps import close_all_stores, load_env_if_needed
from agent_replay.scrubber import canonical_hash, scrub_text, scrub_with_flag
from agent_replay.serde import decode_replay_value, encode_replay_value


# 1. Async wrap_gemini + client.aio + function_calls/candidates + parent linkage + no token double count
async def test_neon_1_wrap_gemini_async_aio_and_function_calls(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "gem.db")
    calls = {"aio": 0}

    class FakeAsyncModels:
        async def generate_content(self, **kwargs):
            calls["aio"] += 1
            return SimpleNamespace(
                text=None,
                function_calls=[SimpleNamespace(id="fc_1", name="lookup", args={"id": 7})],
                candidates=[
                    SimpleNamespace(
                        finish_reason="STOP",
                        content=SimpleNamespace(
                            role="model",
                            parts=[SimpleNamespace(text=None, function_call=SimpleNamespace(id="fc_1", name="lookup", args={"id": 7}))],
                        ),
                    )
                ],
                usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=4),
            )

    raw_client = SimpleNamespace(
        models=FakeAsyncModels(),
        aio=SimpleNamespace(models=FakeAsyncModels()),
    )
    client = wrap_gemini(raw_client)

    @trace(name="outer_agent", span_type="agent")
    async def run_agent():
        return await client.aio.models.generate_content(model="gemini-3.8-flash", contents="go")

    with trace_run("g", store) as tr:
        r = await run_agent()
        tr.final_output = r.function_calls[0].name
    assert calls["aio"] == 1

    # Verify parent linkage AND zero token double-counting!
    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    root_sp = next(s for s in detail.spans if s.name == "outer_agent")
    llm_sp = next(s for s in detail.spans if s.name == "gemini.models.generate_content")
    assert llm_sp.parent_span_id == root_sp.id
    assert detail.trace.total_tokens_in == 10 and detail.trace.total_tokens_out == 4

    # Replay MUST await cleanly, NOT hit live aio client, and preserve function_calls/candidates!
    _, rep = await areplay_trace(store, tr.id, run_agent)
    assert calls["aio"] == 1
    assert rep.function_calls[0].name == "lookup"
    assert rep.function_calls[0].args == {"id": 7}
    assert rep.candidates[0].content.parts[0].function_call.id == "fc_1"

    # Also test direct await client.models.generate_content(...) replay!
    with trace_run("g2", store) as tr2:
        await client.models.generate_content(model="gemini-3.8-flash", contents="direct")
    _, rep2 = await areplay_trace(store, tr2.id, lambda: client.models.generate_content(model="gemini-3.8-flash", contents="direct"))
    assert calls["aio"] == 2
    assert rep2.function_calls[0].name == "lookup"
    store.close()


# 2. httpx 4xx/5xx replay returns httpx.Response (NOT RuntimeError!), _mounts wrapped, multi-value headers, JSON secret redaction
def test_neon_2_httpx_404_mounts_headers_and_json_secret(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "http.db")
    hits = {"main": 0, "mount": 0}

    def main_handler(req: httpx.Request) -> httpx.Response:
        hits["main"] += 1
        if req.url.path == "/missing":
            return httpx.Response(404, json={"err": "missing"}, headers=[("X-Trace", "a1"), ("X-Trace", "b2")])
        if req.url.path == "/cookie":
            return httpx.Response(200, json={"ok": True}, headers=[("Set-Cookie", "sid=secret")])
        return httpx.Response(200, json={"api_key": "hunter2", "password": "pw"})

    def mount_handler(req: httpx.Request) -> httpx.Response:
        hits["mount"] += 1
        return httpx.Response(200, json={"mounted": True})

    client = instrument_httpx_client(
        httpx.Client(
            transport=httpx.MockTransport(main_handler),
            mounts={"https://mounted.test": httpx.MockTransport(mount_handler)},
        )
    )

    with trace_run("h404", store) as tr404:
        r = client.get("https://example.test/missing")
        assert r.status_code == 404
        tr404.final_output = r.json()

    replay_client = instrument_httpx_client(
        httpx.Client(
            transport=httpx.MockTransport(main_handler),
            mounts={"https://mounted.test": httpx.MockTransport(mount_handler)},
        )
    )
    _, r_rep = replay_trace(store, tr404.id, lambda: replay_client.get("https://example.test/missing"))
    assert isinstance(r_rep, httpx.Response)
    assert r_rep.status_code == 404
    assert r_rep.json() == {"err": "missing"}
    assert r_rep.headers.get_list("x-trace") == ["a1", "b2"]
    assert hits["main"] == 1

    # Response with Set-Cookie header MUST refuse silent [REDACTED] replay!
    with trace_run("hcookie", store) as trc:
        client.get("https://example.test/cookie")
    with pytest.raises(UnreplayableValueError):
        replay_trace(store, trc.id, lambda: replay_client.get("https://example.test/cookie"))

    # Mounted transport MUST be intercepted on replay!
    with trace_run("hmount", store) as trm:
        trm.final_output = client.get("https://mounted.test/x").json()
    _, m_rep = replay_trace(store, trm.id, lambda: replay_client.get("https://mounted.test/x").json())
    assert m_rep == {"mounted": True}
    assert hits["mount"] == 1

    # JSON response secret MUST NOT be stored in base64 content_b64!
    with trace_run("hsec", store):
        client.get("https://example.test/cfg")
    conn = sqlite3.connect(str(tmp_path / "http.db"))
    rows = conn.execute("SELECT output_json FROM spans WHERE name='http:GET /cfg'").fetchall()
    conn.close()
    assert json.loads(rows[0][0])["content_b64"] == ""
    store.close()


# 3. Secret leaks closed: bytes secret, MCP resources/read URI in spans.name, URL token-only / fragment / comma
def test_neon_3_bytes_mcp_uri_and_url_redaction(tmp_path: Path) -> None:
    db = tmp_path / "leak.db"
    store = TraceStore(db)

    @trace(name="ret_bytes")
    def ret_bytes() -> bytes:
        return b"Bearer sk-supersecretvalue1234567890"

    with trace_run("t1", store):
        ret_bytes()

    with pytest.raises(UnreplayableValueError):
        replay_trace(store, store.list_traces()[0].id, ret_bytes)

    sess = MCPProxySession(store)
    sess.handle_client_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "resources/read",
            "params": {"uri": "postgres://admin:TOPSECRET@db/prod?x-api-key=KEY99#access_token=FRAG1"},
        }
    )

    conn = sqlite3.connect(str(db))
    raw_name = conn.execute("SELECT name FROM spans WHERE span_type='mcp'").fetchone()[0]
    raw_meta = conn.execute("SELECT metadata_json FROM spans WHERE name='ret_bytes'").fetchone()[0]
    conn.close()
    assert "TOPSECRET" not in raw_name and "KEY99" not in raw_name and "FRAG1" not in raw_name
    assert "c2stc3VwZXI" not in raw_meta  # base64("sk-super") absent!

    # URL token-only, token:, comma-separated second URL, fragment
    s = scrub_text("https://tokonly@h.test,https://tokcolon:@h2.test#id_token=abc123")
    assert "tokonly" not in s and "tokcolon" not in s and "abc123" not in s
    store.close()


# 4 & 5. StrEnum/IntEnum round-trip & hash separation + mixed-key dict redaction flag + uninit dataclass
class StrColor(str, enum.Enum):
    RED = "red"


class IntCode(int, enum.Enum):
    OK = 200


@dataclass
class Box:
    data: dict
    code: IntCode
    uninit: int = field(init=False)


def test_neon_4_5_enums_redacted_mixed_dict_and_slots() -> None:
    assert encode_replay_value(StrColor.RED)[0] is not None
    assert canonical_hash("f", IntCode.OK) != canonical_hash("f", 200)
    assert canonical_hash("f", {"__ar_tuple__": [1, 2]}) != canonical_hash("f", (1, 2))

    b = Box(data={1: "ok", "api_key": "real_secret"}, code=IntCode.OK)
    env, bad, red1 = encode_replay_value(b)
    _, red2 = scrub_with_flag(b)
    assert red1 is True and red2 is True
    with pytest.raises(UnreplayableValueError):
        decode_replay_value("s", {"typed_output": env, "redacted_output": red1}, None)

    b_clean = Box(data={"ok": 1}, code=IntCode.OK)
    env2, _, red3 = encode_replay_value(b_clean)
    assert red3 is False
    out = decode_replay_value("s", {"typed_output": env2}, None)
    assert isinstance(out.code, IntCode) and out.code is IntCode.OK

    # Inherited __slots__ MUST differentiate instances!
    class Base:
        __slots__ = ("tenant",)

        def __init__(self, t: str) -> None:
            self.tenant = t

        def __repr__(self) -> str:
            return "<Svc>"

    class Sub(Base):
        __slots__ = ()

    assert canonical_hash("op", Sub("alice")) != canonical_hash("op", Sub("bob"))

    # Lock inside self raises UnreplayableValueError under strict_objects=True!
    class LockedSvc:
        def __init__(self) -> None:
            self.lock = threading.Lock()

    with pytest.raises(UnreplayableValueError):
        canonical_hash("op", LockedSvc(), strict_objects=True)

    # Cyclic dict terminates quickly without exponential blowup.
    a: dict = {}
    b_cyc: dict = {"a": a}
    a["b"] = b_cyc
    assert canonical_hash("cyc", a)


# 6 & 7. API empty Host, invalid Content-Length, load_dotenv no override, HTTP proxy strips token & pre-chaos
def test_neon_6_7_api_host_content_length_deps_and_http_proxy(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "sec.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    close_all_stores()

    client = TestClient(app)
    assert client.get("/api/traces", headers={"Host": ":8000"}).status_code == 400
    assert client.post("/v1/traces", content=b"{}", headers={"Content-Length": "abc"}).status_code == 400

    # load_dotenv must NOT override explicit runtime AGENT_REPLAY_API_TOKEN!
    monkeypatch.setenv("AGENT_REPLAY_API_TOKEN", "runtime-token-kept")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    load_env_if_needed()
    import os
    assert os.environ["AGENT_REPLAY_API_TOKEN"] == "runtime-token-kept"

    # HTTP proxy strips proxy auth header AND runs http_500 chaos BEFORE calling upstream!
    import agent_replay.proxy as proxy_mod

    seen_headers: list[dict] = []
    upstream_hits = {"n": 0}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def request(self, method, url, headers=None, content=None):
            upstream_hits["n"] += 1
            seen_headers.append({k.lower(): v for k, v in (headers or {}).items()})
            return httpx.Response(200, json={"ok": True}, headers=[("Set-Cookie", "s1=1"), ("Set-Cookie", "s2=2")])

    monkeypatch.setattr(proxy_mod.httpx, "AsyncClient", FakeAsyncClient)
    store = TraceStore(tmp_path / "hp.db")
    p_app = create_http_proxy_app("https://up.test", store)
    pc = TestClient(p_app)
    r = pc.post("/v1/go", json={"x": 1}, headers={"Authorization": "Bearer runtime-token-kept"})
    assert r.status_code == 200
    assert "authorization" not in seen_headers[0]
    assert len(r.headers.get_list("set-cookie")) == 2

    p_chaos = create_http_proxy_app(
        "https://up.test",
        store,
        chaos_rules=[ChaosRule(target_name="POST /refunds", fault="http_500")],
    )
    pc2 = TestClient(p_chaos)
    rc = pc2.post("/refunds", json={"usd": 99}, headers={"Authorization": "Bearer runtime-token-kept"})
    assert rc.status_code == 500
    assert upstream_hits["n"] == 1  # Chaos fired BEFORE upstream!
    store.close()
    close_all_stores()


# 8. OTLP validation (400, zero partial traces across multi-trace payloads, out-of-order missing spanId)
def test_neon_8_otlp_atomic_and_malformed_400(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "otlp.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    close_all_stores()
    client = TestClient(app)

    assert client.post(
        "/v1/traces",
        json={"resourceSpans": [{"resource": {"attributes": [123]}, "scopeSpans": []}]},
    ).status_code == 400

    assert client.post(
        "/v1/traces",
        json={"resourceSpans": [{"scopeSpans": [{"spans": [
            {"traceId": "t1", "spanId": "dup", "name": "a"},
            {"traceId": "t1", "spanId": "dup", "name": "b"},
        ]}]}]},
    ).status_code == 400

    # Multi-trace batch where trace #2 fails -> trace #1 MUST NOT commit!
    assert client.post(
        "/v1/traces",
        json={"resourceSpans": [{"scopeSpans": [{"spans": [
            {"traceId": "good1", "spanId": "s1", "name": "ok"},
            {"traceId": "bad2", "spanId": "s2", "name": "bad", "startTimeUnixNano": "nope"},
        ]}]}]},
    ).status_code == 400
    assert client.get("/api/traces").json() == []

    # Out-of-order spans with missing spanId succeed cleanly (no KeyError!).
    r_ok = client.post(
        "/v1/traces",
        json={"resourceSpans": [{"scopeSpans": [{"spans": [
            {"traceId": "oo1", "name": "later", "startTimeUnixNano": "2000000"},
            {"traceId": "oo1", "name": "earlier", "startTimeUnixNano": "1000000"},
        ]}]}]},
    )
    assert r_ok.status_code == 200
    close_all_stores()


# 9. evals.py: max_tokens fails, use_judge=False respected, bool != int, citation JSON array, missing baseline, find_latest > 200
def test_neon_9_evals_and_snapshot_args_hash(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "ev.db")

    d_bool = TraceDetail(
        trace=Trace(agent_name="a", status="ok", total_tokens_in=5000, final_output={"counts": [1]}),
        spans=[Span(trace_id="t", name="refund", input_data={"amount": True})],
    )
    assert evaluate_rule(
        DeterministicRule(kind="tool_arg_equals", value={"tool": "refund", "arg": "amount", "equals": 1}),
        d_bool,
    ).passed is False
    assert evaluate_rule(
        DeterministicRule(kind="tool_arg_equals", value={"tool": "refund", "arg": "missing", "equals": None}),
        d_bool,
    ).passed is False
    assert evaluate_rule(DeterministicRule(kind="citation_required", value=True), d_bool).passed is False
    assert evaluate_rule(
        DeterministicRule(kind="max_dag_edit_distance", value=1), d_bool, None, baseline_requested=True
    ).passed is False

    # max_tokens failure MUST fail EvalRun even when score >= fail_below, and use_judge=False MUST skip judge!
    @trace(name="tok_fn", tokens_fn=lambda _: (2000, 0))
    def tok_fn() -> str:
        return "done"

    with trace_run("tk", store, tags=["tk"]) as tr:
        tr.final_output = tok_fn()

    suite = EvalSuite(
        name="mt",
        agent_name="tk",
        fail_below=0.5,
        use_judge=False,
        cases=[
            EvalCase(
                id="c1",
                name="max_tok",
                candidate_tag="tk",
                judge_rubric="must not run when use_judge is false",
                rules=[DeterministicRule(kind="max_tokens", value=100)],
            )
        ],
    )
    er = run_eval_suite(store, suite)
    assert er.passed_gate is False
    assert er.results[0].judge_verdict is None

    # find_latest_trace_by_tag MUST find tags older than 200 newer traces!
    with trace_run("old", store, tags=["ancient_baseline"]):
        pass
    for i in range(205):
        with trace_run(f"new_{i}", store, tags=["noise"]):
            pass
    assert store.find_latest_trace_by_tag("ancient_baseline") is not None

    # fork_trace_snapshot preserves original src.args_hash!
    @trace(name="secret_call")
    def secret_call(api_key: str) -> str:
        return "ok"

    with trace_run("snap_h", store) as strace:
        strace.final_output = secret_call("sk-1234567890123456789012345")
    orig_hash = store.get_spans(strace.id)[0].args_hash
    forked = fork_trace_snapshot(store, strace.id)
    assert forked.spans[0].args_hash == orig_hash

    # MCP empty trace stays fail-closed + non-dict params returns -32602!
    with trace_run("empty_mcp", store) as empty_tr:
        pass
    mcp_rep = MCPProxySession(store, replay_trace_id=empty_tr.id)
    assert mcp_rep.replay is not None
    fwd, rep = mcp_rep.handle_client_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "x"}})
    assert fwd is None and rep["error"]["code"] == -32001
    _, bad_p = mcp_rep.handle_client_message({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": ["pos"]})
    assert bad_p["error"]["code"] == -32602

    # replay_trace rejects generator callables with UnreplayableValueError!
    def gen_agent():
        yield 1

    with pytest.raises(UnreplayableValueError):
        replay_trace(store, strace.id, gen_agent)
    store.close()
