"""Arbitrary Python agent runner (`module:callable`) with cassette replay & chaos injection.

Local-CLI only (never exposed over unauthenticated HTTP to avoid arbitrary code loading).
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import json
import sys
from pathlib import Path
from typing import Any

from .chaos import ChaosInjector
from .models import ChaosRule, ReplayMode, TraceDetail
from .scrubber import scrub_data
from .store import TraceStore
from .tracer import ReplayContext, trace_run


def load_target_callable(target_spec: str, *, extra_path: str | None = None) -> Any:
    """Import and return a callable from `module_or_path:func_name`."""
    if ":" not in target_spec:
        raise ValueError(f"Expected 'module:function', got '{target_spec}'")
    mod_part, fn_name = target_spec.rsplit(":", 1)

    if extra_path:
        resolved = str(Path(extra_path).resolve())
        if resolved not in sys.path:
            sys.path.insert(0, resolved)
    cwd = str(Path.cwd().resolve())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)

    if mod_part.endswith(".py") or "/" in mod_part or "\\" in mod_part:
        file_path = Path(mod_part).resolve()
        spec = importlib.util.spec_from_file_location(file_path.stem, str(file_path))
        if not spec or not spec.loader:
            raise ImportError(f"Cannot load module from {file_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    else:
        module = importlib.import_module(mod_part)

    fn = getattr(module, fn_name, None)
    if not callable(fn):
        raise TypeError(f"Target '{target_spec}' is not callable")
    return fn


def run_target_agent(
    target_spec: str,
    store: TraceStore,
    *,
    kwargs: dict[str, Any] | None = None,
    version_tag: str = "cli-run",
    replay_trace_id: str | None = None,
    fork_from_span_id: str | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    replay_mode: ReplayMode = "strict_hash",
    allow_live_fallback: bool = False,
    tags: list[str] | None = None,
) -> tuple[TraceDetail, Any]:
    """Execute any external sync or async Python agent inside AgentReplay."""
    fn = load_target_callable(target_spec)
    call_kwargs = kwargs or {}
    injector = ChaosInjector(chaos_rules or []) if chaos_rules else None

    replay_ctx: ReplayContext | None = None
    fork_seq: int | None = None
    if replay_trace_id:
        base = store.get_trace_detail(replay_trace_id)
        if not base:
            raise KeyError(f"Replay trace not found: {replay_trace_id}")
        if fork_from_span_id:
            match = next((s for s in base.spans if s.id == fork_from_span_id), None)
            if not match:
                raise KeyError(f"Span {fork_from_span_id} not found in {replay_trace_id}")
            fork_seq = match.seq
        replay_ctx = ReplayContext(
            fixtures=base.spans,
            mode=replay_mode,
            allow_live_fallback=allow_live_fallback,
            fork_from_seq=fork_seq,
            fork_from_span_id=fork_from_span_id,
            chaos=injector,
        )

    run_tags = list(dict.fromkeys([*(tags or []), "external-run", *(["fork"] if fork_from_span_id else []), *(["chaos"] if chaos_rules else [])]))

    def _invoke() -> Any:
        if inspect.iscoroutinefunction(fn):
            return asyncio.run(fn(**call_kwargs))
        return fn(**call_kwargs)

    with trace_run(
        target_spec.rsplit(":", 1)[1],
        store,
        input_summary=json.dumps(scrub_data(call_kwargs), ensure_ascii=False, default=str)[:400],
        version_tag=version_tag,
        tags=run_tags,
        metadata={"target_spec": target_spec, "replay_from": replay_trace_id},
        parent_trace_id=replay_trace_id,
        fork_from_span_id=fork_from_span_id,
        replay=replay_ctx,
        chaos=injector,
    ) as tr:
        result = _invoke()
        tr.final_output = scrub_data(result)

    detail = store.get_trace_detail(tr.id)
    assert detail is not None
    return detail, result
