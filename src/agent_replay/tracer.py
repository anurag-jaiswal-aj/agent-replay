from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Literal, TypeVar

from .chaos import ChaosInjectedError, ChaosInjector
from .exceptions import ReplayMissError
from .models import ReplayMode, Span, SpanType, Trace, utc_now
from .scrubber import canonical_hash, scrub_data
from .serde import (
    decode_replay_value,
    encode_exception,
    encode_replay_value,
    reconstruct_exception,
)
from .store import TraceStore

F = TypeVar("F", bound=Callable[..., Any])
_MatchStatus = Literal["live", "replay", "override", "fallback"]


@dataclass
class ReplayContext:
    """Cassette replay + time-travel fork controller attached to a trace run.

    Defaults to strict hash matching with NO live fallback: a changed argument or
    missing span raises `ReplayMissError` instead of returning stale data or running
    a real side-effecting tool.
    """

    fixtures: list[Span]
    mode: ReplayMode = "strict_hash"
    allow_live_fallback: bool = False
    fork_from_seq: int | None = None  # Spans with seq < fork_from_seq replay; >= execute live
    span_overrides: dict[str, Any] = field(default_factory=dict)
    chaos: ChaosInjector | None = None
    _by_hash: dict[tuple[str, str], list[Span]] = field(default_factory=dict, init=False)
    _by_name: dict[str, list[Span]] = field(default_factory=dict, init=False)
    _cursor_hash: dict[tuple[str, str], int] = field(default_factory=dict, init=False)
    _cursor_name: dict[str, int] = field(default_factory=dict, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        self._has_children = {s.parent_span_id for s in self.fixtures if s.parent_span_id}
        for sp in sorted(self.fixtures, key=lambda s: s.seq):
            self._by_hash.setdefault((sp.name, sp.args_hash), []).append(sp)
            self._by_name.setdefault(sp.name, []).append(sp)

    def resolve(self, seq: int, name: str, args_hash: str, span_type: SpanType = "tool") -> tuple[_MatchStatus, Span | None]:
        """Resolve how a span should execute: live, replay, override, or fallback."""
        # Intentional live fork tail (lock-safe across concurrent asyncio.gather branches).
        if self.fork_from_seq is not None and seq >= self.fork_from_seq:
            return "live", None

        # Never short-circuit a parent orchestrator span whose children need to execute/replay.
        if span_type == "agent" and (self.fork_from_seq is not None or self._has_children):
            return "live", None

        with self._lock:
            if self.mode in ("strict_hash", "hybrid"):
                key = (name, args_hash)
                bucket = self._by_hash.get(key, [])
                idx = self._cursor_hash.get(key, 0)
                if idx < len(bucket):
                    cand = bucket[idx]
                    if cand.id in self._has_children and span_type == "agent":
                        return "live", None
                    self._cursor_hash[key] = idx + 1
                    return "replay", cand

            if self.mode in ("step_index", "hybrid"):
                bucket = self._by_name.get(name, [])
                idx = self._cursor_name.get(name, 0)
                if idx < len(bucket):
                    cand = bucket[idx]
                    if cand.id in self._has_children and span_type == "agent":
                        return "live", None
                    self._cursor_name[name] = idx + 1
                    return "replay", cand

            expected = [s.args_hash for s in self._by_name.get(name, [])]

        if self.allow_live_fallback:
            return "fallback", None

        raise ReplayMissError(
            f"Strict replay miss for span '{name}' (seq={seq}, args_hash={args_hash}, mode={self.mode}). "
            f"Recorded hashes for '{name}': {expected or 'none'}. "
            "Pass allow_live_fallback=True to opt into live execution on misses."
        )

    def match(self, seq: int, name: str, args_hash: str, span_type: SpanType = "tool") -> Span | None:
        status, sp = self.resolve(seq, name, args_hash, span_type)
        return sp if status == "replay" else None


@dataclass
class _ActiveRun:
    store: TraceStore
    trace: Trace
    replay: ReplayContext | None = None
    chaos: ChaosInjector | None = None
    on_event: Callable[[dict[str, Any]], None] | None = None
    _seq: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def next_seq(self) -> int:
        with self._lock:
            val = self._seq
            self._seq += 1
            return val

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        if self.on_event is not None:
            try:
                self.on_event({"event": event, **payload})
            except Exception:
                pass


_current_run: contextvars.ContextVar[_ActiveRun | None] = contextvars.ContextVar("agent_replay_run", default=None)
_current_span_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("agent_replay_span", default=None)
_current_span_obj: contextvars.ContextVar[Span | None] = contextvars.ContextVar("agent_replay_span_obj", default=None)


def get_active_run() -> _ActiveRun | None:
    return _current_run.get()


def record_llm_usage(tokens_in: int = 0, tokens_out: int = 0, model: str | None = None) -> None:
    """Attach token usage / model metadata to the currently open span without losing it on finish."""
    run = _current_run.get()
    sp = _current_span_obj.get()
    if sp is not None:
        sp.tokens_in += tokens_in
        sp.tokens_out += tokens_out
        if model:
            sp.model = model
        if run:
            run.store.save_span(sp)
        return
    sid = _current_span_id.get()
    if not run or not sid:
        return
    for row in reversed(run.store.get_spans(run.trace.id)):
        if row.id == sid:
            row.tokens_in += tokens_in
            row.tokens_out += tokens_out
            if model:
                row.model = model
            run.store.save_span(row)
            return


@contextmanager
def trace_run(
    agent_name: str,
    store: TraceStore,
    *,
    input_summary: str = "",
    version_tag: str = "v1",
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    parent_trace_id: str | None = None,
    fork_from_span_id: str | None = None,
    replay: ReplayContext | None = None,
    chaos: ChaosInjector | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> Iterator[Trace]:
    """Create a root trace context for sync or async agent executions."""
    tr = Trace(
        agent_name=agent_name,
        version_tag=version_tag,
        parent_trace_id=parent_trace_id,
        fork_from_span_id=fork_from_span_id,
        input_summary=scrub_data(input_summary),
        tags=list(tags or []),
        metadata=scrub_data(metadata or {}),
    )
    store.save_trace(tr)
    run = _ActiveRun(
        store=store,
        trace=tr,
        replay=replay,
        chaos=chaos or (replay.chaos if replay else None),
        on_event=on_event,
    )
    run.emit("trace_start", {"trace_id": tr.id, "agent_name": agent_name, "version_tag": version_tag})
    run_tok = _current_run.set(run)
    span_tok = _current_span_id.set(None)
    final_status = "ok"
    try:
        yield tr
    except Exception:
        final_status = "error"
        raise
    finally:
        safe_final = scrub_data(tr.final_output) if tr.final_output is not None else None
        store.finalize_trace_rollups(tr.id, final_status, safe_final, utc_now())
        _current_span_id.reset(span_tok)
        _current_run.reset(run_tok)


def _extract_input(func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    try:
        sig = inspect.signature(func)
        bound = sig.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        return {k: v for k, v in bound.arguments.items() if k not in ("self", "cls")}
    except Exception:
        return {"args": list(args), "kwargs": dict(kwargs)}


def _emit_span_end(run: _ActiveRun, sp: Span) -> None:
    run.emit(
        "span_end",
        {
            "span_id": sp.id,
            "seq": sp.seq,
            "name": sp.name,
            "span_type": sp.span_type,
            "status": sp.status,
            "latency_ms": sp.latency_ms,
            "tokens_in": sp.tokens_in,
            "tokens_out": sp.tokens_out,
            "model": sp.model,
            "chaos_applied": sp.chaos_applied,
            "replayed": bool(sp.replayed_from_span_id),
            "error": sp.error,
        },
    )


def _check_override(run: _ActiveRun, name: str, replayed_from: Span | None) -> tuple[bool, Any]:
    if not run.replay or not run.replay.span_overrides:
        return False, None
    overrides = run.replay.span_overrides
    if replayed_from and replayed_from.id in overrides:
        return True, overrides[replayed_from.id]
    if name in overrides:
        return True, overrides[name]
    return False, None


def _finish_span_with_chaos(
    run: _ActiveRun,
    sp: Span,
    output_data: Any,
    t0: float,
    error: str | None = None,
    *,
    encode_typed: bool = True,
) -> tuple[Any, str | None]:
    if run.chaos and error is None:
        chaos_out = run.chaos.apply(sp.name, sp.span_type, output_data)
        sp.chaos_applied = list(chaos_out.faults_applied)
        if chaos_out.extra_latency_ms:
            sp.latency_ms += chaos_out.extra_latency_ms
        if chaos_out.raise_error:
            error = chaos_out.raise_error
        elif chaos_out.has_override:
            output_data = chaos_out.override_output

    if encode_typed and error is None and output_data is not None:
        typed_env, unreplayable = encode_replay_value(output_data)
        if typed_env is not None:
            sp.metadata["typed_output"] = typed_env
        if unreplayable is not None:
            sp.metadata["unreplayable_type"] = unreplayable

    sp.output_data = scrub_data(output_data) if output_data is not None else None
    sp.error = error
    sp.status = "error" if error else "ok"
    sp.latency_ms = round(sp.latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    _emit_span_end(run, sp)
    return output_data, error


def _record_live_exception(run: _ActiveRun, sp: Span, exc: BaseException, t0: float) -> None:
    sp.metadata["recorded_exception"] = encode_exception(exc)
    sp.error = f"{type(exc).__name__}: {exc}"
    sp.status = "error"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    _emit_span_end(run, sp)


@dataclass
class _PreparedSpan:
    sp: Span
    mode: _MatchStatus
    replayed: Span | None
    has_override: bool
    override_value: Any
    span_tok: contextvars.Token[str | None]
    obj_tok: contextvars.Token[Span | None]
    t0: float


def _begin_decorated_span(
    run: _ActiveRun,
    func: Callable[..., Any],
    span_name: str,
    span_type: SpanType,
    model: str | None,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> _PreparedSpan:
    raw_input = _extract_input(func, args, kwargs)
    # Hash raw normalized input *before* redaction; store only the scrubbed copy.
    args_hash = canonical_hash(span_name, raw_input)
    clean_input = scrub_data(raw_input)
    seq = run.next_seq()
    parent_id = _current_span_id.get()

    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=seq,
        span_type=span_type,
        name=span_name,
        args_hash=args_hash,
        input_data=clean_input,
        model=model,
    )

    match_mode: _MatchStatus = "live"
    replayed: Span | None = None
    if run.replay is not None:
        match_mode, replayed = run.replay.resolve(seq, span_name, args_hash, span_type)
        if match_mode == "fallback":
            sp.metadata["replay_fallback"] = True

    has_ov, ov_val = _check_override(run, span_name, replayed)
    run.store.save_span(sp)
    run.emit(
        "span_start",
        {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model},
    )
    span_tok = _current_span_id.set(sp.id)
    obj_tok = _current_span_obj.set(sp)
    return _PreparedSpan(
        sp=sp,
        mode=match_mode,
        replayed=replayed,
        has_override=has_ov,
        override_value=ov_val,
        span_tok=span_tok,
        obj_tok=obj_tok,
        t0=time.perf_counter(),
    )


def _close_span_tokens(prep: _PreparedSpan) -> None:
    _current_span_obj.reset(prep.obj_tok)
    _current_span_id.reset(prep.span_tok)


def _resolve_non_live(run: _ActiveRun, prep: _PreparedSpan, default_model: str | None) -> tuple[bool, Any]:
    """Handle override or cassette replay without calling the live function."""
    sp = prep.sp
    if prep.has_override:
        sp.replayed_from_span_id = prep.replayed.id if prep.replayed else "override"
        out, err = _finish_span_with_chaos(run, sp, prep.override_value, prep.t0)
        if err:
            raise ChaosInjectedError(err)
        return True, out

    if prep.replayed is not None:
        rec = prep.replayed
        sp.replayed_from_span_id = rec.id
        sp.tokens_in = rec.tokens_in
        sp.tokens_out = rec.tokens_out
        sp.model = rec.model or default_model
        sp.chaos_applied = list(rec.chaos_applied)
        for k in ("recorded_exception", "typed_output", "unreplayable_type"):
            if k in rec.metadata:
                sp.metadata[k] = rec.metadata[k]

        if rec.error:
            _finish_span_with_chaos(run, sp, None, prep.t0, rec.error, encode_typed=False)
            if rec.chaos_applied:
                raise ChaosInjectedError(rec.error)
            raise reconstruct_exception(rec.metadata, rec.error)

        restored = decode_replay_value(sp.name, rec.metadata, rec.output_data)
        out, err = _finish_span_with_chaos(run, sp, restored, prep.t0, encode_typed=False)
        if err:
            raise ChaosInjectedError(err)
        return True, out

    return False, None


def _finalize_live(
    run: _ActiveRun,
    prep: _PreparedSpan,
    result: Any,
    tokens_fn: Callable[[Any], tuple[int, int]] | None,
) -> Any:
    if tokens_fn:
        tin, tout = tokens_fn(result)
        prep.sp.tokens_in, prep.sp.tokens_out = tin, tout
    out, err = _finish_span_with_chaos(run, prep.sp, result, prep.t0)
    if err:
        raise ChaosInjectedError(err)
    return out


@contextmanager
def span(
    name: str,
    span_type: SpanType = "tool",
    input_data: Any = None,
    *,
    model: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Iterator[Span]:
    """Context manager to record a span inside an active `trace_run`.

    Note: Python cannot skip a `with`-block body, so cassette replay requires the
    `@trace` decorator. `span()` records I/O, token usage, chaos, exceptions, and
    SSE `span_start` / `span_end` lifecycle events.
    """
    run = _current_run.get()
    if not run:
        yield Span(trace_id="untracked", name=name, span_type=span_type, input_data=input_data)
        return

    parent_id = _current_span_id.get()
    args_hash = canonical_hash(name, input_data)
    clean_input = scrub_data(input_data)
    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=run.next_seq(),
        span_type=span_type,
        name=name,
        args_hash=args_hash,
        input_data=clean_input,
        model=model,
        metadata=scrub_data(metadata or {}),
    )
    run.store.save_span(sp)
    run.emit(
        "span_start",
        {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model},
    )
    tok = _current_span_id.set(sp.id)
    obj_tok = _current_span_obj.set(sp)
    t0 = time.perf_counter()
    try:
        yield sp
        out, err = _finish_span_with_chaos(run, sp, sp.output_data, t0, sp.error)
        sp.output_data = out
        if err:
            raise ChaosInjectedError(err)
    except ChaosInjectedError:
        raise
    except Exception as exc:
        _record_live_exception(run, sp, exc, t0)
        raise
    finally:
        _current_span_obj.reset(obj_tok)
        _current_span_id.reset(tok)


def trace(
    name: str | None = None,
    *,
    span_type: SpanType = "tool",
    model: str | None = None,
    tokens_fn: Callable[[Any], tuple[int, int]] | None = None,
) -> Callable[[F], F]:
    """Decorator for sync/async agent steps with strict cassette replay & chaos hooks."""

    def decorator(func: F) -> F:
        span_name = name or func.__name__

        if asyncio.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                run = _current_run.get()
                if not run:
                    return await func(*args, **kwargs)
                prep = _begin_decorated_span(run, func, span_name, span_type, model, args, kwargs)
                try:
                    handled, val = _resolve_non_live(run, prep, model)
                    if handled:
                        return val
                    return _finalize_live(run, prep, await func(*args, **kwargs), tokens_fn)
                except ChaosInjectedError:
                    raise
                except Exception as exc:
                    if prep.replayed is None:
                        _record_live_exception(run, prep.sp, exc, prep.t0)
                    raise
                finally:
                    _close_span_tokens(prep)

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            run = _current_run.get()
            if not run:
                return func(*args, **kwargs)
            prep = _begin_decorated_span(run, func, span_name, span_type, model, args, kwargs)
            try:
                handled, val = _resolve_non_live(run, prep, model)
                if handled:
                    return val
                return _finalize_live(run, prep, func(*args, **kwargs), tokens_fn)
            except ChaosInjectedError:
                raise
            except Exception as exc:
                if prep.replayed is None:
                    _record_live_exception(run, prep.sp, exc, prep.t0)
                raise
            finally:
                _close_span_tokens(prep)

        return sync_wrapper  # type: ignore[return-value]

    return decorator
