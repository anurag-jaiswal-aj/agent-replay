"""AgentReplay FastAPI application — local-first flight recorder, replay, and eval API."""
from __future__ import annotations

import hmac
import json
import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ._version import __version__
from .routers import cassettes, evals, playground, traces
from .routers.deps import close_all_stores, load_env_if_needed

DEFAULT_CORS_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]
DEFAULT_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}
DEFAULT_MAX_BODY_BYTES = 5 * 1024 * 1024


def _cors_origins() -> list[str]:
    extra = os.environ.get("AGENT_REPLAY_CORS_ORIGINS", "")
    if not extra.strip():
        return list(DEFAULT_CORS_ORIGINS)
    return [o.strip() for o in extra.split(",") if o.strip() and o.strip() != "*"]


def _allowed_hosts() -> set[str]:
    raw = os.environ.get("AGENT_REPLAY_ALLOWED_HOSTS", "")
    if raw.strip():
        return {h.strip().lower() for h in raw.split(",") if h.strip() and h.strip() != "*"}
    hosts = set(DEFAULT_ALLOWED_HOSTS)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        hosts.add("testserver")
    return hosts


def _max_body_bytes() -> int:
    raw = os.environ.get("AGENT_REPLAY_MAX_BODY_BYTES", "")
    try:
        val = int(raw) if raw.strip() else DEFAULT_MAX_BODY_BYTES
        return val if val > 0 else DEFAULT_MAX_BODY_BYTES
    except ValueError:
        return DEFAULT_MAX_BODY_BYTES


def _extract_hostname(host_header: str) -> str:
    h = host_header.strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        if end == -1:
            return h
        rest = h[end + 1 :]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return h
        return h[: end + 1]
    if h.count(":") == 1:
        return h.split(":", 1)[0].strip()
    return h


def _header_value(headers: list[tuple[bytes, bytes]], name: bytes) -> str:
    for k, v in headers:
        if k.lower() == name:
            return v.decode("latin-1")
    return ""


async def _send_json_error(send: Any, status: int, detail: str) -> None:
    payload = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class _PayloadTooLargeError(Exception):
    pass


class SecurityGuardMiddleware:
    """Pure ASGI guard: Host allowlist (incl. empty Host), pre-body token auth, streaming byte cap."""

    def __init__(self, app: Any, *, exempt_paths: set[str] | None = None) -> None:
        self.app = app
        self.exempt_paths = exempt_paths if exempt_paths is not None else {"/api/health"}

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", ""))
        headers: list[tuple[bytes, bytes]] = list(scope.get("headers") or [])
        expected = os.environ.get("AGENT_REPLAY_API_TOKEN", "")

        # 1. Mitigate DNS rebinding when running without a token — reject EMPTY Host too!
        if not expected:
            hostname = _extract_hostname(_header_value(headers, b"host"))
            if not hostname or hostname not in _allowed_hosts():
                await _send_json_error(send, 400, f"Invalid or missing Host header: {hostname!r}")
                return

        # 2. Authenticate BEFORE reading ANY request body bytes (prevents pre-auth OOM DoS).
        if expected and method != "OPTIONS" and path not in self.exempt_paths:
            auth = _header_value(headers, b"authorization")
            bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            provided = bearer or _header_value(headers, b"x-api-key").strip()
            if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
                await _send_json_error(send, 401, "Missing or invalid API token")
                return

        # 3. Validate Content-Length and enforce a streaming byte cap without buffering unbounded RAM.
        if method in ("POST", "PUT", "PATCH"):
            max_bytes = _max_body_bytes()
            cl_raw = _header_value(headers, b"content-length").strip()
            if cl_raw:
                if not cl_raw.isdigit():
                    await _send_json_error(send, 400, f"Invalid Content-Length header: {cl_raw!r}")
                    return
                if int(cl_raw) > max_bytes:
                    await _send_json_error(send, 413, f"Request body exceeds {max_bytes} bytes")
                    return

            # Pre-read strictly up to max_bytes + 1 chunk-by-chunk (handles chunked & spoofed Content-Length).
            chunks: list[dict[str, Any]] = []
            seen_bytes = 0
            while True:
                msg = await receive()
                if msg.get("type") != "http.request":
                    chunks.append(msg)
                    break
                body_part = msg.get("body", b"") or b""
                seen_bytes += len(body_part)
                if seen_bytes > max_bytes:
                    await _send_json_error(send, 413, f"Request body exceeds {max_bytes} bytes")
                    return
                chunks.append(msg)
                if not msg.get("more_body", False):
                    break

            idx = 0

            async def replay_receive() -> dict[str, Any]:
                nonlocal idx
                if idx < len(chunks):
                    item = chunks[idx]
                    idx += 1
                    return item
                # Delegate to the real receive channel so StreamingResponse/SSE does not see a fake disconnect!
                return await receive()

            await self.app(scope, replay_receive, send)
            return

        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    load_env_if_needed()
    yield
    close_all_stores()


app = FastAPI(
    title="AgentReplay API",
    version=__version__,
    description=(
        "Local-first AI agent flight recorder, strict replay engine, OTLP receiver, "
        "snapshot preview lab, and regression eval API."
    ),
    lifespan=lifespan,
)

app.add_middleware(SecurityGuardMiddleware, exempt_paths={"/api/health"})
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Requested-With"],
)

app.include_router(traces.router)
app.include_router(cassettes.router)
app.include_router(evals.router)
app.include_router(playground.router)
