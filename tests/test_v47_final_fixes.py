"""Regression tests for all 5 remaining tracer.py bugs from Gemini Neon's v4.6.0 sign-off check (v4.7.0)."""
from __future__ import annotations

import asyncio
import concurrent.futures
import time
from pathlib import Path

import pytest

from agent_replay import (
    ChaosRule,
    ReplayMissError,
    TraceStore,
    areplay_trace,
    replay_trace,
    span,
    submit_traced,
    trace,
    trace_run,
)


def test_v47_1_concurrent_container_arrival_order_flip(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "v47_1.db")
    leaf_calls = {"n": 0}

    @trace(name="leaf")
    def leaf(k: str) -> str:
        leaf_calls["n"] += 1
        return f"leaf:{k}"

    @trace(name="worker")
    def worker(k: str) -> str:
        time.sleep(0.05)
        return leaf(k)

    with trace_run("app", store) as tr:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f1 = submit_traced(ex, worker, "A")
            f2 = submit_traced(ex, worker, "B")
            assert [f1.result(), f2.result()] == ["leaf:A", "leaf:B"]
    assert leaf_calls["n"] == 2

    def replay_flipped() -> list[str]:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f2 = submit_traced(ex, worker, "B")
            time.sleep(0.01)
            f1 = submit_traced(ex, worker, "A")
            return [f1.result(), f2.result()]

    _, out = replay_trace(store, tr.id, replay_flipped)
    assert out == ["leaf:A", "leaf:B"]
    assert leaf_calls["n"] == 2
    store.close()


def test_v47_2_prefork_context_span_with_children(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "v47_2.db")
    calls = {"a": 0, "b": 0}

    @trace(name="tool_a")
    def tool_a() -> str:
        calls["a"] += 1
        return "a"

    @trace(name="tool_b")
    def tool_b() -> str:
        calls["b"] += 1
        return "b"

    def agent() -> tuple[str, str]:
        with span("phase1"):
            a = tool_a()
        return a, tool_b()

    with trace_run("app", store) as tr:
        assert agent() == ("a", "b")
    assert calls == {"a": 1, "b": 1}

    sp_b = next(s for s in store.get_spans(tr.id) if s.name == "tool_b")
    _, out = replay_trace(store, tr.id, agent, fork_from_span_id=sp_b.id)
    assert out == ("a", "b")
    assert calls == {"a": 1, "b": 2}
    store.close()


def test_v47_3_fork_clock_epoch_preserves_sequential_order_check(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "v47_3.db")

    @trace(name="step1")
    def step1() -> str:
        time.sleep(0.05)
        return "s1"

    @trace(name="step2")
    def step2() -> str:
        time.sleep(0.01)
        return "s2"

    with trace_run("app", store) as tr0:
        step1()
        step2()

    sp2 = next(s for s in store.get_spans(tr0.id) if s.name == "step2")
    tr1, _ = replay_trace(store, tr0.id, lambda: (step1(), step2()), fork_from_span_id=sp2.id)

    sp1_f = next(s for s in store.get_spans(tr1.id) if s.name == "step1")
    sp2_f = next(s for s in store.get_spans(tr1.id) if s.name == "step2")
    assert sp2_f.metadata["start_offset_ns"] >= sp1_f.metadata["end_offset_ns"]

    # Reordering sequential step2 BEFORE step1 must raise ReplayMissError on forked trace tr1!
    with pytest.raises(ReplayMissError, match="order violation"):
        replay_trace(store, tr1.id, lambda: (step2(), step1()))
    store.close()


async def test_v47_3b_fork_at_concurrent_sibling_preserves_overlap(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "v47_3b.db")
    calls = {"kb": 0, "billing": 0}

    @trace(name="kb")
    async def kb() -> str:
        calls["kb"] += 1
        await asyncio.sleep(0.02)
        return "doc"

    @trace(name="billing")
    async def billing() -> str:
        calls["billing"] += 1
        await asyncio.sleep(0.03)
        return "bill"

    @trace(name="draft")
    async def draft(d: str, b: str) -> str:
        return f"{d}:{b}"

    @trace(name="root", span_type="agent")
    async def root() -> str:
        d, b = await asyncio.gather(kb(), billing())
        return await draft(d, b)

    with trace_run("nf", store) as base:
        await root()

    kb_sp = next(s for s in store.get_spans(base.id) if s.name == "kb")
    tr1, _ = await areplay_trace(store, base.id, root, fork_from_span_id=kb_sp.id)
    assert calls == {"kb": 2, "billing": 1}

    spans1 = {s.name: s for s in store.get_spans(tr1.id)}
    assert spans1["draft"].metadata["start_offset_ns"] >= max(
        spans1["kb"].metadata["end_offset_ns"],
        spans1["billing"].metadata["end_offset_ns"],
    )
    store.close()


def test_v47_4_diverted_branch_calling_prefork_span_with_mutated_args(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "v47_4.db")
    calls = {"verify": 0, "refund": 0}

    @trace(name="classify")
    def classify(q: str) -> str:
        return "refund"

    @trace(name="verify")
    def verify(intent: str) -> bool:
        calls["verify"] += 1
        return intent == "refund"

    @trace(name="refund")
    def refund() -> str:
        calls["refund"] += 1
        return "ok"

    def agent(q: str) -> str:
        return refund() if verify(classify(q)) else "denied"

    with trace_run("app", store) as tr:
        assert agent("hi") == "ok"
    assert calls == {"verify": 1, "refund": 1}

    sp_refund = next(s for s in store.get_spans(tr.id) if s.name == "refund")
    _, out = replay_trace(
        store,
        tr.id,
        lambda: agent("hi"),
        fork_from_span_id=sp_refund.id,
        chaos_rules=[ChaosRule(target_name="classify", fault="override_output", params={"output": "blocked"})],
    )
    assert out == "denied"
    assert calls == {"verify": 2, "refund": 1}
    store.close()


def test_v47_5_ignore_args_filters_var_keyword_top_level_only(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "v47_5.db")

    @trace(name="api_call", ignore_args=("request_id",))
    def api_call(endpoint: str, **kwargs) -> str:
        return f"{endpoint}:{kwargs.get('charge', {}).get('request_id', '')}"

    with trace_run("app", store) as tr:
        assert api_call("/pay", request_id="req-1", charge={"request_id": "ch_1"}) == "/pay:ch_1"

    # Different top-level **kwargs request_id with identical nested charge.request_id -> HIT!
    _, out = replay_trace(
        store, tr.id, lambda: api_call("/pay", request_id="req-2", charge={"request_id": "ch_1"})
    )
    assert out == "/pay:ch_1"

    # Different nested charge.request_id -> MUST MISS!
    with pytest.raises(ReplayMissError):
        replay_trace(store, tr.id, lambda: api_call("/pay", request_id="req-2", charge={"request_id": "ch_2"}))
    store.close()
