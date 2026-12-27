from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, TypeVar

from .chaos import ChaosInjectedError, ChaosInjector
from .models import ReplayMode, Span, SpanType, Trace, utc_now
from .scrubber import canonical_hash, scrub_data
from .store import TraceStore

F = TypeVar("F", bound=Callable[..., Any])


@dataclass
class ReplayContext:
    """Cassette replay + time-travel fork controller attached to a trace run."""

    fixtures: list[Span]
    mode: ReplayMode = "hybrid"
    fork_from_seq: int | None = None  # Spans with seq < fork_from_seq replay; >= execute live
    span_overrides: dict[str, Any] = field(default_factory=dict)  # span_id or name -> output override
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

    def match(self, seq: int, name: str, args_hash: str, span_type: SpanType = "tool") -> Span | None:
        # Lock-safe, branch-safe fork cutoff: never mutate a shared `_live_mode` boolean
        # across concurrent asyncio.gather() branches.
        if self.fork_from_seq is not None and seq >= self.fork_from_seq:
            return None

        # Never short-circuit a parent orchestrator span during a nested fork;
        # its body must run so upstream children replay and the forked child executes live.
        if span_type == "agent" and self.fork_from_seq is not None:
            return None

        with self._lock:
            if self.mode in ("strict_hash", "hybrid"):
                key = (name, args_hash)
                bucket = self._by_hash.get(key, [])
                idx = self._cursor_hash.get(key, 0)
                if idx < len(bucket):
                    cand = bucket[idx]
                    if cand.id in self._has_children and span_type == "agent":
                        return None
                    self._cursor_hash[key] = idx + 1
                    return cand

            if self.mode in ("step_index", "hybrid"):
                bucket = self._by_name.get(name, [])
                idx = self._cursor_name.get(name, 0)
                if idx < len(bucket):
                    cand = bucket[idx]
                    if cand.id in self._has_children and span_type == "agent":
                        return None
                    self._cursor_name[name] = idx + 1
                    return cand

        return None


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
    spans = run.store.get_spans(run.trace.id)
    for row in reversed(spans):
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


def _finish_span_with_chaos(
    run: _ActiveRun,
    sp: Span,
    output_data: Any,
    t0: float,
    error: str | None = None,
) -> tuple[Any, str | None]:
    chaos_out = None
    if run.chaos and error is None:
        chaos_out = run.chaos.apply(sp.name, sp.span_type, output_data)
        sp.chaos_applied = list(chaos_out.faults_applied)
        if chaos_out.extra_latency_ms:
            sp.latency_ms += chaos_out.extra_latency_ms
        if chaos_out.raise_error:
            error = chaos_out.raise_error
        elif chaos_out.has_override:
            output_data = chaos_out.override_output

    sp.output_data = scrub_data(output_data) if output_data is not None else None
    sp.error = error
    sp.status = "error" if error else "ok"
    sp.latency_ms = round(sp.latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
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
    return output_data, error


def _check_override(run: _ActiveRun, name: str, replayed_from: Span | None) -> tuple[bool, Any]:
    if not run.replay or not run.replay.span_overrides:
        return False, None
    overrides = run.replay.span_overrides
    if replayed_from and replayed_from.id in overrides:
        return True, overrides[replayed_from.id]
    if name in overrides:
        return True, overrides[name]
    return False, None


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

    Note: Python cannot skip a `with`-block body, so cassette short-circuit replay
    requires the `@trace` decorator. `span()` still records I/O, token usage, chaos,
    and SSE `span_start` / `span_end` lifecycle events.
    """
    run = _current_run.get()
    if not run:
        dummy = Span(trace_id="untracked", name=name, span_type=span_type, input_data=input_data)
        yield dummy
        return

    parent_id = _current_span_id.get()
    clean_input = scrub_data(input_data)
    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=run.next_seq(),
        span_type=span_type,
        name=name,
        args_hash=canonical_hash(name, clean_input),
        input_data=clean_input,
        model=model,
        metadata=scrub_data(metadata or {}),
    )
    run.store.save_span(sp)
    run.emit("span_start", {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model})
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
        sp.error = f"{type(exc).__name__}: {exc}"
        sp.status = "error"
        sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        sp.ended_at = utc_now()
        run.store.save_span(sp)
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
                "replayed": False,
                "error": sp.error,
            },
        )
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
    """Decorator for sync/async agent steps with transparent cassette replay & chaos hooks."""

    def decorator(func: F) -> F:
        span_name = name or func.__name__

        if asyncio.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                run = _current_run.get()
                if not run:
                    return await func(*args, **kwargs)
                raw_input = _extract_input(func, args, kwargs)
                clean_input = scrub_data(raw_input)
                seq = run.next_seq()
                args_hash = canonical_hash(span_name, clean_input)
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
                replayed = run.replay.match(seq, span_name, args_hash, span_type) if run.replay else None
                has_ov, ov_val = _check_override(run, span_name, replayed)

                run.store.save_span(sp)
                run.emit("span_start", {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model})
                tok = _current_span_id.set(sp.id)
                obj_tok = _current_span_obj.set(sp)
                t0 = time.perf_counter()
                try:
                    if has_ov:
                        sp.replayed_from_span_id = replayed.id if replayed else "override"
                        out = ov_val
                        out, err = _finish_span_with_chaos(run, sp, out, t0)
                        if err:
                            raise ChaosInjectedError(err)
                        return out
                    if replayed is not None:
                        sp.replayed_from_span_id = replayed.id
                        sp.tokens_in = replayed.tokens_in
                        sp.tokens_out = replayed.tokens_out
                        sp.model = replayed.model or model
                        out, err = _finish_span_with_chaos(run, sp, replayed.output_data, t0, replayed.error)
                        if err:
                            raise ChaosInjectedError(err)
                        return out
                    result = await func(*args, **kwargs)
                    if tokens_fn:
                        tin, tout = tokens_fn(result)
                        sp.tokens_in, sp.tokens_out = tin, tout
                    out, err = _finish_span_with_chaos(run, sp, result, t0)
                    if err:
                        raise ChaosInjectedError(err)
                    return out
                except ChaosInjectedError:
                    raise
                except Exception as exc:
                    sp.error = f"{type(exc).__name__}: {exc}"
                    sp.status = "error"
                    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    sp.ended_at = utc_now()
                    run.store.save_span(sp)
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
                    raise
                finally:
                    _current_span_obj.reset(obj_tok)
                    _current_span_id.reset(tok)

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            run = _current_run.get()
            if not run:
                return func(*args, **kwargs)
            raw_input = _extract_input(func, args, kwargs)
            clean_input = scrub_data(raw_input)
            seq = run.next_seq()
            args_hash = canonical_hash(span_name, clean_input)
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
            replayed = run.replay.match(seq, span_name, args_hash, span_type) if run.replay else None
            has_ov, ov_val = _check_override(run, span_name, replayed)

            run.store.save_span(sp)
            run.emit("span_start", {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model})
            tok = _current_span_id.set(sp.id)
            obj_tok = _current_span_obj.set(sp)
            t0 = time.perf_counter()
            try:
                if has_ov:
                    sp.replayed_from_span_id = replayed.id if replayed else "override"
                    out, err = _finish_span_with_chaos(run, sp, ov_val, t0)
                    if err:
                        raise ChaosInjectedError(err)
                    return out
                if replayed is not None:
                    sp.replayed_from_span_id = replayed.id
                    sp.tokens_in = replayed.tokens_in
                    sp.tokens_out = replayed.tokens_out
                    sp.model = replayed.model or model
                    out, err = _finish_span_with_chaos(run, sp, replayed.output_data, t0, replayed.error)
                    if err:
                        raise ChaosInjectedError(err)
                    return out
                result = func(*args, **kwargs)
                if tokens_fn:
                    tin, tout = tokens_fn(result)
                    sp.tokens_in, sp.tokens_out = tin, tout
                out, err = _finish_span_with_chaos(run, sp, result, t0)
                if err:
                    raise ChaosInjectedError(err)
                return out
            except ChaosInjectedError:
                raise
            except Exception as exc:
                sp.error = f"{type(exc).__name__}: {exc}"
                sp.status = "error"
                sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                sp.ended_at = utc_now()
                run.store.save_span(sp)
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
                raise
            finally:
                _current_span_obj.reset(obj_tok)
                _current_span_id.reset(tok)

        return sync_wrapper  # type: ignore[return-value]

    return decorator
