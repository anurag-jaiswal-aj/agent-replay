# AgentReplay

**Deterministic flight recorder, MCP/HTTP proxy interceptor, time-travel fork engine, chaos resilience tester, and 3-tier regression eval platform for AI agents — \$0 to build and run.**

```mermaid
flowchart LR
    Agent["Python / TS / MCP Agent"] --> Proxy["@trace SDK · MCP stdio Proxy · HTTP Proxy · /api/traces/ingest"]
    Proxy --> Scrubber["Secret Scrubber + Canonical Hasher"]
    Scrubber --> Store["SQLite (WAL) + Optional DuckDB Analytics"]
    Store --> UI["Next.js + React Flow DAG Cockpit"]
    UI --> Fork["Time-Travel Fork & Cassette Replay"]
    Fork --> Sweep["Chaos Injector + Resilience Sweep"]
    Sweep --> Eval["3-Tier Eval Pyramid (Rules -> Diff -> Judge)"]
    Eval --> CI["GitHub Actions PR Gate"]
```

## Quick Start (\$0, No API Key Required)

### 1. Install, Test & Seed Demo Traces
```bash
uv sync --python 3.13 --extra dev
uv run pytest -v
uv run python examples/seed_demo.py
```

### 2. Start Backend API (`:8000`) & Dashboard (`:3000`)
```bash
# Terminal 1
uv run agentreplay serve --port 8000

# Terminal 2
cd web && npm install && npm run dev
```

Open `http://localhost:3000`:
* **Trace DAG & Fork** — interactive React Flow graph, secret-scrubbed I/O inspector, sticky Time-Travel Fork & Chaos Injector footer, red-team suggestions, **Add Eval**, **OTLP**, and **JSON/cassette** exports.
* **Trajectory Diff** — **color-coded Visual Diff DAG** + Levenshtein edit distance, similarity %, replayed vs. live span counts, token/latency deltas, and side-by-side payload diffs.
* **Eval Pyramid** — 12 deterministic rules → DAG similarity → cached Gemini 3.8 Flash judge (or offline heuristic), human pass/fail calibration feedback, historical run trend bar, and **live suite case promotion/deletion** synced to `examples/eval_suite.yaml`.
* **Chaos & Cassettes** — 1-click Chaos Resilience Sweep scoring crash vs. impacted vs. resilient across all generated red-team faults, plus full JSON cassette download/delete management.
* **Run Live Trace** — execute `support_triage_agent` live from the dashboard with custom prompts, charge amounts (`> $250` triggers `KB-311` manager approval), and optional wire chaos faults.

## OpenTelemetry (OTLP/JSON) Interoperability
Point any OTLP/JSON exporter at `POST http://127.0.0.1:8000/v1/traces` (secrets inside span attributes are scrubbed automatically), or export any recorded trace back to standard OTLP/JSON via `GET /api/traces/{id}/otel` (or the **OTLP** button in the UI).

## Zero-Code-Change MCP Stdio Proxy
Drop `agentreplay mcp-proxy` in front of **any** stdio MCP server (Cursor, Claude Desktop, Antigravity, LangGraph, etc.):

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"lookup_order","arguments":{"order_id":"ORD-42"}}}' \
  | uv run agentreplay mcp-proxy --command "uv run python examples/mock_mcp_server.py" --name commerce-mcp
```

Replay a recorded MCP trace at zero upstream cost or inject wire-level faults:
```bash
uv run agentreplay mcp-proxy --command "uv run python examples/mock_mcp_server.py" --replay <trace_id>
uv run agentreplay mcp-proxy --command "uv run python examples/mock_mcp_server.py" --chaos examples/chaos_rules.yaml
```

## HTTP Reverse Proxy & Remote Trace Ingestion
```bash
# Proxy any LLM/tool REST endpoint (auto-scrubs auth headers & extracts token usage)
uv run agentreplay http-proxy --target https://generativelanguage.googleapis.com --port 8081

# Or push traces directly from TypeScript / Go / curl:
curl -X POST http://127.0.0.1:8000/api/traces/ingest \
  -H "Content-Type: application/json" \
  -d '{"agent_name":"ts_agent","version_tag":"v1","spans":[{"span_type":"tool","name":"search","input_data":{"q":"refund"},"output_data":{"hits":2}}]}'
```

## Python One-Line SDK Adapters
```python
from google import genai
from agent_replay import TraceStore, trace_run, wrap_gemini, instrument_httpx_client

client = wrap_gemini(genai.Client())
store = TraceStore(".agentreplay/traces.db")

with trace_run("my_agent", store, tags=["baseline"]) as tr:
    res = client.interactions.create(model="gemini-3.8-flash", input="Summarize refund policy")
    tr.final_output = res.output_text
```

## Full CLI Reference
```bash
uv run agentreplay list
uv run agentreplay diff <baseline_id> <candidate_id>
uv run agentreplay fork <trace_id> --chaos-target billing_lookup --fault http_500
uv run agentreplay chaos-sweep <trace_id>
uv run agentreplay redteam <trace_id>
uv run agentreplay export-cassette <trace_id> --out cassette.json
uv run agentreplay eval examples/eval_suite.yaml --fail-below 0.78 --report eval-report.md
```

## Optional Extras
* **DuckDB analytics:** `uv sync --python 3.13 --extra dev --extra analytics`
* **Live Gemini 3.8 Flash judge & red-team (free tier, A/B position-bias checked & SQLite-cached):**
  ```bash
  uv sync --python 3.13 --extra dev --extra gemini
  export GEMINI_API_KEY="your-free-ai-studio-key"
  uv run agentreplay eval examples/eval_suite.yaml --judge
  ```
