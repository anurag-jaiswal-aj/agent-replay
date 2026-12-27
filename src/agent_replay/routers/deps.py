"""Thread-safe, path-keyed TraceStore pool and shared FastAPI dependencies."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException

from ..store import DEFAULT_DB_PATH, TraceStore

_pool: dict[str, TraceStore] = {}
_pool_lock = threading.Lock()


def load_env_if_needed() -> None:
    """Load repo-root `.env` without overriding explicit runtime environment variables."""
    if not os.environ.get("GEMINI_API_KEY"):
        repo_env = Path(__file__).resolve().parents[3] / ".env"
        if repo_env.exists():
            load_dotenv(dotenv_path=repo_env, override=False)
        else:
            load_dotenv(override=False)


def get_store() -> TraceStore:
    """Return a singleton TraceStore per resolved DB path (fixes per-request FD leak)."""
    load_env_if_needed()
    raw = os.environ.get("AGENT_REPLAY_DB", DEFAULT_DB_PATH)
    key = str(Path(raw).resolve())
    with _pool_lock:
        store = _pool.get(key)
        if store is None:
            store = TraceStore(key)
            _pool[key] = store
        return store


def close_all_stores() -> None:
    """Close every pooled SQLite connection cleanly on app shutdown."""
    with _pool_lock:
        for store in _pool.values():
            try:
                store.close()
            except Exception:
                pass
        _pool.clear()


REPO_ROOT = Path(__file__).resolve().parents[3]


def examples_dir() -> Path:
    """Resolve `examples/` from cwd if present, otherwise relative to the package repo root."""
    cwd_examples = Path("examples")
    if cwd_examples.exists():
        return cwd_examples.resolve()
    return (REPO_ROOT / "examples").resolve()


def resolve_suite_path(raw_path: str | None) -> Path:
    """Prevent path traversal outside `examples/` or `.agentreplay/` (cwd-independent)."""
    raw = raw_path or "examples/eval_suite.yaml"
    candidate = Path(raw)
    if candidate.is_absolute():
        target = candidate.resolve()
    elif (Path.cwd() / candidate).exists() or raw.startswith(".agentreplay"):
        target = (Path.cwd() / candidate).resolve()
    else:
        target = (REPO_ROOT / candidate).resolve()
    allowed_roots = [
        (Path.cwd() / "examples").resolve(),
        (REPO_ROOT / "examples").resolve(),
        (Path.cwd() / ".agentreplay").resolve(),
        (REPO_ROOT / ".agentreplay").resolve(),
    ]
    if not any(target == root or root in target.parents for root in allowed_roots):
        raise HTTPException(status_code=400, detail="Suite path must reside inside examples/ or .agentreplay/")
    if target.suffix.lower() not in (".yaml", ".yml"):
        raise HTTPException(status_code=400, detail="Suite path must be a YAML file")
    return target
