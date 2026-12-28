"""Regression tests for all v4.7.1 freeze-gate fixes from Gemini Neon's full static audit."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_replay import (
    ReplayMissError,
    TraceStore,
    UnreplayableValueError,
    ingest_otlp_json,
    instrument_httpx_client,
    replay_trace,
    trace,
    trace_run,
    wrap_gemini,
    wrap_openai,
)
from agent_replay.api import _extract_hostname, app
from agent_replay.evals import run_eval_suite
from agent_replay.llm_retry import call_with_backoff
from agent_replay.models import EvalCase, EvalSuite
from agent_replay.proxy import create_http_proxy_app
from agent_replay.runner import load_target_callable
from agent_replay.scrubber import canonical_hash
from agent_replay.tools import safe_eval_math, tool_github_repo_stats


def test_v471_integrations_fork_and_override_execute_properly(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "integ_fork.db")

    # 1. httpx fork runs live and override returns override response
    hits = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        hits["n"] += 1
        return httpx.Response(200, text=f"live-{hits['n']}")

    client = instrument_httpx_client(httpx.Client(transport=httpx.MockTransport(handler)))
    with trace_run("app", store) as tr:
        assert client.get("https://example.test/x").text == "live-1"
    sp = store.get_spans(tr.id)[0]

    _, resp_fork = replay_trace(store, tr.id, lambda: client.get("https://example.test/x"), fork_from_span_id=sp.id)
    assert hits["n"] == 2 and resp_fork.text == "live-2"

    _, resp_ov = replay_trace(
        store,
        tr.id,
        lambda: client.get("https://example.test/x"),
        fork_from_span_id=sp.id,
        span_overrides={sp.id: httpx.Response(201, text="override-ok")},
    )
    assert hits["n"] == 2 and resp_ov.status_code == 201 and resp_ov.text == "override-ok"

    # 2. Gemini wrap fork runs live & override replaces output
    g_hits = {"n": 0}

    class FakeModels:
        def generate_content(self, **kwargs):
            g_hits["n"] += 1
            return SimpleNamespace(text=f"gem-{g_hits['n']}", usage_metadata=None)

    gclient = wrap_gemini(SimpleNamespace(models=FakeModels()))
    with trace_run("gem", store) as gtr:
        assert gclient.models.generate_content(model="gemini-3.5-flash-lite", contents="hi").text == "gem-1"
    gsp = store.get_spans(gtr.id)[0]
    _, g_fork = replay_trace(
        store,
        gtr.id,
        lambda: gclient.models.generate_content(model="gemini-3.5-flash-lite", contents="hi"),
        fork_from_span_id=gsp.id,
    )
    assert g_hits["n"] == 2 and g_fork.text == "gem-2"
    _, g_ov = replay_trace(
        store,
        gtr.id,
        lambda: gclient.models.generate_content(model="gemini-3.5-flash-lite", contents="hi"),
        fork_from_span_id=gsp.id,
        span_overrides={gsp.id: {"text": "gem-ov"}},
    )
    assert g_hits["n"] == 2 and g_ov.text == "gem-ov"

    # 3. OpenAI wrap fork runs live
    o_hits = {"n": 0}

    class FakeCompletions:
        def create(self, **kwargs):
            o_hits["n"] += 1
            return SimpleNamespace(
                id=f"c{o_hits['n']}",
                model="gpt-test",
                choices=[SimpleNamespace(index=0, finish_reason="stop", message=SimpleNamespace(role="assistant", content=f"oa-{o_hits['n']}", refusal=None, tool_calls=None, function_call=None))],
                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
            )

    oclient = wrap_openai(SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())))
    with trace_run("oa", store) as otr:
        assert oclient.chat.completions.create(model="gpt-test", messages=[]).choices[0].message.content == "oa-1"
    osp = store.get_spans(otr.id)[0]
    _, o_fork = replay_trace(
        store,
        otr.id,
        lambda: oclient.chat.completions.create(model="gpt-test", messages=[]),
        fork_from_span_id=osp.id,
    )
    assert o_hits["n"] == 2 and o_fork.choices[0].message.content == "oa-2"
    store.close()


def test_v471_playground_fork_allows_prompt_and_model_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_replay.research_agent as ra
    import agent_replay.routers.playground as pg_router

    async def fake_wiki(query: str, limit: int = 2) -> dict:
        return {"query": query, "documents": [{"source": "wikipedia:FastAPI", "url": "https://en.wikipedia.org/wiki/FastAPI", "text": "FastAPI framework."}]}

    async def fake_gh(repo: str) -> dict:
        return {"repo": repo, "stars": 100, "url": f"https://github.com/{repo}"}

    monkeypatch.setattr(pg_router, "load_env_if_needed", lambda: None)
    monkeypatch.setattr(ra, "tool_wikipedia_search", fake_wiki)
    monkeypatch.setattr(ra, "tool_github_repo_stats", fake_gh)
    monkeypatch.setattr(ra, "tool_arxiv_search", fake_wiki)
    monkeypatch.setattr(ra, "tool_hackernews_search", fake_wiki)
    monkeypatch.setenv("AGENT_REPLAY_DB", str(tmp_path / "pg.db"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    c = TestClient(app)
    r1 = c.post("/api/playground/run", json={"question": "What is FastAPI?", "system_prompt": "Prompt A"})
    assert r1.status_code == 200
    tid = r1.json()["trace"]["id"]
    synth_id = next(s["id"] for s in r1.json()["spans"] if s["name"] == "synthesize_answer")
    r2 = c.post(
        "/api/playground/fork",
        json={"source_trace_id": tid, "fork_from_span_id": synth_id, "system_prompt": "Prompt B", "model": "gemini-3.1-flash-lite"},
    )
    assert r2.status_code == 200, r2.text


def test_v471_secret_leaks_json_bytes_and_otlp_events_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "leaks.db"
    store = TraceStore(db_path)

    @trace(name="get_blob")
    def get_blob() -> bytes:
        return b'{"api_key": "SUPER_SECRET_1", "password": "pw1"}'

    with trace_run("app", store) as tr:
        get_blob()

    ingest_otlp_json(
        store,
        {
            "resourceSpans": [
                {
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": "t1",
                                    "spanId": "s1",
                                    "name": "auth",
                                    "events": [
                                        {
                                            "name": "evt",
                                            "attributes": [
                                                {"key": "client_secret", "value": {"stringValue": "SUPER_SECRET_2"}}
                                            ],
                                        }
                                    ],
                                }
                            ]
                        }
                    ]
                }
            ]
        },
    )

    raw = "\n".join(str(r) for r in sqlite3.connect(db_path).execute("SELECT output_json, metadata_json FROM spans"))
    assert "SUPER_SECRET_1" not in raw
    assert "SUPER_SECRET_2" not in raw
    assert "pw1" not in raw

    with pytest.raises(UnreplayableValueError):
        replay_trace(store, tr.id, get_blob)
    store.close()


def test_v471_httpx_sequential_reordering_raises_replay_miss(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "order.db")
    client = instrument_httpx_client(
        httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="ok")))
    )
    with trace_run("app", store) as tr:
        client.get("https://example.test/check/1")
        client.post("https://example.test/refund/1")

    with pytest.raises(ReplayMissError, match="order violation"):
        replay_trace(
            store,
            tr.id,
            lambda: (
                client.post("https://example.test/refund/1"),
                client.get("https://example.test/check/1"),
            ),
        )
    store.close()


async def test_v471_tools_cycle_bound_method_retry_ipv6_otlp_evals_runner_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Path traversal rejected in GitHub tool; Overflow/complex raise ValueError
    assert "error" in await tool_github_repo_stats("../users")
    assert "error" in await tool_github_repo_stats("owner/..")
    with pytest.raises(ValueError):
        safe_eval_math("10**308 * 10")
    with pytest.raises(ValueError):
        safe_eval_math("(-1)**0.5")

    # 2. Cyclic return value does not RecursionError
    store = TraceStore(tmp_path / "misc.db")

    @trace(name="cyc")
    def cyc():
        d: dict = {}
        d["self"] = d
        return d

    with trace_run("c", store):
        res = cyc()
        assert res["self"] is res

    # 3. Bound method hashing includes self
    class Svc:
        def __init__(self, t: str) -> None:
            self.t = t

        def run(self) -> str:
            return self.t

    assert canonical_hash("op", Svc("alice").run) != canonical_hash("op", Svc("bob").run)

    # 4. llm_retry does not retry permanent "generateContent" error
    attempts = {"n": 0}

    def fail_permanent():
        attempts["n"] += 1
        raise RuntimeError("generateContent: invalid argument")

    with pytest.raises(RuntimeError, match="generateContent"):
        call_with_backoff(fail_permanent, max_attempts=3, base_delay_s=0.01)
    assert attempts["n"] == 1

    # 5. IPv6 Host trailing garbage rejected
    assert _extract_hostname("[::1]evil.com") == "[::1]evil.com"
    assert _extract_hostname("[::1]:8000") == "[::1]"

    # 6. Deeply nested OTLP value raises ValueError (HTTP 400), not RecursionError
    nested: dict = {"stringValue": "leaf"}
    for _ in range(40):
        nested = {"arrayValue": {"values": [nested]}}
    with pytest.raises(ValueError, match="depth exceeded"):
        ingest_otlp_json(
            store,
            {"resourceSpans": [{"scopeSpans": [{"spans": [{"traceId": "t", "spanId": "s", "name": "n", "attributes": [{"key": "k", "value": nested}]}]}]}]},
        )

    # 7. Missing baseline_tag sets trajectory_score = 0.0
    with trace_run("ev", store, version_tag="cand"):
        pass
    suite = EvalSuite(
        name="miss_base",
        agent_name="ev",
        cases=[EvalCase(id="c1", name="c1", baseline_tag="nonexistent", candidate_tag="cand", rules=[])],
    )
    run = run_eval_suite(store, suite, use_judge=False)
    assert run.results[0].trajectory_score == 0.0

    # 8. runner.py loads PEP 563 dataclass file cleanly via sys.modules registration
    mod_file = tmp_path / "dc_target.py"
    mod_file.write_text(
        "from __future__ import annotations\nfrom dataclasses import dataclass\n"
        "@dataclass\nclass Item:\n    n: int\n"
        "def fn() -> Item:\n    return Item(7)\n"
    )
    fn = load_target_callable(f"{mod_file}:fn")
    assert fn().n == 7

    # 9. http-proxy forwards Authorization when AGENT_REPLAY_API_TOKEN is unset, strips when set
    seen_auth: list[str | None] = []
    upstream_transport = httpx.MockTransport(
        lambda req: (seen_auth.append(req.headers.get("authorization")), httpx.Response(200, json={"ok": True}))[1]
    )
    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_async_client(*a, transport=upstream_transport, **kw),
    )
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    papp = create_http_proxy_app("https://upstream.test", store)
    pc = TestClient(papp)
    assert pc.get("/v1/ping", headers={"Authorization": "Bearer up-key"}).status_code == 200
    assert seen_auth[-1] == "Bearer up-key"

    monkeypatch.setenv("AGENT_REPLAY_API_TOKEN", "proxy-secret")
    assert pc.get("/v1/ping", headers={"Authorization": "Bearer proxy-secret"}).status_code == 200
    assert seen_auth[-1] is None
    store.close()
