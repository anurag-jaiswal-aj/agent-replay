from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from agent_replay import TraceStore, trace, trace_run
from agent_replay.api import app
from agent_replay.pricing import estimate_tokens_cost, estimate_trace_cost
from agent_replay.report import render_trace_html_report


def test_pricing_estimator_and_replayed_savings(tmp_path: Path) -> None:
    assert estimate_tokens_cost(1_000_000, 1_000_000, "gemini-3.8-flash") == 9.0
    assert estimate_tokens_cost(1_000_000, 1_000_000, "gemini-3.5-flash-lite") == 1.0

    store = TraceStore(tmp_path / "price.db")

    @trace(name="paid_llm", span_type="llm", model="gemini-3.8-flash", tokens_fn=lambda _: (1000, 200))
    def paid_llm() -> str:
        return "hi"

    with trace_run("cost_agent", store) as tr:
        tr.final_output = paid_llm()

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    cost = estimate_trace_cost(detail)
    assert cost["estimated_usd"] > 0
    assert cost["actual_free_tier_usd"] == 0.0


def test_html_report_escapes_xss_payloads(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "xss.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    store = TraceStore(db_file)

    @trace(name="evil_<script>alert(1)</script>", span_type="tool")
    def evil() -> str:
        return "<img src=x onerror=alert(1)>"

    with trace_run("xss_agent", store, input_summary="<script>boom</script>") as tr:
        tr.final_output = evil()

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    doc = render_trace_html_report(detail)
    assert "<script>alert(1)</script>" not in doc
    assert "<img src=x onerror=alert(1)>" not in doc
    assert "&lt;script&gt;" in doc

    client = TestClient(app)
    resp = client.get(f"/api/traces/{tr.id}/report")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "attachment;" in resp.headers["content-disposition"]


def test_sse_stream_endpoint_emits_span_events(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "sse.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    client = TestClient(app)

    # Mock tool network call via monkeypatch so SSE test runs fully offline & fast.
    async def fake_wiki(query: str, limit: int = 2):
        return {"query": query, "documents": [{"source": "wikipedia:Mars", "url": "https://en.wikipedia.org/wiki/Mars", "text": "Mars."}]}

    monkeypatch.setattr("agent_replay.research_agent.tool_wikipedia_search", fake_wiki)

    with client.stream(
        "POST",
        "/api/playground/stream",
        json={"question": "Tell me about Mars", "session_id": "sess_1", "version_tag": "sse-test"},
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        events = []
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    event_types = [e["event"] for e in events]
    assert "trace_start" in event_types
    assert "span_start" in event_types
    assert "span_end" in event_types
    assert event_types[-1] == "complete"
    assert events[-1]["detail"]["trace"]["metadata"]["session_id"] == "sess_1"
