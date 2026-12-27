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


def _cors_origins() -> list[str]:
    extra = os.environ.get("AGENT_REPLAY_CORS_ORIGINS", "")
    if not extra.strip():
        return list(DEFAULT_CORS_ORIGINS)
    return [o.strip() for o in extra.split(",") if o.strip() and o.strip() != "*"]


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
async def api_token_auth(request: Request, call_next):
    """Require Bearer or X-API-Key token whenever `AGENT_REPLAY_API_TOKEN` is configured."""
    if request.method == "OPTIONS" or request.url.path in ("/api/health", "/openapi.json", "/docs", "/redoc"):
        return await call_next(request)

    expected = os.environ.get("AGENT_REPLAY_API_TOKEN", "")
    if expected:
        auth = request.headers.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        provided = bearer or request.headers.get("x-api-key", "").strip()
        if not provided or not hmac.compare_digest(provided, expected):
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
