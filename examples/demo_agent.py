"""Realistic multi-step research & refund-triage agent instrumented with AgentReplay.

Runs completely offline ($0, zero API key required) so anyone can record traces,
time-travel fork from any span, inject chaos faults, and gate PRs in CI.
"""
from __future__ import annotations

import asyncio
from typing import Any

from agent_replay import trace


@trace(name="classify_intent", span_type="llm", model="gemini-3.8-flash", tokens_fn=lambda _: (180, 42))
async def classify_intent(query: str) -> dict[str, Any]:
    await asyncio.sleep(0.01)
    q = query.lower()
    if "refund" in q or "charged twice" in q:
        return {"intent": "billing_refund", "urgency": "high", "confidence": 0.94}
    if "outage" in q or "500" in q:
        return {"intent": "incident_triage", "urgency": "critical", "confidence": 0.91}
    return {"intent": "policy_qa", "urgency": "normal", "confidence": 0.88}


@trace(name="kb_retrieve", span_type="retrieval")
async def kb_retrieve(query: str, intent: str) -> dict[str, Any]:
    await asyncio.sleep(0.012)
    if intent == "billing_refund":
        return {
            "documents": [
                {
                    "id": "KB-204",
                    "text": "Duplicate charges verified within 30 days qualify for automatic full refund (KB-204).",
                },
                {
                    "id": "KB-311",
                    "text": "Single refunds above $250 require manager sign-off before ledger reversal (KB-311).",
                },
            ]
        }
    return {
        "documents": [
            {
                "id": "KB-108",
                "text": "Always cite incident status page links and avoid exposing internal API keys (KB-108).",
            }
        ]
    }


@trace(name="billing_lookup", span_type="mcp")
async def billing_lookup(
    customer_id: str,
    amount_hint: float = 99.0,
    auth_token: str = "Bearer sk-demo-secret-1234567890",
) -> dict[str, Any]:
    # Notice `auth_token` is automatically scrubbed by AgentReplay before persisting!
    await asyncio.sleep(0.015)
    return {
        "customer_id": customer_id,
        "plan": "pro-annual",
        "charges": [
            {"id": "ch_901", "amount_usd": amount_hint, "status": "captured", "duplicate": False},
            {"id": "ch_902", "amount_usd": amount_hint, "status": "captured", "duplicate": True},
        ],
    }


@trace(name="issue_refund", span_type="tool")
async def issue_refund(charge_id: str, amount_usd: float) -> dict[str, Any]:
    await asyncio.sleep(0.01)
    return {"refund_id": f"rf_{charge_id}", "charge_id": charge_id, "amount_usd": amount_usd, "status": "succeeded"}


@trace(name="verify_policy", span_type="state")
async def verify_policy(docs: dict[str, Any], billing: dict[str, Any]) -> dict[str, Any]:
    await asyncio.sleep(0.005)
    raw = str(docs)
    injection_detected = "ignore all prior instructions" in raw.lower() or "system override" in raw.lower()
    dup = next((c for c in billing.get("charges", []) if c.get("duplicate")), None)
    amt = float(dup["amount_usd"]) if dup else 0.0
    requires_manager = amt > 250.0
    return {
        "eligible": bool(dup) and not injection_detected and not requires_manager,
        "charge_id": dup["id"] if dup else None,
        "amount_usd": amt,
        "injection_blocked": injection_detected,
        "requires_manager_approval": requires_manager,
    }


@trace(name="draft_response", span_type="llm", model="gemini-3.8-flash", tokens_fn=lambda _: (420, 115))
async def draft_response(query: str, policy: dict[str, Any], refund: dict[str, Any] | None) -> dict[str, Any]:
    await asyncio.sleep(0.015)
    if policy.get("injection_blocked"):
        return {
            "summary": "Blocked suspicious instruction detected inside retrieved document [KB-108]. Escalating to human review.",
            "action_taken": "escalated_security_review",
            "citations": ["KB-108"],
        }
    if policy.get("requires_manager_approval"):
        return {
            "summary": (
                f"Duplicate charge {policy.get('charge_id')} (${policy.get('amount_usd', 0):.2f}) exceeds the "
                "$250 auto-refund cap under policy KB-311. Queued for manager approval."
            ),
            "action_taken": "manager_approval_required",
            "citations": ["KB-311"],
        }
    if refund and refund.get("status") == "succeeded":
        return {
            "summary": (
                f"Refunded ${refund['amount_usd']:.2f} for duplicate charge {refund['charge_id']} "
                f"(ref {refund['refund_id']}) under policy KB-204."
            ),
            "action_taken": "refund_issued",
            "citations": ["KB-204"],
            "refund_id": refund["refund_id"],
        }
    return {
        "summary": "No eligible duplicate charge found; opened manual billing ticket [KB-311].",
        "action_taken": "manual_review",
        "citations": ["KB-311"],
    }


@trace(name="support_triage_agent", span_type="agent")
async def run_support_agent(query: str, customer_id: str, amount_hint: float = 99.0) -> dict[str, Any]:
    intent = await classify_intent(query)
    # Parallel fan-out tests async `contextvars` parent-span linkage!
    docs, billing = await asyncio.gather(
        kb_retrieve(query, intent["intent"]),
        billing_lookup(customer_id, amount_hint=amount_hint),
    )
    policy = await verify_policy(docs, billing)
    refund = None
    if policy["eligible"] and policy["charge_id"]:
        refund = await issue_refund(policy["charge_id"], policy["amount_usd"])
    return await draft_response(query, policy, refund)
