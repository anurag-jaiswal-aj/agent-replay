"""Transparent paid-tier equivalent cost estimator for Gemini API traces.

On the Gemini API Free Tier your actual bill is $0.00. These reference rates show
what the same workload would cost in production (and how much cassette replay saves).
"""
from __future__ import annotations

from typing import Any

from .models import Span, TraceDetail

# USD per 1M tokens (input, output) — standard paid-tier reference rates.
MODEL_RATES_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-3.6-flash": (1.00, 5.00),
    "gemini-3.5-flash-lite": (0.20, 0.80),  # reference estimate
    "gemini-3.1-flash-lite": (0.20, 0.80),  # reference estimate
}
DEFAULT_RATE = (0.20, 0.80)


def _rates(model: str | None) -> tuple[float, float]:
    if not model:
        return DEFAULT_RATE
    m = model.lower()
    for key, pair in MODEL_RATES_PER_1M.items():
        if key in m:
            return pair
    return DEFAULT_RATE


def estimate_span_cost_usd(sp: Span) -> float:
    if sp.replayed_from_span_id:
        return 0.0
    in_rate, out_rate = _rates(sp.model)
    return (sp.tokens_in * in_rate + sp.tokens_out * out_rate) / 1_000_000.0


def estimate_trace_cost(detail: TraceDetail) -> dict[str, Any]:
    live_usd = sum(estimate_span_cost_usd(s) for s in detail.spans)
    replayed_spans = [s for s in detail.spans if s.replayed_from_span_id and s.replayed_from_span_id != "override"]
    # Conservative estimate for saved replayed LLM/tool latency (avoided network round-trips)
    saved_tool_calls = sum(1 for s in replayed_spans if s.span_type in ("retrieval", "mcp", "tool"))
    return {
        "estimated_usd": round(live_usd, 6),
        "actual_free_tier_usd": 0.0,
        "replayed_spans": len(replayed_spans),
        "saved_tool_calls": saved_tool_calls,
    }


def estimate_tokens_cost(tokens_in: int, tokens_out: int, model: str | None = None) -> float:
    in_rate, out_rate = _rates(model)
    return round((tokens_in * in_rate + tokens_out * out_rate) / 1_000_000.0, 6)
