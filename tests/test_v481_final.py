"""Regression tests for v4.8.1 final Neon sign-off fixes."""
from __future__ import annotations

import gzip
import sqlite3
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from agent_replay import (
    ChaosRule,
    TraceStore,
    instrument_httpx_client,
    trace_run,
)
from agent_replay.models import Cassette, CassetteFixture
from agent_replay.proxy import create_http_proxy_app
from agent_replay.tools import USER_AGENT
from agent_replay._version import __version__


def test_v481_sse_incomplete_truncated_and_compressed_marked_error(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "sse_err.db")

    # 1. Early close / break marks stream_incomplete and status="error"
    class MultiSSE(httpx.SyncByteStream):
        def __iter__(self):
            yield b"data: c1\n\n"
            yield b"data: c2\n\n"

    c1 = instrument_httpx_client(
        httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=MultiSSE())
            )
        )
    )
    with trace_run("early", store) as tr1:
        with c1.stream("GET", "https://example.test/s1") as resp:
            for _ in resp.iter_bytes():
                break
    sp1 = store.get_spans(tr1.id)[0]
    assert sp1.status == "error"
    assert sp1.metadata.get("stream_incomplete") is True

    # 2. Compressed SSE response refuses capturing raw compressed bytes
    class GzipSSE(httpx.SyncByteStream):
        def __iter__(self):
            yield gzip.compress(b"data: c1\n\n")

    c2 = instrument_httpx_client(
        httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream", "content-encoding": "gzip"},
                    stream=GzipSSE(),
                )
            )
        )
    )
    with trace_run("gzip", store) as tr2:
        with c2.stream("GET", "https://example.test/s2") as resp:
            list(resp.iter_bytes())
    sp2 = store.get_spans(tr2.id)[0]
    assert sp2.status == "error"
    assert sp2.metadata.get("stream_compressed") is True
    assert sp2.metadata.get("unreplayable_type") == "CompressedSSEStream"
    store.close()


def test_v481_cassette_chaos_rules_scrubbed(tmp_path: Path) -> None:
    db_path = tmp_path / "cs.db"
    store = TraceStore(db_path)
    cs = Cassette(
        id="cs_sec",
        name="sec",
        source_trace_id="tr_src",
        agent_name="ag",
        fixtures=[
            CassetteFixture(
                span_id="sp_1",
                seq=0,
                name="t",
                span_type="tool",
                args_hash="abcd",
                output_data={"ok": True},
            )
        ],
        chaos_rules=[
            ChaosRule(
                target_name="t",
                fault="override_output",
                params={"output": {"api_key": "SUPER_CHAOS_SECRET_999"}},
            )
        ],
    )
    store.import_cassette(cs)
    raw = "\n".join(str(r) for r in sqlite3.connect(db_path).execute("SELECT chaos_rules_json FROM cassettes"))
    assert "SUPER_CHAOS_SECRET_999" not in raw
    store.close()


def test_v481_http_proxy_bad_usage_and_hop_by_hop_and_user_agent(tmp_path: Path, monkeypatch) -> None:
    assert __version__ in USER_AGENT
    store = TraceStore(tmp_path / "hp.db")
    seen_headers: list[dict[str, str]] = []
    upstream_tr = httpx.MockTransport(
        lambda req: (
            seen_headers.append(dict(req.headers)),
            httpx.Response(200, json={"usage": {"input_tokens": "bad", "output_tokens": "nope"}}),
        )[1]
    )
    orig = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: orig(*a, transport=upstream_tr, **kw))
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    papp = create_http_proxy_app("https://up.test", store)
    pc = TestClient(papp)
    r = pc.get("/v1/ok", headers={"TE": "trailers", "Proxy-Authorization": "Basic secret"})
    assert r.status_code == 200
    assert "te" not in seen_headers[-1]
    assert "proxy-authorization" not in seen_headers[-1]
    sp = store.get_spans(store.list_traces()[0].id)[0]
    assert sp.tokens_in == 0 and sp.tokens_out == 0
    store.close()
