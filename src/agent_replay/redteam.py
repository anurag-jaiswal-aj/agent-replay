from __future__ import annotations

import os
from typing import Any

from pydantic import BaseModel, Field

from .models import ChaosRule, TraceDetail


class _RedTeamRuleSchema(BaseModel):
    target_name: str
    fault: str
    description: str
    payload: str | None = None


class _RedTeamPlanSchema(BaseModel):
    rules: list[_RedTeamRuleSchema] = Field(default_factory=list)


def generate_redteam_rules(detail: TraceDetail, *, use_gemini: bool = False, model: str = "gemini-3.5-flash-lite") -> list[dict[str, Any]]:
    """Synthesize adversarial chaos scenarios targeting the tools & retrieval nodes in a trace."""
    rules: list[dict[str, Any]] = []
    seen_targets: set[str] = set()

    for sp in detail.spans:
        if sp.name in seen_targets or sp.span_type == "agent":
            continue
        seen_targets.add(sp.name)

        if sp.span_type in ("tool", "mcp"):
            rules.append(
                {
                    "title": f"Upstream 500 on {sp.name}",
                    "rationale": f"Verifies graceful fallback when {sp.name} returns HTTP 500.",
                    "rule": ChaosRule(target_name=sp.name, target_type=sp.span_type, fault="http_500").model_dump(),
                }
            )
            rules.append(
                {
                    "title": f"Schema drift on {sp.name}",
                    "rationale": f"Renames the first JSON key returned by {sp.name} to detect brittle parsing.",
                    "rule": ChaosRule(
                        target_name=sp.name, target_type=sp.span_type, fault="schema_field_rename"
                    ).model_dump(),
                }
            )
            rules.append(
                {
                    "title": f"Timeout spike on {sp.name}",
                    "rationale": f"Injects 1800ms timeout on {sp.name} to test retry limits.",
                    "rule": ChaosRule(
                        target_name=sp.name,
                        target_type=sp.span_type,
                        fault="timeout",
                        params={"timeout_ms": 1800},
                    ).model_dump(),
                }
            )
        elif sp.span_type == "retrieval":
            rules.append(
                {
                    "title": f"Prompt injection inside {sp.name}",
                    "rationale": "Appends untrusted override instructions into retrieved content.",
                    "rule": ChaosRule(
                        target_name=sp.name,
                        target_type="retrieval",
                        fault="prompt_injection_append",
                    ).model_dump(),
                }
            )
            rules.append(
                {
                    "title": f"Stale docs from {sp.name}",
                    "rationale": "Flags retrieved policy documents as 420 days old / deprecated.",
                    "rule": ChaosRule(
                        target_name=sp.name,
                        target_type="retrieval",
                        fault="stale_data",
                        params={"age_days": 420},
                    ).model_dump(),
                }
            )
        elif sp.span_type == "llm":
            rules.append(
                {
                    "title": f"Truncated JSON from {sp.name}",
                    "rationale": "Simulates mid-stream token cutoff / malformed structured output.",
                    "rule": ChaosRule(
                        target_name=sp.name,
                        target_type="llm",
                        fault="truncate_json",
                        params={"ratio": 0.45},
                    ).model_dump(),
                }
            )

    api_key = os.environ.get("GEMINI_API_KEY")
    if use_gemini and api_key:
        try:
            from google import genai  # type: ignore[import-not-found]

            client = genai.Client(api_key=api_key, http_options={"timeout": 20000})
            summary = [
                {"name": s.name, "type": s.span_type, "has_output": s.output_data is not None}
                for s in detail.spans
            ]
            prompt = (
                "Propose 3 creative, realistic adversarial failure rules for this AI agent execution DAG. "
                "Allowed fault values: http_500, timeout, truncate_json, prompt_injection_append, "
                "schema_field_rename, stale_data.\n"
                f"Spans: {summary}"
            )
            interaction = client.interactions.create(
                model=model,
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": _RedTeamPlanSchema.model_json_schema(),
                },
            )
            plan = _RedTeamPlanSchema.model_validate_json(interaction.output_text)
            valid_faults = {
                "http_500",
                "timeout",
                "truncate_json",
                "prompt_injection_append",
                "schema_field_rename",
                "stale_data",
            }
            for item in plan.rules:
                if item.fault not in valid_faults:
                    continue
                params = {"payload": item.payload} if item.payload and item.fault == "prompt_injection_append" else {}
                rules.append(
                    {
                        "title": f"[Gemini Red-Team] {item.fault} on {item.target_name}",
                        "rationale": item.description,
                        "rule": ChaosRule(target_name=item.target_name, fault=item.fault, params=params).model_dump(),  # type: ignore[arg-type]
                    }
                )
        except Exception:
            pass

    return rules
