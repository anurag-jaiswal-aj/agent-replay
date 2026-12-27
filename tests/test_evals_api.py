from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from agent_replay import TraceStore, trace, trace_run
from agent_replay.api import app
from agent_replay.evals import render_eval_markdown, run_eval_suite
from agent_replay.models import DeterministicRule, EvalCase, EvalSuite
from agent_replay.redteam import generate_redteam_rules


def test_three_tier_eval_and_judge_calibration(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    store = TraceStore(tmp_path / "eval.db")

    @trace(name="lookup", span_type="mcp")
    def lookup() -> dict:
        return {"ok": True}

    @trace(name="answer", span_type="llm")
    def answer() -> dict:
        return {"summary": "Refund completed under KB-204.", "citations": ["KB-204"]}

    with trace_run("demo", store, tags=["baseline"]) as tr:
        lookup()
        tr.final_output = answer()

    suite = EvalSuite(
        name="unit-suite",
        agent_name="demo",
        fail_below=0.75,
        use_judge=True,
        cases=[
            EvalCase(
                id="c1",
                name="Happy path",
                baseline_tag="baseline",
                candidate_tag="baseline",
                judge_rubric="Accurate and cited",
                rules=[
                    DeterministicRule(kind="required_tool", value="lookup"),
                    DeterministicRule(kind="citation_required"),
                    DeterministicRule(kind="no_errors"),
                ],
            )
        ],
    )
    run = run_eval_suite(store, suite)
    assert run.passed_gate is True
    assert run.deterministic_pass_rate == 1.0
    assert run.avg_judge_score is not None
    md = render_eval_markdown(run)
    assert "PASS" in md

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    rules = generate_redteam_rules(detail)
    assert any(r["rule"]["fault"] == "http_500" for r in rules)


def test_fastapi_endpoints_end_to_end(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "api.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    store = TraceStore(db_file)

    @trace(name="billing", span_type="mcp")
    def billing() -> dict:
        return {"charges": [1, 2]}

    with trace_run("api_agent", store, tags=["baseline"]) as tr:
        tr.final_output = billing()

    client = TestClient(app)
    assert client.get("/api/health").status_code == 200

    traces = client.get("/api/traces").json()
    assert len(traces) == 1

    # Fork with schema drift chaos rule
    fork_resp = client.post(
        f"/api/traces/{tr.id}/fork",
        json={
            "chaos_rules": [
                {
                    "target_name": "billing",
                    "target_type": "mcp",
                    "fault": "schema_field_rename",
                    "params": {"old_key": "charges", "new_key": "charges_v2"},
                }
            ],
            "version_tag": "drift-fork",
        },
    )
    assert fork_resp.status_code == 200
    fork_id = fork_resp.json()["trace"]["id"]

    # Diff
    diff = client.get(f"/api/diff?baseline={tr.id}&candidate={fork_id}").json()
    assert diff["chaos_spans"] == ["billing"]

    # Red-team
    rt = client.post(f"/api/traces/{tr.id}/redteam", json={"use_gemini": False}).json()
    assert len(rt) >= 2

    # Export cassette
    cs = client.post(f"/api/traces/{tr.id}/cassette").json()
    assert cs["source_trace_id"] == tr.id

    # Analytics endpoint
    an = client.get("/api/analytics").json()
    assert an["total_traces"] == 2
    assert an["forked_traces"] == 1
