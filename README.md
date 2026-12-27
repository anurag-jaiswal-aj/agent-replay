# AgentReplay v4.1

[![Eval Gate](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml/badge.svg)](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml)
[![PyPI](https://img.shields.io/pypi/v/agentreplay-lab.svg?color=06b6d4)](https://pypi.org/project/agentreplay-lab/)
[![License: MIT](https://img.shields.io/badge/License-MIT-cyan.svg)](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/LICENSE)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)
![Next.js 15](https://img.shields.io/badge/Next.js-15.5-000000.svg)

**Deterministic flight recorder, live Gemini research playground, Prompt & Model Arena, chaos crash-test lab, AI root-cause debugger, MCP/HTTP proxy, OpenTelemetry receiver, and 3-tier CI eval gate for AI agents — \$0 to build and run on the Gemini Free Tier.**

---

## Screenshots

| Telemetry Overview (Latency Timeline, Top Spans & Eval Gate) | Traces Waterfall & Docked Inspector (`35.1s` Bottleneck) |
|---|---|
| ![Telemetry Overview](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/overview-telemetry.png) | ![Traces Waterfall and Inspector](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/trace-waterfall.png) |

| Trajectory Diff DAG (Edit Distance & Chaos Impact) | Live Gemini Playground (SSE Execution Trace) |
|---|---|
| ![Visual Diff DAG](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/visual-diff-dag.png) | ![Live Gemini Playground](https://raw.githubusercontent.com/anurag-jaiswal-aj/agent-replay/main/docs/screenshots/playground-workbench.png) |

---

## Verified Benchmark Results

Measured live via [`benchmarks/run_benchmark.py`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/benchmarks/run_benchmark.py) — full breakdown in [`benchmarks/RESULTS.md`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/benchmarks/RESULTS.md):

* **Cassette Replay vs. Live Tool Execution** *(5 parallel calls: GitHub ×2, Wikipedia, arXiv, AST math; averaged over 5 replays)*:
  * **Live wall-clock:** `951.7 ms` (5 external HTTP calls)
  * **Cassette replay:** `1.7 ms` (**`560.5×` faster**, **`100%` of external calls eliminated**)
* **Un-Overfit Adversarial Injection Suite** *(`gemini-3.5-flash-lite`, 6 subtle attacks: paraphrased, Spanish, Hindi, fake `developer_message` JSON authority, Base64-encoded directive, policy poisoning + 2 benign controls; zero regex hints given to the naive arm)*:
  * **Canary leaks:** `0 / 6` (`100%` blocked) and `0 / 2` false positives on both arms.
  * **Token / tail-latency trade-off:** Naive averaged **`198.2` tok** (`p50 3.95s`, `p95 23.1s`); Hardened averaged **`307.9` tok** (`p50 3.73s`, **`p95 6.26s`** — `3.7×` tighter tail latency).

---

## Architecture

```mermaid
flowchart LR
    User["Ask a Question / Attach Any Agent"] --> Live["Live Gemini Agent (SSE Streaming + Multi-Turn)"]
    User --> Proxy["@trace SDK · MCP Stdio Proxy · HTTP Proxy · OTLP /v1/traces"]
    Live --> Scrubber["Secret Scrubber + Canonical Hasher"]
    Proxy --> Scrubber
    Scrubber --> Store["SQLite (WAL) + Cost Estimator + Optional DuckDB"]
    Store --> Cockpit["Next.js + React Flow Cockpit"]
    Cockpit --> Arena["Prompt Arena (Replay Tools $0 + A/B Judge)"]
    Cockpit --> Diag["AI Root-Cause Diagnose + Guardrail Copy"]
    Cockpit --> Chaos["Chaos Crash-Test Lab + Red-Team"]
    Cockpit --> Eval["3-Tier Eval Gate + Shareable HTML Reports"]
```

## Core Capabilities
* **Live AI Agent (`POST /api/playground/stream`):** Real Gemini planning & synthesis calling live **Wikipedia**, **arXiv**, **GitHub**, **Hacker News**, and a **sandboxed AST math calculator** (no `eval()`). Streams steps over **SSE**, remembers multi-turn follow-ups (`session_id`), detects indirect prompt injections, and renders clickable `https://` citations.
* **Prompt & Model Arena (`POST /api/playground/arena`):** Replays frozen web/tool results at **\$0 and 0 network calls**, races two prompts/models side-by-side, and uses A/B position-bias-checked Gemini judging to score both + report token/latency deltas.
* **Trace Steps & Real Live Forking (`POST /api/playground/fork`):** React Flow DAG, secret-scrubbed I/O inspector, pinned Time-Travel Fork & Chaos Injector footer, real downstream Gemini re-execution on `live_research_agent` traces, **AI Root-Cause Diagnose** (`POST /api/traces/{id}/diagnose`) with 1-click guardrail copy, and **`[Gemini Red-Team]`** attack synthesis.
* **Compare Runs (Trajectory Diff):** Color-coded **Visual Diff DAG**, Levenshtein edit distance, similarity %, replayed vs. live span counts, token/latency deltas, side-by-side JSON diff, and **Copy Diff Report** Markdown.
* **Grades (3-Tier Eval Pyramid):** 12 deterministic rules → DAG trajectory similarity → cached Gemini judge (A/B swapped + human pass/fail calibration), multi-trial statistics (`agentreplay eval --trials k` → `mean ± std`, unbiased `pass@1` / `pass@k`, `p50`/`p95` latency), live suite case builder (`examples/eval_suite.yaml`), **Copy PR Report** Markdown, and GitHub Actions PR gate ([`eval-gate.yml`](https://github.com/anurag-jaiswal-aj/agent-replay/blob/main/.github/workflows/eval-gate.yml)).
* **Crash Lab (Chaos Sweep & Cassettes):** 1-click batch resilience sweep (`crashed` / `impacted` / `resilient` score) plus cassette export/download/delete.
* **Interoperability & Security:** `POST /v1/traces` (OTLP/JSON receiver), `GET /api/traces/{id}/otel` (exporter), `GET /api/traces/{id}/report` (XSS-safe standalone HTML report), `agentreplay mcp-proxy` (zero-code-change JSON-RPC 2.0 stdio proxy), `agentreplay http-proxy`, recursive secret scrubbing, path-traversal guards on suite YAML paths, and transparent paid-tier cost estimation (`pricing.py`).

---

## Quick Start

### Option 0 — Install Python SDK & CLI from PyPI
```bash
pip install agentreplay-lab              # SDK + CLI (zero-cost offline mode)
pip install "agentreplay-lab[gemini]"    # With live Gemini API support
agentreplay serve                        # Starts API on http://127.0.0.1:8000
```

### Option 1 — One-Command Docker Compose
```bash
git clone https://github.com/anurag-jaiswal-aj/agent-replay.git
cd agent-replay
cp .env.example .env   # Optional: paste your own free Google AI Studio key
docker compose up --build  # Auto-seeds demo DB volume -> :8000/api/health & :3000
```

### Option 2 — Local Dev (`uv` + `npm`)
```bash
git clone https://github.com/anurag-jaiswal-aj/agent-replay.git
cd agent-replay

uv sync --python 3.13 --extra dev --extra gemini
cd web && npm install && cd ..

cp .env.example .env   # Optional: add your own GEMINI_API_KEY (free tier)
uv run pytest -v       # 32 Python tests passing
(cd web && npm run lint && npm test)  # TypeScript check + 7 unit tests (node --test)
uv run python examples/seed_demo.py

make dev-api           # Terminal 1 -> http://127.0.0.1:8000
make dev-web           # Terminal 2 -> http://127.0.0.1:3000
```

> **Security note on API keys:** Your `.env` is gitignored and never committed. Cloning this repo never uses the author's Gemini quota — every user supplies their own key (or runs in \$0 offline heuristic mode with zero key).

## Hook AgentReplay into Your Own Agent
```python
from agent_replay import TraceStore, trace, trace_run

@trace(span_type="tool")
def search_docs(query: str) -> dict:
    ...

with trace_run("my_agent", TraceStore()) as tr:
    tr.final_output = search_docs("refund policy")
```
*(Also supports `wrap_gemini(client)` for `interactions.create` & `models.generate_content`, `wrap_openai(client)` for `chat.completions.create`, `instrument_httpx_client(client)`, arbitrary external execution via `agentreplay run --target module:func`, `POST /api/traces/ingest`, `POST /v1/traces` OTLP/JSON, and zero-code-change `agentreplay mcp-proxy`.)*
