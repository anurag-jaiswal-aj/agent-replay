from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent_replay import TraceStore, trace, trace_run
from agent_replay.api import app
from agent_replay.diagnose import diagnose_trace
from agent_replay.tools import safe_eval_math
from agent_replay.tracer import record_llm_usage


def test_safe_eval_math_and_blocks_unsafe_syntax() -> None:
    assert safe_eval_math("225000000 / 50000 / 24") == 187.5
    assert safe_eval_math("2 ^ 10 + 24") == 1048.0
    assert safe_eval_math("-5 * (3 + 1)") == -20.0
    with pytest.raises(ValueError):
        safe_eval_math("__import__('os').system('echo hacked')")
    with pytest.raises(ValueError):
        safe_eval_math("9 ** 9999")


async def test_record_llm_usage_survives_span_finish(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "tok.db")

    @trace(name="gemini_step", span_type="llm")
    async def gemini_step() -> str:
        record_llm_usage(123, 45, "gemini-3.5-flash-lite")
        return "ok"

    with trace_run("tok_agent", store) as tr:
        tr.final_output = await gemini_step()

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    assert detail.spans[0].tokens_in == 123
    assert detail.spans[0].tokens_out == 45
    assert detail.spans[0].model == "gemini-3.5-flash-lite"
    assert detail.trace.total_tokens_in == 123
    assert detail.trace.total_tokens_out == 45


def test_diagnose_endpoint_offline_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = tmp_path / "diag.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    store = TraceStore(db_file)

    @trace(name="bad_tool", span_type="mcp")
    def bad_tool() -> None:
        raise RuntimeError("Upstream 500 database timeout")

    with pytest.raises(RuntimeError):
        with trace_run("diag_agent", store) as tr:
            bad_tool()

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    d = diagnose_trace(store, detail)
    assert d.culprit_span == "bad_tool"
    assert d.severity == "critical"
    assert "bad_tool" in d.suggested_guardrail_code

    client = TestClient(app)
    resp = client.get("/api/playground/presets")
    assert resp.status_code == 200
    assert len(resp.json()["presets"]) == 4
