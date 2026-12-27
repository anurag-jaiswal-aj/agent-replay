"""Minimal stdio MCP server (JSON-RPC 2.0) to demo `agentreplay mcp-proxy` at $0.

Usage:
    echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"lookup_order","arguments":{"order_id":"ORD-42"}}}' \\
      | uv run agentreplay mcp-proxy --command "uv run python examples/mock_mcp_server.py"
"""
from __future__ import annotations

import json
import sys


def handle(msg: dict) -> dict | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "mock-commerce-mcp", "version": "0.1.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": [
                    {
                        "name": "lookup_order",
                        "description": "Fetch order details by order_id",
                    }
                ]
            },
        }
    if method == "tools/call":
        tool = params.get("name")
        args = params.get("arguments") or {}
        if tool == "lookup_order":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "order_id": args.get("order_id", "ORD-0"),
                                    "status": "delivered",
                                    "amount_usd": 129.0,
                                    "eligible_for_refund": True,
                                }
                            ),
                        }
                    ]
                },
            }
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Unknown tool: {tool}"}}
    if msg_id is not None:
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    return None


def main() -> None:
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        msg = json.loads(stripped)
        reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
