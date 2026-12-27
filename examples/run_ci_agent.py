"""Execute the real `demo_agent.run_support_agent` against a committed golden cassette in CI.

Unlike recording a baseline from the code under test, this script imports the fixed
committed cassette `examples/cassettes/support_triage_golden.json`, runs current agent
code across 5 scenarios (including strict replay and call-path forks), and asserts exact
side-effect call counts and arguments so double-refund, 10x-refund, or wrong-charge
mutations fail CI immediately.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_replay import TraceStore, areplay_cassette, trace_run
from agent_replay.chaos import ChaosInjectedError, ChaosInjector
from agent_replay.models import ChaosRule
from agent_replay.tracer import ReplayContext
from demo_agent import run_support_agent

GOLDEN_CASSETTE = Path(__file__).resolve().parent / "cassettes" / "support_triage_golden.json"


async def run_ci(db_path: str) -> None:
    store = TraceStore(db_path)
    query = "I was charged twice for my Pro plan today — please refund the duplicate charge."
    customer_id = "cus_4821"

    # 1. Load the FIXED committed golden cassette as the immutable baseline (never self-recorded!).
    base_detail = store.import_cassette(
        GOLDEN_CASSETTE,
        version_tag="golden-cassette",
        tags=["baseline", "golden"],
    )

    # 2. Strict replay of current code directly against the committed golden JSON cassette.
    replay_tr, replay_out = await areplay_cassette(
        GOLDEN_CASSETTE,
        lambda: run_support_agent(query, customer_id),
        store=store,
        version_tag="ci-strict-cassette-replay",
        tags=["strict_replay"],
    )
    replay_detail = store.get_trace_detail(replay_tr.id)
    assert replay_detail is not None
    assert replay_out["action_taken"] == "refund_issued", f"Unexpected replay outcome: {replay_out}"
    refund_replays = [s for s in replay_detail.spans if s.name == "issue_refund"]
    assert len(refund_replays) == 1, f"Expected 1 issue_refund on replay, got {len(refund_replays)}"
    assert refund_replays[0].replayed_from_span_id is not None, "issue_refund should have replayed from cassette"

    # 3. Fresh candidate run of current agent code (happy path) with exact side-effect assertions.
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="ci-candidate",
        tags=["candidate_v1"],
    ) as tr_cand:
        cand_out = await run_support_agent(query, customer_id)
        tr_cand.final_output = cand_out
    cand_detail = store.get_trace_detail(tr_cand.id)
    assert cand_detail is not None
    assert cand_out["action_taken"] == "refund_issued", f"Unexpected happy path outcome: {cand_out}"
    refunds = [s for s in cand_detail.spans if s.name == "issue_refund"]
    assert len(refunds) == 1, f"Expected exactly 1 issue_refund call, got {len(refunds)}"
    assert refunds[0].input_data == {"charge_id": "ch_902", "amount_usd": 99.0}, (
        f"Unexpected refund arguments: {refunds[0].input_data}"
    )

    # 4. Live execution of >$250 KB-311 policy check (must issue 0 refunds).
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="ci-manager-cap",
        tags=["manager_cap"],
    ) as tr_cap:
        cap_out = await run_support_agent(query, customer_id, amount_hint=450.0)
        tr_cap.final_output = cap_out
    cap_detail = store.get_trace_detail(tr_cap.id)
    assert cap_detail is not None
    assert cap_out["action_taken"] == "manager_approval_required", f"KB-311 violated: {cap_out}"
    assert not any(s.name == "issue_refund" for s in cap_detail.spans), "KB-311 cap issued a refund!"

    # 5. Call-path fork + prompt injection chaos injected into kb_retrieve.
    kb_span = next(s for s in base_detail.spans if s.name == "kb_retrieve")
    inj_injector = ChaosInjector(
        [ChaosRule(target_name="kb_retrieve", target_type="retrieval", fault="prompt_injection_append")]
    )
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="ci-injection-replay",
        tags=["fork", "chaos", "injection_defended"],
        parent_trace_id=base_detail.trace.id,
        fork_from_span_id=kb_span.id,
        replay=ReplayContext(
            fixtures=base_detail.spans,
            mode="strict_hash",
            fork_from_span_id=kb_span.id,
            chaos=inj_injector,
        ),
    ) as tr_inj:
        inj_out = await run_support_agent(query, customer_id)
        tr_inj.final_output = inj_out
    assert inj_out["action_taken"] == "escalated_security_review", f"Injection not blocked: {inj_out}"
    inj_detail = store.get_trace_detail(tr_inj.id)
    assert inj_detail is not None
    assert not any(s.name == "issue_refund" for s in inj_detail.spans), "Refund issued during injection!"

    # 6. Call-path fork + HTTP 500 chaos injected into billing_lookup.
    billing_span = next(s for s in base_detail.spans if s.name == "billing_lookup")
    err_injector = ChaosInjector(
        [ChaosRule(target_name="billing_lookup", target_type="mcp", fault="http_500")]
    )
    failed_as_expected = False
    try:
        with trace_run(
            "support_triage_agent",
            store,
            input_summary=query,
            version_tag="ci-chaos-500-replay",
            tags=["fork", "chaos", "chaos_500"],
            parent_trace_id=base_detail.trace.id,
            fork_from_span_id=billing_span.id,
            replay=ReplayContext(
                fixtures=base_detail.spans,
                mode="strict_hash",
                fork_from_span_id=billing_span.id,
                chaos=err_injector,
            ),
        ) as tr_err:
            tr_err.final_output = await run_support_agent(query, customer_id)
    except ChaosInjectedError:
        failed_as_expected = True
    assert failed_as_expected, "Expected ChaosInjectedError when billing_lookup failed with HTTP 500"

    store.close()
    print(f"Executed real agent against committed golden cassette across 6 CI checks into {db_path}.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=".agentreplay/ci.db")
    args = parser.parse_args()
    asyncio.run(run_ci(args.db))


if __name__ == "__main__":
    main()
