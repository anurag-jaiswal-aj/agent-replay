from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent_replay import TraceStore, __version__, trace, trace_run, wrap_gemini, wrap_openai
from agent_replay.api import _cors_origins, app
from agent_replay.evals import (
    compute_pass_at_k,
    render_eval_markdown,
    run_eval_suite_trials,
    summarize_trials,
)
from agent_replay.models import DeterministicRule, EvalCase, EvalSuite
from typer.testing import CliRunner
from agent_replay.cli import app as cli_app
from agent_replay.llm_retry import call_with_backoff
from agent_replay.routers.deps import close_all_stores, get_store
from agent_replay.runner import run_target_agent
from agent_replay.tracer import ReplayContext


def test_store_pool_reuses_connection_and_cors_has_no_wildcard(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "pool.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    close_all_stores()
    s1 = get_store()
    s2 = get_store()
    assert s1 is s2
    close_all_stores()

    monkeypatch.delenv("AGENT_REPLAY_CORS_ORIGINS", raising=False)
    assert "*" not in _cors_origins()
    monkeypatch.setenv("AGENT_REPLAY_CORS_ORIGINS", "https://example.com, *")
    assert _cors_origins() == ["https://example.com"]


async def test_replay_context_concurrent_branches_no_race(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "race.db")
    calls = {"a": 0, "b": 0, "c": 0}

    @trace(name="a", span_type="tool")
    async def step_a() -> str:
        calls["a"] += 1
        return "A"

    @trace(name="b", span_type="tool")
    async def step_b() -> str:
        await asyncio.sleep(0.01)
        calls["b"] += 1
        return "B"

    @trace(name="c", span_type="tool")
    async def step_c() -> str:
        await asyncio.sleep(0.01)
        calls["c"] += 1
        return "C"

    @trace(name="root", span_type="agent")
    async def root() -> tuple[str, str, str]:
        ra = await step_a()
        rb, rc = await asyncio.gather(step_b(), step_c())
        return ra, rb, rc

    with trace_run("par_agent", store) as base:
        base.final_output = await root()

    detail = store.get_trace_detail(base.id)
    assert detail is not None
    step_c_span = next(s for s in detail.spans if s.name == "c")

    # Fork from c: step a & b must still replay from cassette with zero extra calls.
    with trace_run(
        "par_agent",
        store,
        parent_trace_id=base.id,
        fork_from_span_id=step_c_span.id,
        replay=ReplayContext(fixtures=detail.spans, fork_from_seq=step_c_span.seq),
    ) as forked:
        forked.final_output = await root()

    assert calls["a"] == 1
    assert calls["b"] == 1
    assert calls["c"] == 2
    store.close()


def test_call_with_backoff_retries_transient_429() -> None:
    attempts = {"n": 0}

    def flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RuntimeError("HTTP 429 rate limit exceeded")
        return "ok"

    assert call_with_backoff(flaky, max_attempts=3, base_delay_s=0.01) == "ok"
    assert attempts["n"] == 3


def test_wrap_openai_and_gemini_generate_content(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "adapters.db")

    class FakeOpenAICompletions:
        def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="openai reply"))],
                usage=SimpleNamespace(prompt_tokens=21, completion_tokens=9),
            )

    oa = wrap_openai(SimpleNamespace(chat=SimpleNamespace(completions=FakeOpenAICompletions())))
    with trace_run("oa_agent", store) as tr1:
        r = oa.chat.completions.create(model="gpt-test", messages=[{"role": "user", "content": "hi"}])
        tr1.final_output = r.choices[0].message.content
    d1 = store.get_trace_detail(tr1.id)
    assert d1 is not None and d1.spans[0].tokens_in == 21 and d1.spans[0].tokens_out == 9

    class FakeGeminiModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(
                text="classic gemini reply",
                usage_metadata=SimpleNamespace(prompt_token_count=15, candidates_token_count=6),
            )

    gm = wrap_gemini(SimpleNamespace(models=FakeGeminiModels()))
    with trace_run("gm_agent", store) as tr2:
        r2 = gm.models.generate_content(model="gemini-3.5-flash-lite", contents="hello")
        tr2.final_output = r2.text
    d2 = store.get_trace_detail(tr2.id)
    assert d2 is not None and d2.spans[0].tokens_in == 15 and d2.spans[0].tokens_out == 6
    store.close()


def test_external_agent_runner_and_pass_at_k(tmp_path: Path) -> None:
    agent_file = tmp_path / "ext_agent.py"
    agent_file.write_text(
        """
from agent_replay import trace

@trace(name="ext_lookup", span_type="tool")
def ext_lookup(topic: str) -> str:
    return f"fact:{topic}"

@trace(name="ext_root", span_type="agent")
def my_agent(topic: str) -> str:
    return ext_lookup(topic).upper()
""",
        encoding="utf-8",
    )
    store = TraceStore(tmp_path / "ext.db")
    detail, out = run_target_agent(f"{agent_file}:my_agent", store, kwargs={"topic": "raft"})
    assert out == "FACT:RAFT"
    assert detail.trace.span_count == 2

    # Unbiased pass@k checks
    assert compute_pass_at_k(5, 0, 3) == 0.0
    assert compute_pass_at_k(5, 5, 1) == 1.0
    assert 0.5 < compute_pass_at_k(4, 2, 2) < 1.0
    stats = summarize_trials([0.9, 0.8, 0.4], [100.0, 200.0, 500.0], pass_threshold=0.75)
    assert stats["n"] == 3 and stats["pass_at_k"] == 1.0 and stats["p50_ms"] == 200.0
    store.close()


def test_v4_health_version(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT_REPLAY_DB", str(tmp_path / "h.db"))
    close_all_stores()
    client = TestClient(app)
    assert client.get("/api/health").json()["version"] == __version__
    close_all_stores()


def test_run_eval_suite_trials_pass_at_k_and_cli(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = tmp_path / "trials.db"
    store = TraceStore(db_file)

    @trace(name="lookup_step", span_type="tool")
    def lookup_step(q: str) -> str:
        return f"result for {q} source: KB-101"

    with trace_run("trial_agent", store, version_tag="baseline", tags=["base"]) as tr:
        tr.final_output = lookup_step("refund")

    suite = EvalSuite(
        name="trials-test",
        agent_name="trial_agent",
        use_judge=False,
        fail_below=0.75,
        cases=[
            EvalCase(
                id="c1",
                name="has_tool_and_citation",
                baseline_tag="base",
                candidate_tag="base",
                rules=[
                    DeterministicRule(kind="required_tool", value="lookup_step"),
                    DeterministicRule(kind="citation_required", value=True),
                ],
            )
        ],
    )
    run, summary = run_eval_suite_trials(store, suite, trials=3, fail_below=0.75)
    assert run.passed_gate is True
    assert summary["trials"] == 3
    assert summary["overall"]["n"] == 3
    assert summary["overall"]["pass_at_1"] == 1.0
    assert summary["overall"]["pass_at_k"] == 1.0
    assert summary["overall"]["p50_ms"] >= 0.0
    md = render_eval_markdown(run, trial_summary=summary)
    assert "Multi-Trial Statistics (n=3)" in md
    assert "pass@3" in md

    suite_file = tmp_path / "suite.yaml"
    suite_file.write_text(
        """
name: cli-trials-suite
agent_name: trial_agent
fail_below: 0.75
use_judge: false
cases:
  - id: c1
    name: has_lookup
    baseline_tag: base
    candidate_tag: base
    rules:
      - kind: required_tool
        value: lookup_step
""",
        encoding="utf-8",
    )
    report_file = tmp_path / "report.md"
    result = CliRunner().invoke(
        cli_app,
        ["eval", str(suite_file), "--db", str(db_file), "--trials", "3", "--report", str(report_file)],
    )
    assert result.exit_code == 0, result.output
    assert "Multi-Trial Summary (n=3)" in result.output
    assert "Multi-Trial Statistics (n=3)" in report_file.read_text(encoding="utf-8")
    store.close()
