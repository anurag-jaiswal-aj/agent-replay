"""AgentReplay FastAPI application — local-first flight recorder, replay, and eval API."""
from __future__ import annotations

import hmac
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from ._version import __version__
from .routers import cassettes, evals, playground, traces
from .routers.deps import close_all_stores, load_env_if_needed

DEFAULT_CORS_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]
DEFAULT_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1", "testserver"}
DEFAULT_MAX_BODY_BYTES = 5 * 1024 * 1024


def _cors_origins() -> list[str]:
    extra = os.environ.get("AGENT_REPLAY_CORS_ORIGINS", "")
    if not extra.strip():
        return list(DEFAULT_CORS_ORIGINS)
    return [o.strip() for o in extra.split(",") if o.strip() and o.strip() != "*"]


def _allowed_hosts() -> set[str]:
    raw = os.environ.get("AGENT_REPLAY_ALLOWED_HOSTS", "")
    if not raw.strip():
        return set(DEFAULT_ALLOWED_HOSTS)
    return {h.strip().lower() for h in raw.split(",") if h.strip() and h.strip() != "*"}


def _max_body_bytes() -> int:
    raw = os.environ.get("AGENT_REPLAY_MAX_BODY_BYTES", "")
    try:
        val = int(raw) if raw.strip() else DEFAULT_MAX_BODY_BYTES
        return val if val > 0 else DEFAULT_MAX_BODY_BYTES
    except ValueError:
        return DEFAULT_MAX_BODY_BYTES


def _extract_hostname(host_header: str) -> str:
    h = host_header.strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[: end + 1] if end != -1 else h
    if h.count(":") == 1:
        return h.split(":", 1)[0]
    return h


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


@app.middleware("http")
async def security_guard_middleware(request: Request, call_next):
    """Enforce Host allowlist (when unauthenticated), API token auth (M1/M2), and body limit (S7/S8)."""
    expected = os.environ.get("AGENT_REPLAY_API_TOKEN", "")

    # 1. Mitigate localhost DNS rebinding when running without an API token (S8).
    if not expected:
        host_hdr = request.headers.get("host", "")
        hostname = _extract_hostname(host_hdr)
        allowed = _allowed_hosts()
        if hostname and hostname not in allowed:
            return JSONResponse(status_code=400, content={"detail": f"Invalid Host header: {hostname}"})

    # 2. Enforce payload size limit on mutating requests (S7).
    if request.method in ("POST", "PUT", "PATCH"):
        max_bytes = _max_body_bytes()
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > max_bytes:
            return JSONResponse(status_code=413, content={"detail": f"Request body exceeds {max_bytes} bytes"})
        if not cl:
            # Handle chunked uploads without Content-Length safely.
            body = await request.body()
            if len(body) > max_bytes:
                return JSONResponse(status_code=413, content={"detail": f"Request body exceeds {max_bytes} bytes"})

    # 3. Require Bearer or X-API-Key token on EVERY route except OPTIONS and /api/health (M1/M2).
    # Includes /docs, /redoc, and /openapi.json.
    if request.method == "OPTIONS" or request.url.path == "/api/health":
        return await call_next(request)

    if expected:
        auth = request.headers.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        provided = bearer or request.headers.get("x-api-key", "").strip()
        if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
            return JSONResponse(status_code=401, content={"detail": "Missing or invalid API token"})

    return await call_next(request)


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
