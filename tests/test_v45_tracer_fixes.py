"""Regression tests for EVERY bug caught in Gemini Neon's tracer.py audit (v4.5.0)."""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import threading
import time
from pathlib import Path

import pytest

from agent_replay import (
    ChaosRule,
    ReplayContext,
    ReplayMissError,
    ReplayVerificationError,
    TraceStore,
    UnreplayableValueError,
    areplay_trace,
    replay_cassette,
    replay_trace,
    span,
    submit_traced,
    trace,
    trace_run,
)
from agent_replay.chaos import ChaosInjectedError
from agent_replay.tracer import record_llm_usage


def test_t1_nested_default_tool_span_replays_cleanly(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t1.db")

    @trace()
    def inner(x: int) -> int:
        return x + 1

    @trace()
    def outer(x: int) -> int:
        return inner(x) * 2

    with trace_run("app", store) as tr:
        assert outer(5) == 12

    _, out = replay_trace(store, tr.id, lambda: outer(5))
    assert out == 12
    store.close()


def test_t2_changed_container_agent_args_raises_replay_miss(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t2.db")

    @trace(name="get_rate", span_type="tool")
    def get_rate() -> float:
        return 0.1

    @trace(name="calc_agent", span_type="agent")
    def calc_agent(user: str, amount: float) -> dict:
        return {"user": user, "fee": amount * get_rate()}

    with trace_run("app", store) as tr:
        calc_agent("alice", 100.0)

    with pytest.raises(ReplayMissError):
        replay_trace(store, tr.id, lambda: calc_agent("bob", 9999.0))
    store.close()


def test_t3_submit_traced_flipped_arrival_order_replays_cleanly(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t3.db")
    calls = {"n": 0}

    @trace(name="fetch", span_type="tool")
    def fetch(key: str) -> str:
        calls["n"] += 1
        time.sleep(0.06)
        return f"val:{key}"

    def worker(key: str, delay: float) -> str:
        time.sleep(delay)
        return fetch(key)

    with trace_run("pool", store) as tr:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f1 = submit_traced(ex, worker, "A", 0.0)
            f2 = submit_traced(ex, worker, "B", 0.01)
            assert [f1.result(), f2.result()] == ["val:A", "val:B"]
    assert calls["n"] == 2

    def replay_flipped() -> list[str]:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f1 = submit_traced(ex, worker, "A", 0.02)
            f2 = submit_traced(ex, worker, "B", 0.0)
            return [f1.result(), f2.result()]

    _, out = replay_trace(store, tr.id, replay_flipped)
    assert out == ["val:A", "val:B"]
    assert calls["n"] == 2
    store.close()


def test_t4_span_overrides_on_fork_target_skips_live_call(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t4.db")
    calls = {"n": 0}

    @trace(name="lookup", span_type="tool")
    def lookup(k: str) -> str:
        calls["n"] += 1
        return f"live:{k}"

    with trace_run("app", store) as tr:
        lookup("x")
    sp = store.get_spans(tr.id)[0]
    assert calls["n"] == 1

    _, out = replay_trace(
        store,
        tr.id,
        lambda: lookup("x"),
        fork_from_span_id=sp.id,
        span_overrides={sp.id: "OVERRIDDEN"},
    )
    assert out == "OVERRIDDEN"
    assert calls["n"] == 1
    store.close()


def test_t5_ignore_args_is_top_level_only(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t5.db")

    @trace(name="refund", ignore_args=("id",))
    def refund(id: str, charge: dict) -> str:
        return f"refunded:{charge['id']}"

    with trace_run("bank", store) as tr:
        refund("req-1", {"id": "ch_901", "amount": 99})

    # Same nested charge.id with different top-level `id` -> HIT!
    _, ok_out = replay_trace(store, tr.id, lambda: refund("req-2", {"id": "ch_901", "amount": 99}))
    assert ok_out == "refunded:ch_901"

    # Different nested charge.id -> MUST MISS!
    with pytest.raises(ReplayMissError):
        replay_trace(store, tr.id, lambda: refund("req-2", {"id": "ch_902", "amount": 99}))
    store.close()


async def test_t6_async_generator_works_outside_trace_run_and_rejects_inside(tmp_path: Path) -> None:
    @trace()
    async def stream():
        yield 1
        yield 2

    items = [x async for x in stream()]
    assert items == [1, 2]

    store = TraceStore(tmp_path / "t6.db")
    with pytest.raises(UnreplayableValueError):
        with trace_run("ag", store):
            async for _ in stream():
                pass
    store.close()


def test_t7_context_span_participates_in_strict_replay(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t7.db")

    def agent(val: int) -> str:
        with span("audit_step", input_data={"k": val}) as s:
            s.output_data = {"ok": True}
        return "done"

    with trace_run("app", store) as tr:
        assert agent(1) == "done"

    _, out = replay_trace(store, tr.id, lambda: agent(1))
    assert out == "done"

    with pytest.raises(ReplayMissError):
        replay_trace(store, tr.id, lambda: agent(2))
    store.close()


def test_t8_sequential_reordering_raises_replay_miss(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t8.db")

    @trace(name="verify_policy")
    def verify_policy(cid: str) -> bool:
        return True

    @trace(name="issue_refund")
    def issue_refund(cid: str) -> str:
        return f"rf:{cid}"

    with trace_run("app", store) as tr:
        verify_policy("ch_902")
        issue_refund("ch_902")

    with pytest.raises(ReplayMissError, match="order violation"):
        replay_trace(store, tr.id, lambda: (issue_refund("ch_902"), verify_policy("ch_902")))
    store.close()


def test_t9_masked_miss_by_other_exception_raises_verification_error(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t9.db")

    class BillingError(RuntimeError):
        pass

    @trace(name="bill")
    def bill(cid: str) -> dict:
        return {"cid": cid}

    def agent(cid: str):
        try:
            return bill(cid)
        except Exception:
            raise BillingError("masked")

    with trace_run("app", store) as tr:
        agent("alice")

    with pytest.raises(ReplayVerificationError, match="masked by BillingError"):
        replay_trace(store, tr.id, lambda: agent("bob"))
    store.close()


def test_t10_chaos_mutated_typed_output_and_cassette_chaos_error(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t10.db")

    @trace(name="get_pair")
    def get_pair() -> tuple[str, int]:
        return ("clean", 1)

    with trace_run("app", store) as tr1:
        get_pair()

    tr2, out2 = replay_trace(
        store,
        tr1.id,
        get_pair,
        chaos_rules=[ChaosRule(target_name="get_pair", fault="override_output", params={"output": ("POISONED", 99)})],
    )
    assert out2 == ("POISONED", 99)

    _, out3 = replay_trace(store, tr2.id, get_pair)
    assert out3 == ("POISONED", 99)

    # Exporting a ChaosInjectedError trace to JSON cassette preserves ChaosInjectedError on replay_cassette!
    @trace(name="boom")
    def boom() -> str:
        return "ok"

    with trace_run("b_base", store) as bbase:
        boom()
    with pytest.raises(ChaosInjectedError):
        tr_ch, _ = replay_trace(
            store,
            bbase.id,
            boom,
            chaos_rules=[ChaosRule(target_name="boom", fault="http_500")],
        )
    ch_id = store.list_traces()[0].id
    cs = store.export_cassette(ch_id, name="ch_cs")
    with pytest.raises(ChaosInjectedError):
        replay_cassette(cs, boom)
    store.close()


async def test_t11_nested_fork_overlap_and_diverted_branch_and_span_obj_isolation(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "t11.db")
    calls = {"kb": 0, "billing": 0}

    @trace(name="kb")
    async def kb() -> str:
        calls["kb"] += 1
        await asyncio.sleep(0.02)
        return "doc"

    @trace(name="billing")
    async def billing() -> str:
        calls["billing"] += 1
        await asyncio.sleep(0.02)
        return "bill"

    @trace(name="draft")
    async def draft(d: str, b: str) -> str:
        return f"{d}:{b}"

    @trace(name="root", span_type="agent")
    async def root() -> str:
        d, b = await asyncio.gather(kb(), billing())
        return await draft(d, b)

    with trace_run("nf", store) as base:
        base.final_output = await root()

    draft_sp = next(s for s in store.get_spans(base.id) if s.name == "draft")
    fork1, _ = await areplay_trace(store, base.id, root, fork_from_span_id=draft_sp.id)
    assert calls == {"kb": 1, "billing": 1}

    # Nested fork #2 from kb using fork1's trace: billing MUST still replay (preserved overlap offsets!).
    kb_sp_f1 = next(s for s in store.get_spans(fork1.id) if s.name == "kb")
    await areplay_trace(store, fork1.id, root, fork_from_span_id=kb_sp_f1.id)
    assert calls["kb"] == 2
    assert calls["billing"] == 1

    # Nested trace_run does NOT leak outer _current_span_obj!
    store2 = TraceStore(tmp_path / "t11_inner.db")
    with trace_run("outer_tr", store):
        with trace_run("inner_tr", store2):
            record_llm_usage(tokens_in=5, tokens_out=3)

    # Unknown fork_from_span_id raises KeyError immediately.
    with pytest.raises(KeyError):
        ReplayContext(fixtures=store.get_spans(base.id), fork_from_span_id="does-not-exist")

    # strict_objects error inside agent gets recorded so except Exception cannot mask it!
    class LockHolder:
        def __init__(self) -> None:
            self.lock = threading.Lock()

    @trace(name="locked_op")
    def locked_op(h: LockHolder) -> str:
        return "ok"

    def sneaky():
        try:
            locked_op(LockHolder())
        except Exception:
            return "swallowed"

    with pytest.raises(ReplayVerificationError):
        replay_trace(store, base.id, sneaky)

    store.close()
    store2.close()
