from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from agent_replay.api import app


def test_otlp_ingest_and_export_roundtrip(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "otlp.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    client = TestClient(app)

    otlp_payload = {
        "resourceSpans": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "otel-agent"}}]},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "abcdef0123456789abcdef0123456789",
                                "spanId": "1111111111111111",
                                "name": "agent_root",
                                "startTimeUnixNano": "1000000000",
                                "endTimeUnixNano": "1050000000",
                                "attributes": [{"key": "api_key", "value": {"stringValue": "secret-otel-key"}}],
                                "status": {"code": 1},
                            },
                            {
                                "traceId": "abcdef0123456789abcdef0123456789",
                                "spanId": "2222222222222222",
                                "parentSpanId": "1111111111111111",
                                "name": "generate_content",
                                "startTimeUnixNano": "1010000000",
                                "endTimeUnixNano": "1040000000",
                                "attributes": [
                                    {"key": "gen_ai.request.model", "value": {"stringValue": "gemini-3.8-flash"}},
                                    {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "120"}},
                                    {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "45"}},
                                ],
                                "status": {"code": 1},
                            },
                        ]
                    }
                ],
            }
        ]
    }
    resp = client.post("/v1/traces", json=otlp_payload)
    assert resp.status_code == 200
    tid = resp.json()["ingested_trace_ids"][0]

    detail = client.get(f"/api/traces/{tid}").json()
    assert detail["trace"]["agent_name"] == "otel-agent"
    assert detail["trace"]["span_count"] == 2
    assert detail["spans"][0]["input_data"]["api_key"] == "[REDACTED]"
    assert detail["spans"][1]["span_type"] == "llm"
    assert detail["spans"][1]["tokens_in"] == 120
    assert detail["spans"][1]["parent_span_id"] == detail["spans"][0]["id"]

    exported = client.get(f"/api/traces/{tid}/otel")
    assert exported.status_code == 200
    assert len(exported.json()["resourceSpans"][0]["scopeSpans"][0]["spans"]) == 2


def test_live_demo_runner_enforces_kb311_manager_approval(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "demo.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    client = TestClient(app)

    resp = client.post(
        "/api/demo/run",
        json={
            "query": "I was charged $450 twice — refund please",
            "customer_id": "cus_900",
            "amount_hint": 450.0,
            "version_tag": "kb311-test",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["trace"]["status"] == "ok"
    assert data["trace"]["final_output"]["action_taken"] == "manager_approval_required"
    assert all(s["name"] != "issue_refund" for s in data["spans"])


def test_eval_case_crud_and_suite_path_guard(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "crud.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    client = TestClient(app)

    # Path traversal must be rejected.
    bad = client.post("/api/evals/run", json={"suite_path": "/etc/passwd"})
    assert bad.status_code == 400

    # Safe suite upsert + delete inside `.agentreplay/`.
    suite_file = ".agentreplay/test_suite_tmp.yaml"
    try:
        up = client.post(
            "/api/evals/cases",
            json={
                "suite_path": suite_file,
                "case": {
                    "id": "smoke_case",
                    "name": "Smoke Case",
                    "rules": [{"kind": "no_errors"}],
                },
            },
        )
        assert up.status_code == 200
        assert len(up.json()["cases"]) == 1

        dl = client.delete(f"/api/evals/cases/smoke_case?suite_path={suite_file}")
        assert dl.status_code == 200
        assert len(dl.json()["cases"]) == 0
    finally:
        Path(suite_file).unlink(missing_ok=True)
