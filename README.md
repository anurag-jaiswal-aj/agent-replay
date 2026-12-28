# AgentReplay

[![Eval Gate](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml/badge.svg)](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml)
[![PyPI](https://img.shields.io/pypi/v/agentreplay-lab.svg?color=1d4ed8)](https://pypi.org/project/agentreplay-lab/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/LICENSE)

**Record Python AI agent runs to SQLite or JSON cassettes and replay them fail-closed in `pytest`.**

AgentReplay focuses on catching regression bugs in tool-calling Python agents:
- **Every argument is hashed by default** (including `self`/`cls`, inherited `__slots__`, `uuid`, `timestamp`, `nonce`, callables by `module.qualname`, and SDK kwargs like `temperature` or `system_instruction`). Opaque stateful objects whose `repr` contains a memory address fail loudly in `@trace` until you implement `__replay_key__(self)`.
- **Fail-closed strict replay:** changed arguments or missing spans raise `ReplayMissError` instead of returning stale data or running live tools. If the agent swallows the error with `except Exception:`, or skips a previously recorded span, `trace_run` raises `ReplayVerificationError` on exit.
- **Committed JSON cassettes:** export with `agentreplay export-cassette <id> --out golden.json` and replay directly in CI with `replay_cassette("golden.json", fn)` / `await areplay_cassette(...)`.
- **Call-path forks:** forks match recorded `parent/name#occ` call paths and overlap metadata instead of shifted live sequence numbers.
- **Faithful round-trips:** preserves built-in and custom exceptions (`KeyError` without doubled quotes, `OSError.errno`/`filename`/`filename2`, `JSONDecodeError`, dict + slotted attrs), `Enum` (including `StrEnum` and `IntEnum`), `init=False`/frozen dataclasses, Pydantic v2 aliases/`model_extra` (via `model_construct`), `tuple`/`set`/`frozenset`/`bytes`/`datetime`/`Decimal`, and real dicts containing `"__ar__"` or `"__ar_*"` keys. Redacted outputs (including mixed-key dicts, dataclasses, and bytes containing secrets) and opaque objects raise `UnreplayableValueError` rather than returning `"[REDACTED]"` or strings.

---

## Quick Example

```bash
pip install agentreplay-lab            # core replay library + CLI (no FastAPI/Uvicorn)
pip install "agentreplay-lab[server]"  # adds FastAPI + Uvicorn for `serve` & `http-proxy`
```

```python
from agent_replay import ReplayMissError, TraceStore, replay_cassette, replay_trace, trace, trace_run

store = TraceStore(".agentreplay/traces.db")

@trace(name="get_balance", span_type="tool")
def get_balance(user: str) -> dict:
    return {"user": user, "balance": 100}

# 1. Record once (live call runs)
with trace_run("bank", store) as base:
    base.final_output = get_balance("alice")

# 2. Export a portable JSON cassette for CI / pytest
cassette = store.export_cassette(base.id, name="bank_alice")

# 3. Strict replay from SQLite or cassette (0 live calls)
_, out = replay_trace(store, base.id, lambda: get_balance("alice"))
assert out == {"user": "alice", "balance": 100}

# 4. Changed argument raises instead of returning Alice's balance to Bob
try:
    replay_cassette(cassette, lambda: get_balance("bob"))
except ReplayMissError:
    print("Caught changed argument before calling any live tool.")
```

Pass `allow_live_fallback=True` only when you explicitly want replay misses to execute live tools.
Use `await areplay_trace(...)` / `await areplay_cassette(...)` inside an active async event loop, and `submit_traced(executor, fn, ...)` for `ThreadPoolExecutor` calls so `contextvars` propagate across threads.

---

## Security & Honest Limitations

- **API Auth & DNS Rebinding:** Set `AGENT_REPLAY_API_TOKEN` before exposing the API or HTTP proxy; both `agentreplay serve` and `agentreplay http-proxy` refuse non-loopback hosts without a token (unless `--insecure-no-auth` is passed). When `AGENT_REPLAY_API_TOKEN` is set, every route except `/api/health` (including `/docs`, `/redoc`, and `/openapi.json`) requires constant-time UTF-8 token auth **before** reading any request body. Without a token, an allowlist rejects foreign, empty, or malformed `Host` headers. Streaming/chunked bodies are capped mid-stream by `AGENT_REPLAY_MAX_BODY_BYTES` (default `5 MB`), and non-numeric `Content-Length` headers return `400`.
- **Centralized DB Scrubbing:** `TraceStore.save_trace()`, `save_span()`, `save_trace_atomic()`, `save_traces_atomic()`, `save_eval_run()`, `save_judge_feedback()`, `import_cassette()`, and `set_cached_judge()` scrub names, inputs, outputs, errors, metadata, eval results, notes, and decoded OTLP span event attributes at the write boundary using a linear-time `O(n)` URL redactor (userinfo passwords/tokens incl. `@`, token-only `https://secret@host`, query params, `#fragment` params, and comma-separated URLs) plus token regexes while preserving benign keys (`max_tokens`, `token_count`). Bytes payloads containing detectable secrets or secret JSON keys are replaced rather than base64-stored.
- **Hashing Secrets:** `canonical_hash()` hashes raw normalized inputs *before* redaction. By default it uses plain truncated SHA-256 (deterministic across machines); if inputs may contain low-entropy secrets (PINs/weak passwords), set `AGENT_REPLAY_HASH_KEY` to switch to keyed HMAC-SHA256.
- **Dashboard Token Handling:** The web console no longer embeds `NEXT_PUBLIC_API_TOKEN` in the client bundle. When API auth is enabled, enter a session token in-browser (kept only in `sessionStorage`); HTML report downloads use authenticated `fetch` + Blob download.
- **Snapshot Previews vs. Real Tests:** `fork_trace_snapshot` and `POST /api/traces/{id}/chaos-sweep` are **snapshot previews** that do *not* re-run agent code. To test real retries/recovery, use `replay_trace(..., chaos_rules=...)` or `agentreplay run --target module:func --replay <trace_id> --chaos rules.yaml`.
- **CI Regression Gate:** [`eval-gate.yml`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/.github/workflows/eval-gate.yml) imports the committed golden cassette [`examples/cassettes/support_triage_golden.json`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/examples/cassettes/support_triage_golden.json), runs `demo_agent.run_support_agent` against it (strict cassette replay, exact `issue_refund` count == 1 and arg checks, >\$250 manager cap == 0 refunds, prompt-injection fork, HTTP 500 fork expecting `status == "error"`), fails if any eval case or rule fails (including `max_tokens` and judge verdict when `use_judge: true`), and checks an intentional failing canary (`eval_regression_check.yaml`).
- **Adapters & Known Limits:** `wrap_openai()`, `wrap_gemini()` (including `client.aio`), and `instrument_httpx_client()` (default + `_mounts` transports) support sync and async calls, forks/`span_overrides`, Gemini `function_calls`/`candidates`, `client.stream()` SSE recording/replay (`text/event-stream`, 10 MB cap; incomplete, truncated, or compressed streams are marked `status="error"` rather than silently saved as `ok`), and recorded HTTP 4xx/5xx `httpx.Response` objects rather than raising `RuntimeError`. `agentreplay eval --trials N` re-scores stored traces (it does **not** re-execute live agent code). Single-node SQLite (WAL) is designed for local dev and CI, not multi-tenant hosted production.
- **Benchmarks:** Raw numbers and limitations are in [`benchmarks/RESULTS.md`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/benchmarks/RESULTS.md). The 6-prompt injection comparison showed `0/6` leaks on *both* arms (ceiling effect — zero discriminative power) with ~55% more tokens on the hardened prompt.

---

## Experimental Extras (Dashboard, Proxies, Evals, Playground)

These components live in the repo alongside the core replay library and should be treated as experimental / local-dev tools:

- **Web Console (`web/`):** Next.js 15 Paper-Light dashboard (Light/Dark toggle) with Overview telemetry, Latency Waterfall & DAG viewer, `⌘K` palette, trajectory diffing, eval history, snapshot previews, and a Gemini Playground / Prompt Arena.
- **Proxies:** `agentreplay mcp-proxy` (stdio JSON-RPC 2.0, defaults to `strict_hash`, skips spawning upstream in offline strict replay, answers `initialize`/`ping`/`tools/list`/`resources/list`/`prompts/list` from fixtures and `-32601` for unknown methods, keeps empty traces fail-closed, rejects non-dict params with `-32602`, returns `-32001` on miss or redacted replay, merges mixed batch replies by unordered non-null ID sets) and `agentreplay http-proxy` (experimental recording-only FastAPI reverse proxy via `[server]` extra — strips `authorization`/`x-api-key` when `AGENT_REPLAY_API_TOKEN` is set, forwards upstream auth otherwise, and runs hard chaos faults before calling upstream).
- **OTLP Receiver:** `POST /v1/traces` validates all attributes/timestamps/spanIds in memory and persists multi-trace payloads in a single SQLite transaction (`400` on malformed input, zero partial traces).
- **Eval CLI:** `agentreplay eval examples/eval_suite.yaml --fail-below 0.80` (deterministic rules including `tool_call_count`, `tool_arg_equals` with strict type equality, `expected_status`, DAG edit distance, and optional Gemini judge when `use_judge: true`).

### Screenshots

| Telemetry Overview | Traces Waterfall & Inspector |
|---|---|
| ![Telemetry Overview](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/overview-telemetry.png) | ![Traces Waterfall and Inspector](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/trace-waterfall.png) |

| Trajectory Diff DAG | Live Gemini Playground |
|---|---|
| ![Visual Diff DAG](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/visual-diff-dag.png) | ![Live Gemini Playground](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/playground-workbench.png) |

### Run Locally

```bash
git clone https://github.com/anurag-jaiswal-aj/agent-replay.git
cd agent-replay
cp .env.example .env       # Optional: add GEMINI_API_KEY (never committed)
docker compose up --build  # Bound to http://127.0.0.1:8000 & http://127.0.0.1:3000
```

Or from source:

```bash
uv sync --python 3.13 --extra server --extra dev --extra gemini
uv run pytest -v
(cd web && npm ci && npm run lint && npm test)
```
