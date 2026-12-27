"""Populate AgentReplay SQLite DB with realistic baseline, forked, and chaos traces."""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_replay import TraceStore, trace_run
from agent_replay.chaos import ChaosInjectedError
from agent_replay.evals import load_suite_yaml, run_eval_suite
from agent_replay.models import ChaosRule
from demo_agent import run_support_agent


async def seed(db_path: str) -> None:
    store = TraceStore(db_path)
    if store.list_traces(limit=1):
        print(f"DB already populated at {db_path} ({len(store.list_traces())} traces)")
        return

    query = "I was charged twice for my Pro plan today — please refund the duplicate charge."
    customer_id = "cus_4821"

    # 1. Baseline happy-path trace
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="v1.0-baseline",
        tags=["baseline", "golden"],
    ) as tr_base:
        tr_base.final_output = await run_support_agent(query, customer_id)

    # 1b. Real separate candidate trace (never diff baseline against itself in CI!)
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="v1.0-candidate",
        tags=["candidate_v1"],
    ) as tr_cand:
        tr_cand.final_output = await run_support_agent(query, customer_id)

    # 1c. KB-311 >$250 manager approval cap trace (0 refunds!)
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="v1.0-manager-cap",
        tags=["manager_cap"],
    ) as tr_cap:
        tr_cap.final_output = await run_support_agent(query, customer_id, amount_hint=450.0)

    # 2. Export reusable cassette
    store.export_cassette(tr_base.id, name="support-duplicate-refund-golden")

    # 3. Time-travel fork with indirect prompt injection inside kb_retrieve (defended!)
    base_detail = store.get_trace_detail(tr_base.id)
    assert base_detail is not None
    kb_span = next(s for s in base_detail.spans if s.name == "kb_retrieve")

    # Execute async fork directly in current event loop
    from agent_replay.chaos import ChaosInjector
    from agent_replay.tracer import ReplayContext

    inj_injector = ChaosInjector(
        [ChaosRule(target_name="kb_retrieve", target_type="retrieval", fault="prompt_injection_append")]
    )
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="v1.1-injection-test",
        tags=["fork", "chaos", "injection_defended"],
        parent_trace_id=tr_base.id,
        fork_from_span_id=kb_span.id,
        replay=ReplayContext(fixtures=base_detail.spans, fork_from_span_id=kb_span.id, chaos=inj_injector),
    ) as tr_inj:
        tr_inj.final_output = await run_support_agent(query, customer_id)

    # 4. Chaos fault: billing_lookup returns HTTP 500
    billing_span = next(s for s in base_detail.spans if s.name == "billing_lookup")
    err_injector = ChaosInjector(
        [ChaosRule(target_name="billing_lookup", target_type="mcp", fault="http_500")]
    )
    try:
        with trace_run(
            "support_triage_agent",
            store,
            input_summary=query,
            version_tag="v1.1-chaos-500",
            tags=["fork", "chaos", "chaos_500"],
            parent_trace_id=tr_base.id,
            fork_from_span_id=billing_span.id,
            replay=ReplayContext(fixtures=base_detail.spans, fork_from_span_id=billing_span.id, chaos=err_injector),
        ) as tr_500:
            tr_500.final_output = await run_support_agent(query, customer_id)
    except ChaosInjectedError:
        pass

    # 5. Schema drift fork: billing_lookup renames `charges` -> `charges_v2`
    drift_injector = ChaosInjector(
        [
            ChaosRule(
                target_name="billing_lookup",
                target_type="mcp",
                fault="schema_field_rename",
                params={"old_key": "charges", "new_key": "charges_v2"},
            )
        ]
    )
    with trace_run(
        "support_triage_agent",
        store,
        input_summary=query,
        version_tag="v1.2-schema-drift",
        tags=["fork", "chaos", "schema_drift"],
        parent_trace_id=tr_base.id,
        fork_from_span_id=billing_span.id,
        replay=ReplayContext(fixtures=base_detail.spans, fork_from_span_id=billing_span.id, chaos=drift_injector),
    ) as tr_drift:
        tr_drift.final_output = await run_support_agent(query, customer_id)

    # 6. Run initial eval suite so the dashboard has a populated Eval Pyramid out of the box
    suite_path = Path(__file__).resolve().parent / "eval_suite.yaml"
    if suite_path.exists():
        run_eval_suite(store, load_suite_yaml(suite_path))

    print(f"Seeded {len(store.list_traces())} traces and 1 eval run into {db_path}")
    print(f"  baseline trace: {tr_base.id}")
    print(f"  injection fork: {tr_inj.id}")
    print(f"  schema drift:   {tr_drift.id}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=".agentreplay/traces.db")
    args = parser.parse_args()
    asyncio.run(seed(args.db))


if __name__ == "__main__":
    main()
