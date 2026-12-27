from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent_replay import TraceStore, __version__, span, trace, trace_run
from agent_replay.api import app
from agent_replay.models import ChaosRule
from agent_replay.otlp import export_otlp_json, ingest_otlp_json
from agent_replay.routers.deps import close_all_stores, examples_dir, resolve_suite_path
from agent_replay.scrubber import scrub_data
from agent_replay.tracer import record_llm_usage


def _make_otlp_payload(trace_id: str, span_id: str, service: str) -> dict:
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": trace_id,
                                "spanId": span_id,
                                "name": "shared_step",
                                "startTimeUnixNano": "1000000",
                                "endTimeUnixNano": "2000000",
                                "attributes": [],
                                "status": {"code": 1},
                            }
                        ]
                    }
                ],
            }
        ]
    }


def test_otlp_shared_span_ids_do_not_collide_and_export_current_version(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "otlp_collide.db")
    t1 = ingest_otlp_json(store, _make_otlp_payload("aaaa" * 8, "1111111111111111", "svc_a"))[0]
    t2 = ingest_otlp_json(store, _make_otlp_payload("bbbb" * 8, "1111111111111111", "svc_b"))[0]

    d1 = store.get_trace_detail(t1.trace.id)
    d2 = store.get_trace_detail(t2.trace.id)
    assert d1 is not None and d2 is not None
    assert len(d1.spans) == 1 and len(d2.spans) == 1
    assert d1.spans[0].id != d2.spans[0].id
    assert d1.spans[0].trace_id == t1.trace.id
    assert d2.spans[0].trace_id == t2.trace.id

    exported = export_otlp_json(d1)
    assert exported["resourceSpans"][0]["scopeSpans"][0]["scope"]["version"] == __version__
    store.close()


def test_scrubber_catches_aq_github_pat_aws_and_jwt() -> None:
    sample = {
        "gemini": "key=AQ.Ab8RN6ExampleTokenValue1234567890",
        "gh": "github_pat_11ABCDEFG0123456789_xyzABCDEFGH",
        "aws": "AKIAIOSFODNN7EXAMPLE",
        "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    }
    cleaned = scrub_data(sample)
    assert cleaned["gemini"] == "key=[REDACTED_GEMINI_KEY]"
    assert cleaned["gh"] == "[REDACTED_GITHUB_TOKEN]"
    assert cleaned["aws"] == "[REDACTED_AWS_KEY]"
    assert cleaned["jwt"] == "[REDACTED_JWT]"


def test_tracer_scrubs_final_output_and_emits_error_events(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "tracer_v41.db")
    events: list[dict] = []

    @trace(name="boom", span_type="tool")
    def boom() -> str:
        raise ValueError("oops")

    with pytest.raises(ValueError):
        with trace_run("err_agent", store, on_event=events.append):
            boom()

    assert [e["event"] for e in events] == ["trace_start", "span_start", "span_end"]
    assert events[-1]["status"] == "error"

    events.clear()
    with trace_run("ctx_agent", store, on_event=events.append) as tr:
        with span("manual_llm", span_type="llm", input_data={"q": "hi"}) as sp:
            record_llm_usage(tokens_in=11, tokens_out=7, model="gemini-3.5-flash-lite")
            sp.output_data = {"ok": True}
        tr.final_output = {"note": "leak AQ.Ab8RN6ExampleTokenValue1234567890"}

    assert [e["event"] for e in events] == ["trace_start", "span_start", "span_end"]
    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    assert detail.spans[0].tokens_in == 11 and detail.spans[0].tokens_out == 7
    assert "[REDACTED_GEMINI_KEY]" in detail.trace.final_output["note"]
    store.close()


def test_live_fork_handles_chaos_without_500(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "fork_chaos.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    close_all_stores()

    async def fake_research(question: str, system_prompt: str = "", model: str = "", history=None):
        @trace(name="github_repo_stats", span_type="tool")
        def gh() -> dict:
            return {"stars": 42}

        return {"summary": str(gh())}

    monkeypatch.setattr("agent_replay.routers.playground.run_research_agent", fake_research)
    client = TestClient(app)

    base = client.post("/api/playground/run", json={"question": "test"}).json()
    target_span_id = base["spans"][0]["id"]
    forked_resp = client.post(
        "/api/playground/fork",
        json={
            "source_trace_id": base["trace"]["id"],
            "fork_from_span_id": target_span_id,
            "chaos_rules": [ChaosRule(target_name="github_repo_stats", fault="http_500").model_dump()],
            "version_tag": "chaos-live-fork",
        },
    )
    assert forked_resp.status_code == 200
    body = forked_resp.json()
    assert body["trace"]["status"] == "error"
    assert body["chaos_error"] is not None
    assert "diff" in body
    close_all_stores()


def test_cwd_independent_paths_and_analytics_sql_tokens(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "tok.db"
    store = TraceStore(db_file)
    for i in range(3):
        with trace_run("tok_agent", store) as tr:
            with span("s", span_type="llm"):
                record_llm_usage(tokens_in=100, tokens_out=50)
            tr.final_output = f"ok-{i}"
    assert store.total_token_counts() == (300, 150)
    store.close()

    monkeypatch.chdir(tmp_path)
    assert (examples_dir() / "demo_agent.py").exists()
    assert resolve_suite_path("examples/eval_suite.yaml").exists()
    assert resolve_suite_path(None).name == "eval_suite.yaml"

    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    close_all_stores()
    client = TestClient(app)
    resp = client.post("/api/demo/run", json={"query": "refund $400", "amount_hint": 400.0})
    assert resp.status_code == 200
    assert resp.json()["trace"]["final_output"]["action_taken"] == "manager_approval_required"
    close_all_stores()
