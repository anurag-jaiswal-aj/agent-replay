# AgentReplay

[![Eval Gate](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml/badge.svg)](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml)
[![PyPI](https://img.shields.io/pypi/v/agentreplay-lab.svg?color=1d4ed8)](https://pypi.org/project/agentreplay-lab/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/LICENSE)

**Record Python AI agent runs to SQLite and strictly replay them in tests — with zero unintended live calls.**

If an argument changes during replay, AgentReplay raises `ReplayMissError` instead of serving stale data or silently calling a real tool. Recorded built-in exceptions keep their original type (not a wrapper), and dataclasses/Pydantic models/`tuple`/`set`/`bytes`/`datetime`/`Decimal` round-trip faithfully (opaque objects raise `UnreplayableValueError` instead of coming back as strings).

---

## Quick Example

```bash
pip install agentreplay-lab
```

```python
from agent_replay import ReplayMissError, TraceStore, trace, trace_run
from agent_replay.replay import replay_trace

store = TraceStore(".agentreplay/traces.db")

@trace(name="get_balance", span_type="tool")
def get_balance(user: str) -> dict:
    return {"user": user, "balance": 100}

# 1. Record once (live call runs)
with trace_run("bank", store) as base:
    base.final_output = get_balance("alice")

# 2. Strict replay with matching args (0 live calls, exact return value)
_, out = replay_trace(store, base.id, lambda: get_balance("alice"))
assert out == {"user": "alice", "balance": 100}

# 3. Changed argument raises instead of returning Alice's balance to Bob
try:
    replay_trace(store, base.id, lambda: get_balance("bob"))
except ReplayMissError:
    print("Caught changed argument before calling any live tool.")
```

*(Pass `allow_live_fallback=True` only when you explicitly want misses to hit live tools.)*

---

## Security & Honest Limitations

- **API Auth:** Set `AGENT_REPLAY_API_TOKEN` before exposing the server; `agentreplay serve` refuses non-loopback hosts (`0.0.0.0`) unless a token is set or `--insecure-no-auth` is passed. `docker-compose.yml` binds strictly to `127.0.0.1:8000` and `127.0.0.1:3000`.
- **Scrubbing vs. Hashing:** `canonical_hash()` hashes raw normalized inputs via SHA-256 *before* redaction (without storing secrets). `scrub_data()` redacts URL inline passwords (`postgres://user:pass@host/db`), `api_key`, `auth_token`, `AIza`/`AQ.`, `sk-`, `ghp_`/`github_pat_`, `AKIA`, Slack tokens, and JWTs while preserving benign keys like `max_tokens` and `token_count`.
- **Chaos Snapshot Previews:** `fork_trace_snapshot` and `POST /api/traces/{id}/chaos-sweep` are **snapshot previews** — they do *not* re-run agent code or compute a resilience score. To test real retry/recovery logic, run `agentreplay run --target module:func --replay <trace_id> --chaos rules.yaml`.
- **CI Regression Gate:** [`eval-gate.yml`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/.github/workflows/eval-gate.yml) executes [`examples/run_ci_agent.py`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/examples/run_ci_agent.py) live against `demo_agent.run_support_agent` (happy path, KB-311 >\$250 policy cap, strict replay + prompt injection, strict replay + HTTP 500) and separately verifies an intentional failing canary (`eval_regression_check.yaml`) is rejected.
- **Benchmarks:** Raw numbers and limitations are in [`benchmarks/RESULTS.md`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/benchmarks/RESULTS.md). The prompt-injection comparison showed `0/6` leaks on *both* arms with ~55% more tokens on the hardened prompt.
- **Storage:** Single-node SQLite (WAL) — built for local dev and CI, not multi-tenant hosted production.

---

## Optional Extras (Dashboard, Proxies, Evals, Playground)

Beyond the core SDK/replay engine, the repository also includes:

- **Web Console (`web/`):** Next.js 15 Paper-Light dashboard (with Light/Dark toggle) featuring an Overview telemetry page, Latency Waterfall & DAG viewer, `⌘K` palette, trajectory diffing, eval history, snapshot previews, and an experimental Gemini Playground / Prompt Arena.
- **Adapters & Proxies:** `wrap_gemini()`, `wrap_openai()`, `instrument_httpx_client()`, `POST /v1/traces` (OTLP/JSON), `agentreplay mcp-proxy` (stdio JSON-RPC 2.0), and `agentreplay http-proxy`.
- **Eval CLI:** `agentreplay eval examples/eval_suite.yaml --trials 3 --fail-below 0.80` (deterministic rules, DAG edit distance, optional Gemini judge with SQLite cache, `pass@k` summary).

### Screenshots

| Telemetry Overview | Traces Waterfall & Inspector |
|---|---|
| ![Telemetry Overview](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/overview-telemetry.png) | ![Traces Waterfall and Inspector](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/trace-waterfall.png) |

| Trajectory Diff DAG | Live Gemini Playground |
|---|---|
| ![Visual Diff DAG](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/visual-diff-dag.png) | ![Live Gemini Playground](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/playground-workbench.png) |

### Run the Full Stack Locally

```bash
git clone https://github.com/anurag-jaiswal-aj/agent-replay.git
cd agent-replay
cp .env.example .env       # Optional: add GEMINI_API_KEY (never committed)
docker compose up --build  # Bound to http://127.0.0.1:8000 & http://127.0.0.1:3000
```

Or from source:

```bash
uv sync --python 3.13 --extra dev --extra gemini
uv run pytest -v                              # 39 Python tests
(cd web && npm ci && npm run lint && npm test) # tsc + 14 TS tests
```
