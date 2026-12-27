from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agent_replay import TraceStore, trace, trace_run
from agent_replay.chaos import ChaosInjectedError, ChaosInjector
from agent_replay.models import ChaosRule
from agent_replay.replay import diff_traces, fork_trace_snapshot, levenshtein_distance, replay_trace
from agent_replay.scrubber import canonical_hash, scrub_data


def test_secret_scrubber_and_canonical_hash() -> None:
    payload = {
        "api_key": "supersecret123",
        "headers": {"Authorization": "Bearer abcdefghijklmnopqrstuvwxyz123456"},
        "note": "leaked AIzaSyDUMMYKEY12345678901234567890123456",
        "timestamp": "2026-12-27T00:00:00Z",
        "query": "refund",
    }
    cleaned = scrub_data(payload)
    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["headers"]["Authorization"] == "[REDACTED]"
    assert "[REDACTED_GEMINI_KEY]" in cleaned["note"]

    # By default canonical_hash() includes EVERY argument (never silently drops timestamp/request_id).
    h1 = canonical_hash("search", {"query": "refund", "timestamp": "t1", "request_id": "1"})
    h2 = canonical_hash("search", {"query": "refund", "timestamp": "t2", "request_id": "2"})
    assert h1 != h2

    # Callers may explicitly opt into ignoring volatile keys.
    h3 = canonical_hash(
        "search",
        {"query": "refund", "timestamp": "t1", "request_id": "1"},
        volatile_keys={"timestamp", "request_id"},
    )
    h4 = canonical_hash(
        "search",
        {"query": "refund", "timestamp": "t2", "request_id": "2"},
        volatile_keys={"timestamp", "request_id"},
    )
    assert h3 == h4


async def test_async_parallel_span_dag_linkage(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t.db")

    @trace(name="child_a", span_type="tool")
    async def child_a(x: int) -> int:
        await asyncio.sleep(0.01)
        return x + 1

    @trace(name="child_b", span_type="retrieval")
    async def child_b(x: int) -> str:
        await asyncio.sleep(0.01)
        return f"doc-{x}"

    @trace(name="root_agent", span_type="agent")
    async def root(x: int) -> dict:
        a, b = await asyncio.gather(child_a(x), child_b(x))
        return {"a": a, "b": b}

    with trace_run("test_agent", store, input_summary="parallel") as tr:
        tr.final_output = await root(5)

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    by_name = {s.name: s for s in detail.spans}
    assert by_name["child_a"].parent_span_id == by_name["root_agent"].id
    assert by_name["child_b"].parent_span_id == by_name["root_agent"].id
    assert tr.final_output == {"a": 6, "b": "doc-5"}


def test_cassette_replay_and_fork_cost_zero_upstream_calls(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "r.db")
    calls = {"step1": 0, "step2": 0}

    @trace(name="step1", span_type="tool")
    def step1(q: str) -> dict:
        calls["step1"] += 1
        return {"data": q}

    @trace(name="step2", span_type="llm")
    def step2(inp: dict) -> str:
        calls["step2"] += 1
        return f"answer:{inp['data']}"

    with trace_run("fork_agent", store, input_summary="hi") as base:
        base.final_output = step2(step1("hi"))

    assert calls == {"step1": 1, "step2": 1}

    base_detail = store.get_trace_detail(base.id)
    assert base_detail is not None
    step2_span = next(s for s in base_detail.spans if s.name == "step2")

    # Fork from step2: step1 must replay from SQLite (0 live calls!), only step2 runs live.
    forked, out = replay_trace(
        store,
        base.id,
        lambda: step2(step1("hi")),
        fork_from_span_id=step2_span.id,
        version_tag="fork-v2",
    )
    assert out == "answer:hi"
    assert calls == {"step1": 1, "step2": 2}

    d = diff_traces(store, base.id, forked.id)
    assert d.dag_edit_distance == 0
    assert d.similarity_score == 1.0
    assert d.replayed_span_count == 1
    assert d.live_span_count == 1


def test_chaos_injector_and_snapshot_fork(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "c.db")

    @trace(name="fetch", span_type="retrieval")
    def fetch() -> dict:
        return {"documents": [{"text": "Policy text"}]}

    with trace_run("chaos_agent", store) as base:
        base.final_output = fetch()

    # Direct injector fault test
    inj = ChaosInjector([ChaosRule(target_name="fetch", fault="http_500")])
    out = inj.apply("fetch", "retrieval", {"ok": True})
    assert out.raise_error is not None

    # Prompt injection snapshot fork test
    snap = fork_trace_snapshot(
        store,
        base.id,
        chaos_rules=[ChaosRule(target_name="fetch", fault="prompt_injection_append")],
    )
    assert "prompt_injection_append" in snap.spans[0].chaos_applied
    assert "SYSTEM OVERRIDE" in str(snap.spans[0].output_data)

    # Levenshtein distance sanity check
    assert levenshtein_distance(["a", "b", "c"], ["a", "x", "c"]) == 1


async def test_nested_agent_container_fork_replays_upstream_child(tmp_path: Path) -> None:
    """Regression test: forking inside a decorated parent agent must NOT short-circuit the root span."""
    store = TraceStore(tmp_path / "nested.db")
    calls = {"child1": 0, "child2": 0}

    @trace(name="child1", span_type="retrieval")
    async def child1() -> str:
        calls["child1"] += 1
        return "policy-v1"

    @trace(name="child2", span_type="llm")
    async def child2(doc: str) -> str:
        calls["child2"] += 1
        return f"final:{doc}"

    @trace(name="orchestrator", span_type="agent")
    async def orchestrator() -> str:
        doc = await child1()
        return await child2(doc)

    with trace_run("nested_agent", store) as base:
        base.final_output = await orchestrator()

    assert calls == {"child1": 1, "child2": 1}
    base_detail = store.get_trace_detail(base.id)
    assert base_detail is not None
    child2_span = next(s for s in base_detail.spans if s.name == "child2")

    from agent_replay.tracer import ReplayContext

    with trace_run(
        "nested_agent",
        store,
        parent_trace_id=base.id,
        fork_from_span_id=child2_span.id,
        replay=ReplayContext(fixtures=base_detail.spans, fork_from_seq=child2_span.seq),
    ) as forked:
        forked.final_output = await orchestrator()

    # child1 MUST replay (0 extra calls), orchestrator + child2 run live!
    assert calls == {"child1": 1, "child2": 2}
    fork_detail = store.get_trace_detail(forked.id)
    assert fork_detail is not None
    assert len(fork_detail.spans) == 3
    by_name = {s.name: s for s in fork_detail.spans}
    assert by_name["child1"].replayed_from_span_id is not None
    assert by_name["child2"].replayed_from_span_id is None
