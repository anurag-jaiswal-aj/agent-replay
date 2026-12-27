"""Regression tests for every critical bug identified in the v4.1 code review."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from agent_replay import (
    RecordedException,
    ReplayContext,
    ReplayMissError,
    TraceStore,
    UnreplayableValueError,
    trace,
    trace_run,
)
from agent_replay.api import app
from agent_replay.cli import app as cli_app
from agent_replay.replay import replay_trace
from agent_replay.routers.deps import close_all_stores
from agent_replay.scrubber import canonical_hash, scrub_data


@dataclass
class BalanceResult:
    user: str
    amount: Decimal
    as_of: datetime


class OpaqueBox:
    def __init__(self, n: int) -> None:
        self.n = n


def test_strict_replay_rejects_changed_arguments_instead_of_serving_alice_to_bob(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "strict.db")
    calls = {"n": 0}

    @trace(name="get_balance", span_type="tool")
    def get_balance(user: str) -> dict:
        calls["n"] += 1
        return {"user": user, "balance": 100 if user == "alice" else 0}

    with trace_run("bank", store) as base:
        base.final_output = get_balance("alice")

    assert calls["n"] == 1

    # Strict default MUST raise ReplayMissError and MUST NOT execute live function or return Alice's data.
    with pytest.raises(ReplayMissError):
        replay_trace(store, base.id, lambda: get_balance("bob"))
    assert calls["n"] == 1

    # Explicit opt-in live fallback executes live and records `replay_fallback=True`.
    fb_trace, fb_out = replay_trace(
        store,
        base.id,
        lambda: get_balance("bob"),
        allow_live_fallback=True,
    )
    assert fb_out == {"user": "bob", "balance": 0}
    assert calls["n"] == 2
    fb_detail = store.get_trace_detail(fb_trace.id)
    assert fb_detail is not None and fb_detail.spans[0].metadata.get("replay_fallback") is True
    store.close()


def test_strict_replay_missing_span_never_runs_side_effect_tool(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "miss.db")
    sent = {"emails": 0}

    @trace(name="step_a", span_type="tool")
    def step_a() -> str:
        return "ok"

    @trace(name="send_email", span_type="tool")
    def send_email(to: str) -> str:
        sent["emails"] += 1
        return f"sent:{to}"

    with trace_run("mailer", store) as base:
        base.final_output = step_a()

    # In strict_hash mode, an unrecorded side-effecting tool MUST raise instead of running!
    with pytest.raises(ReplayMissError):
        replay_trace(store, base.id, lambda: (step_a(), send_email("user@example.com")))
    assert sent["emails"] == 0
    store.close()


def test_recorded_exception_preserves_original_type_not_chaos_error(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "exc.db")

    @trace(name="parse", span_type="tool")
    def parse(raw: str) -> int:
        raise ValueError(f"bad integer: {raw}")

    with pytest.raises(ValueError, match="bad integer: abc"):
        with trace_run("parser", store):
            parse("abc")

    base_id = store.list_traces()[0].id

    # Replaying must raise ValueError — NOT ChaosInjectedError.
    with pytest.raises(ValueError, match="bad integer: abc"):
        replay_trace(store, base_id, lambda: parse("abc"))

    # Custom exception defined locally also reconstructs faithfully (or RecordedException if unavailable).
    class CustomDomainError(Exception):
        pass

    @trace(name="domain_check", span_type="tool")
    def domain_check() -> None:
        raise CustomDomainError("quota exhausted")

    with pytest.raises(CustomDomainError):
        with trace_run("domain", store):
            domain_check()

    domain_id = store.list_traces()[0].id
    with pytest.raises((CustomDomainError, RecordedException)):
        replay_trace(store, domain_id, domain_check)
    store.close()


def test_dataclass_and_tuple_roundtrip_and_opaque_object_refuses_string_replay(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "serde.db")
    calls = {"dc": 0, "opaque": 0}
    ts = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)

    @trace(name="fetch_balance", span_type="tool")
    def fetch_balance(user: str) -> tuple[BalanceResult, set[str]]:
        calls["dc"] += 1
        return BalanceResult(user=user, amount=Decimal("42.50"), as_of=ts), {"checking", "savings"}

    with trace_run("typed_agent", store) as base:
        res = fetch_balance("alice")
        base.final_output = {"user": res[0].user}

    _, replayed_res = replay_trace(store, base.id, lambda: fetch_balance("alice"))
    assert calls["dc"] == 1
    assert isinstance(replayed_res, tuple)
    assert isinstance(replayed_res[0], BalanceResult)
    assert replayed_res[0].amount == Decimal("42.50")
    assert replayed_res[0].as_of == ts
    assert replayed_res[1] == {"checking", "savings"}

    @trace(name="get_opaque", span_type="tool")
    def get_opaque() -> OpaqueBox:
        calls["opaque"] += 1
        return OpaqueBox(7)

    with trace_run("opaque_agent", store) as op_base:
        op_base.final_output = str(get_opaque().n)

    # Strict replay must refuse silently returning `'OpaqueBox(...)'` string!
    with pytest.raises(UnreplayableValueError):
        replay_trace(store, op_base.id, get_opaque)
    assert calls["opaque"] == 1
    store.close()


def test_scrubber_redacts_url_passwords_preserves_token_counts_and_hashes_before_redact() -> None:
    payload = {
        "db_url": "postgres://admin:s3cr3tpass@db.internal:5432/app",
        "redis_url": "redis://:hunter2@cache.internal:6379/0",
        "api_key": "secret-123",
        "auth_token": "tok-abc",
        "max_tokens": 1024,
        "token_count": 42,
        "prompt_tokens": 10,
        "tokenizer": "cl100k_base",
    }
    cleaned = scrub_data(payload)
    assert cleaned["db_url"] == "postgres://admin:[REDACTED]@db.internal:5432/app"
    assert cleaned["redis_url"] == "redis://:[REDACTED]@cache.internal:6379/0"
    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["auth_token"] == "[REDACTED]"
    assert cleaned["max_tokens"] == 1024
    assert cleaned["token_count"] == 42
    assert cleaned["prompt_tokens"] == 10
    assert cleaned["tokenizer"] == "cl100k_base"

    # Hashing happens before redaction so differing secrets/params never collide.
    assert canonical_hash("llm", {"max_tokens": 100}) != canonical_hash("llm", {"max_tokens": 200})
    assert canonical_hash("call", {"api_key": "key-a"}) != canonical_hash("call", {"api_key": "key-b"})
    assert canonical_hash("call", {"db": "postgres://u:p1@h/db"}) != canonical_hash("call", {"db": "postgres://u:p2@h/db"})


def test_api_token_auth_and_non_loopback_serve_guard(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "auth.db"
    monkeypatch.setenv("AGENT_REPLAY_DB", str(db_file))
    monkeypatch.setenv("AGENT_REPLAY_API_TOKEN", "test-secret-token")
    close_all_stores()
    client = TestClient(app)

    # Health remains public; API routes reject missing or wrong token.
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/traces").status_code == 401
    assert client.get("/api/traces", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/traces", headers={"Authorization": "Bearer test-secret-token"}).status_code == 200
    assert client.get("/api/traces", headers={"X-API-Key": "test-secret-token"}).status_code == 200
    close_all_stores()

    # CLI refuses binding 0.0.0.0 without AGENT_REPLAY_API_TOKEN or --insecure-no-auth.
    monkeypatch.delenv("AGENT_REPLAY_API_TOKEN", raising=False)
    monkeypatch.delenv("AGENT_REPLAY_ALLOW_UNAUTH", raising=False)
    res = CliRunner().invoke(cli_app, ["serve", "--host", "0.0.0.0", "--port", "8999"])
    assert res.exit_code != 0
    assert "Refusing to bind non-loopback" in res.output


async def test_async_strict_replay_roundtrips_exception_and_value(tmp_path: Path) -> None:
    store = TraceStore(tmp_path / "async_strict.db")

    @trace(name="async_op", span_type="tool")
    async def async_op(x: int) -> tuple[int, int]:
        if x < 0:
            raise ValueError("negative")
        return (x, x * 2)

    with trace_run("a", store) as tr_ok:
        tr_ok.final_output = list(await async_op(3))

    detail = store.get_trace_detail(tr_ok.id)
    assert detail is not None
    with trace_run("a", store, replay=ReplayContext(fixtures=detail.spans)):
        out = await async_op(3)
    assert out == (3, 6)

    with pytest.raises(ReplayMissError):
        with trace_run("a", store, replay=ReplayContext(fixtures=detail.spans)):
            await async_op(4)
    store.close()
