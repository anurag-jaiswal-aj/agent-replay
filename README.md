# AgentReplay v3.0

[![Eval Gate](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml/badge.svg)](https://github.com/anurag-jaiswal-aj/agent-replay/actions/workflows/eval-gate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-cyan.svg)](LICENSE)

**Real-time AI Agent Flight Recorder, Live Gemini Research Playground, Prompt & Model Arena, Chaos Crash-Test Lab, Auto-Root-Cause Debugger, and 3-Tier Regression Eval Platform — \$0 on the Gemini Free Tier.**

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

## Features at a Glance
* **Live AI Agent (`POST /api/playground/stream`):** Real Gemini planning & synthesis calling live **Wikipedia**, **arXiv**, **GitHub**, **Hacker News**, and a **sandboxed AST math calculator** (no `eval()`). Streams every step live over **SSE**, remembers follow-up turns (`session_id`), flags hidden prompt-injection attacks, and turns `github:`, `wikipedia:`, and `hn:` citations into real clickable links.
* **Prompt & Model Arena (`POST /api/playground/arena`):** Replays frozen web/tool results at **\$0 and 0 network calls**, races two prompts or Gemini models side-by-side, and uses A/B position-bias-checked Gemini judging to declare a winner + token/latency deltas.
* **Trace Steps & Real Live Forking (`POST /api/playground/fork`):** Visual React Flow DAG, secret-scrubbed I/O inspector, pinned Time-Travel Fork & Chaos Injector footer, real downstream Gemini re-execution on `live_research_agent` traces, **AI Root-Cause Diagnose** (`POST /api/traces/{id}/diagnose`) with 1-click guardrail copy, and **`[Gemini Red-Team]`** attack synthesis.
* **Compare Runs (Trajectory Diff):** Color-coded **Visual Diff DAG**, Levenshtein edit distance, similarity %, replayed vs. live span counts, token/latency deltas, side-by-side JSON diff, and **Copy Diff Report** Markdown.
* **Grades (3-Tier Eval Pyramid):** 12 deterministic rules → DAG similarity → cached Gemini judge (with human pass/fail calibration & agreement %), live suite case builder (`examples/eval_suite.yaml`), **Copy PR Report** Markdown, and GitHub Actions PR gate (`.github/workflows/eval-gate.yml`).
* **Crash Lab (Chaos Sweep & Cassettes):** 1-click batch resilience sweep (`crashed` / `impacted` / `resilient` score) plus cassette export/download/delete.
* **OpenTelemetry, Proxies & Shareable Reports:**
  * `POST /v1/traces` (OTLP/JSON receiver) & `GET /api/traces/{id}/otel` (exporter)
  * `GET /api/traces/{id}/report` (self-contained, XSS-safe, shareable dark-mode HTML file)
  * `agentreplay mcp-proxy` (zero-code-change JSON-RPC 2.0 stdio proxy) & `agentreplay http-proxy`
  * Paid-tier equivalent cost estimator + \$0 Free Tier transparency (`pricing.py`)

## Quick Start
```bash
git clone https://github.com/anurag-jaiswal-aj/agent-replay.git
cd agent-replay

# 1. Install (with optional live Gemini SDK)
uv sync --python 3.13 --extra dev --extra gemini
cd web && npm install && cd ..

# 2. (Optional, $0 Free Tier) Add your Google AI Studio key to gitignored .env
cp .env.example .env
# Edit .env: GEMINI_API_KEY=...

# 3. Verify tests & seed demo traces
uv run pytest -v
uv run python examples/seed_demo.py

# 4. Run Backend (:8000) & Dashboard (:3000)
make dev-api   # Terminal 1
make dev-web   # Terminal 2
```

Open `http://localhost:3000` and try the **Live AI Agent** presets right away (`Compare FastAPI vs Django`, `Latest AI Agent Papers`, `Mars Travel Time`, or `Prompt Injection Stress Test`).

## Hook AgentReplay into Your Own Agent
```python
from agent_replay import TraceStore, trace, trace_run

@trace(span_type="tool")
def search_docs(query: str) -> dict:
    ...

with trace_run("my_agent", TraceStore()) as tr:
    tr.final_output = search_docs("refund policy")
```
*(Also supports `wrap_gemini(client)`, `instrument_httpx_client(client)`, `POST /api/traces/ingest`, `POST /v1/traces` OTLP/JSON, and zero-code-change `agentreplay mcp-proxy`.)*
