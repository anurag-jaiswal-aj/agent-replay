"""AgentReplay FastAPI application — modular routers, pooled SQLite lifespan, strict CORS."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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
        "Production-hardened AI Agent Flight Recorder, Live Gemini Playground, "
        "Prompt Arena, MCP/HTTP Proxy, OTLP Receiver, Chaos Lab, and Statistical Eval Gate."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
)

app.include_router(traces.router)
app.include_router(cassettes.router)
app.include_router(evals.router)
app.include_router(playground.router)
