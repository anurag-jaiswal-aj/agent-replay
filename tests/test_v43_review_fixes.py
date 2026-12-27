"""Exhaustive regression tests covering every bug from the v4.2.0 re-review (C1–C14, S1–S8, M1–M6)."""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field
from typer.testing import CliRunner

from agent_replay import (
    MCPProxySession,
    ReplayMissError,
    ReplayVerificationError,
    TraceStore,
    UnreplayableValueError,
    __version__,
    areplay_trace,
    instrument_httpx_client,
    replay_cassette,
    replay_trace,
    submit_traced,
    trace,
    trace_run,
    wrap_gemini,
    wrap_openai,
)
from agent_replay.api import app
from agent_replay.cli import app as cli_app
from agent_replay.evals import run_eval_suite
from agent_replay.models import ChaosRule, DeterministicRule, EvalCase, EvalSuite
from agent_replay.proxy import create_http_proxy_app
from agent_replay.replay import fork_trace_snapshot
from agent_replay.report import render_trace_html_report
from agent_replay.routers.deps import close_all_stores
from agent_replay.scrubber import canonical_hash, scrub_data, scrub_text


# ---- C1: Arguments named uuid/trace_id/ts/nonce MUST be hashed by default ----
def test_c1_volatile_named_args_are_not_ignored(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c1.db")

    @trace(name="get_user", span_type="tool")
    def get_user(uuid: str) -> str:
        return f"record for {uuid}"

    with trace_run("c1", store) as tr:
        tr.final_output = get_user("alice")

    with pytest.raises(ReplayMissError):
        replay_trace(store, tr.id, lambda: get_user("bob"))

    assert canonical_hash("f", {"uuid": "a"}) != canonical_hash("f", {"uuid": "b"})
    assert canonical_hash("f", {"nonce": 1}) != canonical_hash("f", {"nonce": 2})
    assert canonical_hash("f", {"timestamp": "t1"}) != canonical_hash("f", {"timestamp": "t2"})
    store.close()


# ---- C2: self/cls and objects with identical __str__ MUST NOT collide ----
def test_c2_self_tenant_and_object_str_collisions_isolated(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c2.db")

    class TenantService:
        def __init__(self, tenant: str) -> None:
            self.tenant = tenant

        @trace(name="get_balance", span_type="tool")
        def get_balance(self) -> str:
            return f"balance:{self.tenant}"

    acme = TenantService("acme")
    globex = TenantService("globex")

    with trace_run("c2", store) as tr:
        tr.final_output = acme.get_balance()

    _, ok_out = replay_trace(store, tr.id, lambda: acme.get_balance())
    assert ok_out == "balance:acme"

    with pytest.raises(ReplayMissError):
        replay_trace(store, tr.id, lambda: globex.get_balance())

    class SameStr:
        def __init__(self, val: int) -> None:
            self.val = val

        def __str__(self) -> str:
            return "same"

    assert canonical_hash("f", {"obj": SameStr(1)}) != canonical_hash("f", {"obj": SameStr(2)})
    store.close()


# ---- C3 & C4: SDK wrappers hash ALL kwargs, support AsyncOpenAI/tool_calls/errors ----
async def test_c3_c4_sdk_wrappers_full_kwargs_tool_calls_async_and_errors(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c3c4.db")
    calls = {"gm": 0, "oa": 0}

    class FakeModels:
        def generate_content(self, **kwargs):
            calls["gm"] += 1
            if kwargs.get("contents") == "timeout":
                raise TimeoutError("upstream timed out")
            return SimpleNamespace(
                text=f"temp={kwargs.get('config', {}).get('temperature')}",
                usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5),
            )

    gm = wrap_gemini(SimpleNamespace(models=FakeModels()))
    with trace_run("gm", store) as tr_gm:
        r = gm.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents="hi",
            config={"temperature": 0.1, "system_instruction": "be brief"},
        )
        tr_gm.final_output = r.text

    # Changing temperature or system_instruction MUST miss (never replay old answer or run live!).
    with pytest.raises(ReplayMissError):
        await areplay_trace(
            store,
            tr_gm.id,
            lambda: gm.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents="hi",
                config={"temperature": 0.9, "system_instruction": "be brief"},
            ),
        )
    assert calls["gm"] == 1

    # Recorded timeout MUST re-raise TimeoutError on replay.
    with pytest.raises(TimeoutError, match="upstream timed out"):
        with trace_run("gm_err", store):
            gm.models.generate_content(model="gemini-3.5-flash-lite", contents="timeout")
    err_tr = store.list_traces()[0]
    with pytest.raises(TimeoutError, match="upstream timed out"):
        await areplay_trace(
            store,
            err_tr.id,
            lambda: gm.models.generate_content(model="gemini-3.5-flash-lite", contents="timeout"),
        )
    assert calls["gm"] == 2

    # AsyncOpenAI with tool_calls must record and replay tool_calls faithfully.
    class FakeAsyncCompletions:
        async def create(self, **kwargs):
            calls["oa"] += 1
            return SimpleNamespace(
                id="chatcmpl_1",
                model=kwargs["model"],
                choices=[
                    SimpleNamespace(
                        index=0,
                        finish_reason="tool_calls",
                        message=SimpleNamespace(
                            role="assistant",
                            content=None,
                            refusal=None,
                            tool_calls=[
                                SimpleNamespace(
                                    id="call_1",
                                    type="function",
                                    function=SimpleNamespace(name="refund", arguments='{"usd": 10}'),
                                )
                            ],
                            function_call=None,
                        ),
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=12, completion_tokens=8),
            )

    oa = wrap_openai(SimpleNamespace(chat=SimpleNamespace(completions=FakeAsyncCompletions())))
    with trace_run("oa_async", store) as tr_oa:
        resp = await oa.chat.completions.create(model="gpt-test", messages=[{"role": "user", "content": "refund"}])
        tr_oa.final_output = resp.choices[0].message.tool_calls[0].function.name

    _, rep_resp = await areplay_trace(
        store,
        tr_oa.id,
        lambda: oa.chat.completions.create(model="gpt-test", messages=[{"role": "user", "content": "refund"}]),
    )
    assert calls["oa"] == 1
    assert rep_resp.choices[0].finish_reason == "tool_calls"
    assert rep_resp.choices[0].message.tool_calls[0].function.name == "refund"
    assert rep_resp.choices[0].message.tool_calls[0].function.arguments == '{"usd": 10}'
    store.close()


# ---- C5: httpx transport blocks live POST on replay hit AND miss ----
def test_c5_httpx_strict_replay_blocks_live_requests(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c5.db")
    hits = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        hits["n"] += 1
        return httpx.Response(201, json={"created": True, "body": req.content.decode("utf-8")})

    client = instrument_httpx_client(httpx.Client(transport=httpx.MockTransport(handler)))
    with trace_run("http_rec", store) as tr:
        r = client.post("https://api.example.test/refunds", json={"usd": 50})
        tr.final_output = r.json()
    assert hits["n"] == 1

    # Replay matching POST -> returns recorded 201 JSON with 0 live requests.
    _, rep = replay_trace(store, tr.id, lambda: client.post("https://api.example.test/refunds", json={"usd": 50}).json())
    assert rep["created"] is True
    assert hits["n"] == 1

    # Replay changed POST body -> raises ReplayMissError with 0 live requests.
    with pytest.raises(ReplayMissError):
        replay_trace(store, tr.id, lambda: client.post("https://api.example.test/refunds", json={"usd": 500}).json())
    assert hits["n"] == 1
    store.close()


# ---- C6: Swallowed ReplayMissError & skipped safety-check spans fail at exit ----
def test_c6_swallowed_miss_and_skipped_span_fail_closed(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c6.db")

    @trace(name="fraud_check", span_type="state")
    def fraud_check(user: str) -> bool:
        return True

    @trace(name="pay", span_type="tool")
    def pay(user: str) -> str:
        return f"paid:{user}"

    with trace_run("payments", store) as tr:
        assert fraud_check("alice")
        tr.final_output = pay("alice")

    # 1. Agent swallows ReplayMissError with `except Exception:` -> trace_run MUST still fail!
    def swallowing_agent() -> str:
        try:
            fraud_check("bob")
        except Exception:
            pass
        return "pretended ok"

    with pytest.raises(ReplayVerificationError, match="swallowed|miss"):
        replay_trace(store, tr.id, swallowing_agent)

    # 2. Agent skips fraud_check completely -> unused recorded span MUST fail!
    with pytest.raises(ReplayVerificationError, match="unexecuted"):
        replay_trace(store, tr.id, lambda: pay("alice"))
    store.close()


# ---- C7: ThreadPoolExecutor context propagation + async replay_trace ----
def test_c7_thread_pool_and_async_replay_trace(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c7.db")
    calls = {"n": 0}

    @trace(name="worker_tool", span_type="tool")
    def worker_tool(x: int) -> int:
        calls["n"] += 1
        return x * 10

    with trace_run("threaded", store) as tr:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fut = submit_traced(pool, worker_tool, 7)
            tr.final_output = fut.result()
    assert calls["n"] == 1

    def rerun() -> int:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            return submit_traced(pool, worker_tool, 7).result()

    _, out = replay_trace(store, tr.id, rerun)
    assert out == 70
    assert calls["n"] == 1

    # Sync replay_trace() must await an async agent function when no loop is running.
    @trace(name="async_step", span_type="tool")
    async def async_step(x: int) -> int:
        return x + 1

    async def async_agent() -> int:
        return await async_step(41)

    with trace_run("async_rec", store) as atr:
        atr.final_output = asyncio.run(async_agent())
    _, a_out = replay_trace(store, atr.id, async_agent)
    assert a_out == 42
    store.close()


# ---- C8: Leaf agents replay strictly without running live ----
def test_c8_leaf_agent_replays_strictly_even_when_siblings_have_children(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c8.db")
    leaf_calls = {"n": 0}

    @trace(name="sub_step", span_type="tool")
    def sub_step() -> str:
        return "sub"

    @trace(name="parent_agent", span_type="agent")
    def parent_agent() -> str:
        return sub_step()

    @trace(name="leaf_agent", span_type="agent")
    def leaf_agent() -> str:
        leaf_calls["n"] += 1
        return "side_effect_done"

    with trace_run("c8", store) as tr:
        tr.final_output = (parent_agent(), leaf_agent())
    assert leaf_calls["n"] == 1

    _, out = replay_trace(store, tr.id, lambda: (parent_agent(), leaf_agent()))
    assert out == ("sub", "side_effect_done")
    assert leaf_calls["n"] == 1
    store.close()


# ---- C9: Fork by call path survives skipped parent children & reordered gather ----
async def test_c9_fork_call_path_survives_parent_replay_and_reordered_gather(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c9.db")
    calls = {"a1": 0, "a2": 0, "target": 0, "b": 0, "c": 0}

    @trace(name="a1", span_type="tool")
    def a1() -> str:
        calls["a1"] += 1
        return "1"

    @trace(name="a2", span_type="tool")
    def a2() -> str:
        calls["a2"] += 1
        return "2"

    @trace(name="parent_a", span_type="agent")
    def parent_a() -> str:
        return a1() + a2()

    @trace(name="target", span_type="tool")
    def target() -> str:
        calls["target"] += 1
        return "target_out"

    with trace_run("seq_fork", store) as tr:
        tr.final_output = parent_a() + ":" + target()

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    target_sp = next(s for s in detail.spans if s.name == "target")

    # Fork at target: parent_a replays directly (skipping a1 & a2), target STILL runs live!
    _, out = replay_trace(
        store,
        tr.id,
        lambda: parent_a() + ":" + target(),
        fork_from_span_id=target_sp.id,
    )
    assert out == "12:target_out"
    assert calls["a1"] == 1 and calls["a2"] == 1
    assert calls["target"] == 2

    # Concurrent gather: record b then c, replay with c starting before b while forking at c!
    first_flag = {"swap": False}

    @trace(name="b", span_type="tool")
    async def branch_b() -> str:
        calls["b"] += 1
        if first_flag["swap"]:
            await asyncio.sleep(0.03)
        else:
            await asyncio.sleep(0.01)
        return "B"

    @trace(name="c", span_type="tool")
    async def branch_c() -> str:
        calls["c"] += 1
        if first_flag["swap"]:
            await asyncio.sleep(0.005)
        else:
            await asyncio.sleep(0.03)
        return "C"

    @trace(name="gather_root", span_type="agent")
    async def gather_root() -> tuple[str, str]:
        return await asyncio.gather(branch_b(), branch_c())

    with trace_run("gather_rec", store) as gtr:
        gtr.final_output = list(await gather_root())

    gdetail = store.get_trace_detail(gtr.id)
    assert gdetail is not None
    c_sp = next(s for s in gdetail.spans if s.name == "c")

    first_flag["swap"] = True
    _, gout = await areplay_trace(store, gtr.id, gather_root, fork_from_span_id=c_sp.id)
    assert gout == ["B", "C"]
    assert calls["b"] == 1  # b replayed!
    assert calls["c"] == 2  # c forked live!

    # Swapped LAUNCH order in asyncio.gather(branch_c(), branch_b()): b still replays, c still forks!
    @trace(name="gather_root", span_type="agent")
    async def gather_swapped() -> list[str]:
        return list(await asyncio.gather(branch_c(), branch_b()))

    _, gout2 = await areplay_trace(store, gtr.id, gather_swapped, fork_from_span_id=c_sp.id)
    assert gout2 == ["C", "B"]
    assert calls["b"] == 1  # b still replayed!
    assert calls["c"] == 3  # c forked live again!
    store.close()


# ---- C10 & S4: Missing candidate fails, average cannot hide 1 failing case, tool_call_count/arg ----
def test_c10_s4_eval_gate_rejects_missing_candidate_and_single_failure(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "eval.db")

    @trace(name="issue_refund", span_type="tool")
    def issue_refund(charge_id: str, amount_usd: float) -> str:
        return f"{charge_id}:{amount_usd}"

    with trace_run("b", store, tags=["base"]) as base:
        base.final_output = issue_refund("ch_902", 99.0)

    # Double-refund candidate must fail tool_call_count == 1.
    with trace_run("dbl", store, tags=["double_refund"]) as dbl:
        issue_refund("ch_902", 99.0)
        dbl.final_output = issue_refund("ch_902", 99.0)

    # 10x refund and wrong-charge candidates must fail tool_arg_equals.
    with trace_run("tenx", store, tags=["tenx_refund"]) as tenx:
        tenx.final_output = issue_refund("ch_902", 990.0)
    with trace_run("wrongch", store, tags=["wrong_charge"]) as wrongch:
        wrongch.final_output = issue_refund("ch_other", 99.0)

    for tag, rule in [
        ("tenx_refund", DeterministicRule(kind="tool_arg_equals", value={"tool": "issue_refund", "arg": "amount_usd", "equals": 99.0})),
        ("wrong_charge", DeterministicRule(kind="tool_arg_equals", value={"tool": "issue_refund", "arg": "charge_id", "equals": "ch_902"})),
    ]:
        s = EvalSuite(
            name=f"mut-{tag}",
            agent_name="b",
            fail_below=0.50,
            cases=[EvalCase(id=tag, name=tag, baseline_tag="base", candidate_tag=tag, rules=[rule])],
        )
        assert run_eval_suite(store, s).passed_gate is False

    # Missing candidate tag MUST fail (never fall back to grading baseline!).
    missing_suite = EvalSuite(
        name="missing",
        agent_name="b",
        fail_below=0.5,
        cases=[EvalCase(id="m", name="missing", baseline_tag="base", candidate_tag="does_not_exist")],
    )
    run_miss = run_eval_suite(store, missing_suite)
    assert run_miss.passed_gate is False
    assert run_miss.results[0].assertions[0].kind == "candidate_exists"

    # 1 failing case out of 2 MUST fail overall gate even if average >= fail_below (S4).
    mixed_suite = EvalSuite(
        name="mixed",
        agent_name="b",
        fail_below=0.50,
        cases=[
            EvalCase(
                id="ok",
                name="ok",
                baseline_tag="base",
                candidate_tag="base",
                rules=[DeterministicRule(kind="tool_call_count", value={"tool": "issue_refund", "equals": 1})],
            ),
            EvalCase(
                id="bad",
                name="double",
                baseline_tag="base",
                candidate_tag="double_refund",
                rules=[DeterministicRule(kind="tool_call_count", value={"tool": "issue_refund", "equals": 1})],
            ),
        ],
    )
    run_mixed = run_eval_suite(store, mixed_suite)
    assert run_mixed.overall_score >= 0.50
    assert run_mixed.passed_gate is False
    store.close()


# ---- C11 & C12: Centralized DB scrubbing, `@` passwords, query strings, O(n) URL redactor ----
def test_c11_c12_scrubbing_and_linear_url_perf(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "scrub.db")

    @dataclass
    class SecretConfig:
        api_key: str
        db_url: str

    @trace(name="cfg_fn", span_type="tool")
    def cfg_fn(cfg: SecretConfig) -> str:
        raise RuntimeError(f"failed on postgres://admin:p@ss@db.host/app?api_key=leak999")

    with pytest.raises(RuntimeError):
        with trace_run("s", store):
            cfg_fn(SecretConfig(api_key="my-secret-val", db_url="postgres://u:pa@ss@h/db"))

    saved_span = store.get_spans(store.list_traces()[0].id)[0]
    raw_dump = json.dumps(saved_span.model_dump())
    assert "my-secret-val" not in raw_dump
    assert "p@ss" not in raw_dump
    assert "pa@ss" not in raw_dump
    assert "leak999" not in raw_dump
    assert "postgres://admin:[REDACTED]@db.host/app?api_key=[REDACTED]" in saved_span.error

    # C12: 80 KB of letters MUST finish in well under 0.1s (was 5.4s quadratic regex!).
    huge = "a" * 80_000
    t0 = time.perf_counter()
    assert scrub_text(huge) == huge
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.1, f"URL scrubber took {elapsed:.3f}s on 80 KB input"
    store.close()


# ---- C13, S8, M3, C14: HTTP proxy works (not 422!), MCP proxy strict default + batch ----
def test_c13_c14_m3_proxies_strict_and_working(tmp_path: Path, monkeypatch) -> None:
    store = TraceStore(tmp_path / "proxy.db")

    # C14: MCP defaults to strict_hash and returns JSON-RPC error -32001 on miss (no forward!).
    rec = MCPProxySession(store, server_name="fs")
    rec.handle_client_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "delete_file", "arguments": {"path": "/tmp/scratch"}}}
    )
    rec.handle_server_message({"jsonrpc": "2.0", "id": 1, "result": {"deleted": "/tmp/scratch"}})
    tr = rec.finalize()

    rep = MCPProxySession(store, server_name="fs", replay_trace_id=tr.id)
    assert rep.replay_mode == "strict_hash"
    fwd, reply = rep.handle_client_message(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "delete_file", "arguments": {"path": "/prod/db"}}}
    )
    assert fwd is None
    assert reply is not None and reply["error"]["code"] == -32001

    # M3: JSON-RPC batch list handled cleanly without crashing.
    b_fwd, b_rep = rep.handle_client_message(
        [
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "delete_file", "arguments": {"path": "/tmp/scratch"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "delete_file", "arguments": {"path": "/prod/db"}}},
        ]
    )
    assert b_fwd is None
    assert isinstance(b_rep, list) and len(b_rep) == 2
    assert b_rep[0]["result"]["deleted"] == "/tmp/scratch"
    assert b_rep[1]["error"]["code"] == -32001

    # C13: create_http_proxy_app forwards request without HTTP 422!
    import agent_replay.proxy as proxy_mod

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def request(self, method, url, headers=None, content=None):
            return httpx.Response(200, json={"proxied": True, "url": url})

    monkeypatch.setattr(proxy_mod.httpx, "AsyncClient", FakeAsyncClient)
    proxy_app = create_http_proxy_app("https://upstream.test", store)
    pclient = TestClient(proxy_app)
    res = pclient.post("/v1/chat/completions", json={"model": "demo", "messages": []})
    assert res.status_code == 200, res.text
    assert res.json()["proxied"] is True

    # S8: cli http-proxy refuses 0.0.0.0 without API token.
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    cli_res = CliRunner().invoke(cli_app, ["http-proxy", "--target", "https://example.com", "--host", "0.0.0.0"])
    assert cli_res.exit_code != 0
    assert "Refusing to bind non-loopback" in cli_res.output
    store.close()


# ---- S1 & S2: Exceptions, Enum, Pydantic alias/extra, init=False dataclass, __ar__, redacted ----
class Color(Enum):
    BLUE = "blue"


class AliasModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)
    user_name: str = Field(alias="userName")


@dataclass
class InitFalseDC:
    x: int
    doubled: int = field(init=False)

    def __post_init__(self) -> None:
        self.doubled = self.x * 2


class StatusError(Exception):
    def __init__(self, message: str, status_code: int = 500) -> None:
        self.status_code = status_code
        super().__init__(message)


def test_s1_s2_faithful_exceptions_and_types(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "s1s2.db")

    # KeyError without doubled quotes, OSError errno, JSONDecodeError, custom status_code
    @trace(name="kerr", span_type="tool")
    def kerr() -> None:
        raise KeyError("missing_key")

    @trace(name="jerr", span_type="tool")
    def jerr() -> None:
        json.loads("{bad")

    @trace(name="fnf", span_type="tool")
    def fnf() -> None:
        raise FileNotFoundError(2, "No such file", "/tmp/x")

    @trace(name="serr", span_type="tool")
    def serr() -> None:
        raise StatusError("rate limited", status_code=429)

    for fn, exc_cls, check in [
        (kerr, KeyError, lambda e: e.args == ("missing_key",)),
        (jerr, json.JSONDecodeError, lambda e: e.pos == 1),
        (fnf, FileNotFoundError, lambda e: e.errno == 2 and e.filename == "/tmp/x"),
        (serr, StatusError, lambda e: e.status_code == 429),
    ]:
        with pytest.raises(exc_cls):
            with trace_run("exc", store):
                fn()
        tid = store.list_traces()[0].id
        with pytest.raises(exc_cls) as exc_info:
            replay_trace(store, tid, fn)
        assert check(exc_info.value)

    # Enum, Pydantic alias + extra, init=False dataclass, literal "__ar__" key
    @trace(name="rich", span_type="tool")
    def rich() -> dict:
        return {
            "color": Color.BLUE,
            "model": AliasModel(userName="alice", extra_field="kept"),
            "dc": InitFalseDC(5),
            "raw": {"__ar__": "tuple", "v": [1, 2]},
        }

    with trace_run("rich_tr", store) as rtr:
        rtr.final_output = "ok"
        orig = rich()
    assert orig["dc"].doubled == 10

    _, rep = replay_trace(store, rtr.id, rich)
    assert rep["color"] is Color.BLUE
    assert isinstance(rep["model"], AliasModel)
    assert rep["model"].user_name == "alice"
    assert rep["model"].model_extra == {"extra_field": "kept"}
    assert isinstance(rep["dc"], InitFalseDC) and rep["dc"].doubled == 10
    assert rep["raw"] == {"__ar__": "tuple", "v": [1, 2]}

    # Returning a dict with a secret key refuses silent "[REDACTED]" replay.
    @trace(name="tok_ret", span_type="tool")
    def tok_ret() -> dict:
        return {"token": "super-secret-xyz"}

    with trace_run("tok_tr", store) as ttr:
        ttr.final_output = tok_ret()
    with pytest.raises(UnreplayableValueError):
        replay_trace(store, ttr.id, tok_ret)
    store.close()


# ---- S3: Cross-process deterministic set hashing ----
def test_s3_cross_process_set_hashing() -> None:
    code = (
        "from agent_replay.scrubber import canonical_hash; "
        "print(canonical_hash('fn', {'tags': {'alpha', 'beta', 'gamma', 'delta'}}))"
    )
    h1 = subprocess.check_output(
        [sys.executable, "-c", code],
        env={"PYTHONHASHSEED": "111", "PYTHONPATH": "src"},
        text=True,
    ).strip()
    h2 = subprocess.check_output(
        [sys.executable, "-c", code],
        env={"PYTHONHASHSEED": "999", "PYTHONPATH": "src"},
        text=True,
    ).strip()
    assert h1 == h2


# ---- S5: Cassette export -> replay directly from JSON file ----
def test_s5_cassette_export_and_direct_replay(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "cs.db")
    calls = {"n": 0}

    @trace(name="add", span_type="tool")
    def add(a: int, b: int) -> int:
        calls["n"] += 1
        return a + b

    with trace_run("calc", store) as tr:
        tr.final_output = add(2, 3)

    cassette_path = tmp_path / "calc.json"
    cs = store.export_cassette(tr.id, name="calc")
    cassette_path.write_text(json.dumps(cs.model_dump()), encoding="utf-8")
    store.close()

    _, out = replay_cassette(cassette_path, lambda: add(2, 3))
    assert out == 5
    assert calls["n"] == 1


# ---- S7, S8, M1, M2: API auth on /docs, non-ASCII token, Host check, bad OTLP atomic 400, size cap ----
def test_s7_s8_m1_m2_api_security_and_otlp_validation(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "api.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    monkeypatch.setenv("AGENT_REPLAY_API_TOKEN", "secret-tok")
    close_all_stores()
    client = TestClient(app)

    # M1: /docs, /redoc, /openapi.json require auth when token is set.
    assert client.get("/docs").status_code == 401
    assert client.get("/redoc").status_code == 401
    assert client.get("/openapi.json").status_code == 401

    # M2: Non-ASCII API key returns 401 (never 500!).
    assert client.get("/api/traces", headers={b"x-api-key": "pässwörd".encode("latin-1")}).status_code == 401

    # S7: Bad OTLP returns 400 and leaves ZERO partial traces in DB.
    bad_otlp = {"resourceSpans": [{"scopeSpans": [{"spans": [{"spanId": "1", "startTimeUnixNano": "not_an_int"}]}]}]}
    res_bad = client.post("/v1/traces", json=bad_otlp, headers={"X-API-Key": "secret-tok"})
    assert res_bad.status_code == 400
    assert client.get("/api/traces", headers={"X-API-Key": "secret-tok"}).json() == []

    # S7: Body size cap returns 413.
    monkeypatch.setenv("AGENT_REPLAY_MAX_BODY_BYTES", "128")
    res_big = client.post("/v1/traces", content="x" * 512, headers={"X-API-Key": "secret-tok", "Content-Type": "application/json"})
    assert res_big.status_code == 413
    monkeypatch.delenv("AGENT_REPLAY_MAX_BODY_BYTES", raising=False)

    # S8: Unauthenticated mode rejects foreign Host header (DNS rebinding guard).
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    res_host = client.get("/api/traces", headers={"Host": "evil.attacker.example"})
    assert res_host.status_code == 400
    assert client.get("/api/traces", headers={"Host": "127.0.0.1:8000"}).status_code == 200
    close_all_stores()


# ---- M4, M5, M6: Generator rejection, report footer version, honest snapshot preview ----
def test_m4_m5_m6_generators_report_footer_and_snapshot_text(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "minor.db")

    @trace(name="gen_fn", span_type="tool")
    def gen_fn():
        yield 1
        yield 2

    with pytest.raises(UnreplayableValueError):
        with trace_run("gen", store):
            list(gen_fn())

    @trace(name="fetch", span_type="retrieval")
    def fetch() -> dict:
        return {"text": "hello"}

    with trace_run("rpt", store) as tr:
        tr.final_output = fetch()
    detail = store.get_trace_detail(tr.id)
    assert detail is not None

    # M5: report footer shows actual __version__ and never claims "$0.00 actual cost".
    html_out = render_trace_html_report(detail)
    assert f"AgentReplay v{__version__}" in html_out
    assert "v3.0" not in html_out
    assert "Actual cost on Gemini Free Tier: $0.00" not in html_out

    # M6: snapshot preview never invents counterfactual consequences.
    snap = fork_trace_snapshot(store, tr.id, chaos_rules=[ChaosRule(target_name="fetch", fault="truncate_json")])
    assert "would fail" not in json.dumps(snap.trace.final_output)
    assert snap.trace.final_output.get("preview_only") is True
    store.close()
