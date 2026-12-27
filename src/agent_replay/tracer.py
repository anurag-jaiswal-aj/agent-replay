from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import functools
import inspect
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Literal, TypeVar

from .chaos import ChaosInjectedError, ChaosInjector
from .exceptions import ReplayMissError, ReplayVerificationError, UnreplayableValueError
from .models import ReplayMode, Span, SpanType, Trace, utc_now
from .scrubber import canonical_hash, scrub_data, scrub_text, scrub_with_flag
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

    Defaults to strict hash matching with NO live fallback:
    - Changed arguments or missing spans raise `ReplayMissError` (and are tracked so
      even `except Exception:` inside the agent cannot silently swallow them).
    - Unused recorded spans fail verification at `trace_run` exit in strict non-fork mode.
    - Forks match by recorded call path & occurrence (`parent/name#occ`), never shifted live `seq`.
    - Leaf `agent` spans without children replay strictly with zero live calls.
    """

    fixtures: list[Span]
    mode: ReplayMode = "strict_hash"
    allow_live_fallback: bool = False
    fork_from_seq: int | None = None
    fork_from_span_id: str | None = None
    span_overrides: dict[str, Any] = field(default_factory=dict)
    chaos: ChaosInjector | None = None
    _by_call_path: dict[str, Span] = field(default_factory=dict, init=False)
    _by_hash: dict[tuple[str, str], list[Span]] = field(default_factory=dict, init=False)
    _by_name: dict[str, list[Span]] = field(default_factory=dict, init=False)
    _cursor_hash: dict[tuple[str, str], int] = field(default_factory=dict, init=False)
    _cursor_name: dict[str, int] = field(default_factory=dict, init=False)
    _has_children: set[str] = field(default_factory=set, init=False)
    _ancestor_ids: set[str] = field(default_factory=set, init=False)
    _descendant_ids: set[str] = field(default_factory=set, init=False)
    _concurrent_sibling_ids: set[str] = field(default_factory=set, init=False)
    _target_id: str | None = field(default=None, init=False)
    _target_seq: int | None = field(default=None, init=False)
    _fork_active: bool = field(default=False, init=False)
    _fork_reached: bool = field(default=False, init=False)
    _used_span_ids: set[str] = field(default_factory=set, init=False)
    _recorded_errors: list[str] = field(default_factory=list, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        ordered = sorted(self.fixtures, key=lambda s: s.seq)
        by_id: dict[str, Span] = {s.id: s for s in ordered}
        children_map: dict[str, list[Span]] = {}
        for sp in ordered:
            if sp.parent_span_id:
                self._has_children.add(sp.parent_span_id)
                children_map.setdefault(sp.parent_span_id, []).append(sp)
            cp = sp.metadata.get("call_path")
            if isinstance(cp, str) and cp:
                self._by_call_path[cp] = sp
            self._by_hash.setdefault((sp.name, sp.args_hash), []).append(sp)
            self._by_name.setdefault(sp.name, []).append(sp)

        target: Span | None = None
        if self.fork_from_span_id:
            target = by_id.get(self.fork_from_span_id)
        elif self.fork_from_seq is not None:
            target = next((s for s in ordered if s.seq == self.fork_from_seq), None)
            if target is None:
                target = next((s for s in ordered if s.seq >= self.fork_from_seq), None)

        if target is not None:
            self._fork_active = True
            self._target_id = target.id
            self._target_seq = target.seq

            # Ancestors must execute live so execution descends to reach the fork target.
            cur_pid = target.parent_span_id
            while cur_pid and cur_pid not in self._ancestor_ids:
                self._ancestor_ids.add(cur_pid)
                parent_sp = by_id.get(cur_pid)
                cur_pid = parent_sp.parent_span_id if parent_sp else None

            # Descendants of the fork target always execute live.
            stack = list(children_map.get(target.id, []))
            while stack:
                node = stack.pop()
                if node.id not in self._descendant_ids:
                    self._descendant_ids.add(node.id)
                    stack.extend(children_map.get(node.id, []))

            # Detect concurrent siblings (e.g. launched inside the same asyncio.gather).
            t_start = target.metadata.get("start_offset_ns")
            t_end = target.metadata.get("end_offset_ns")
            for sp in ordered:
                if sp.id == target.id or sp.id in self._ancestor_ids or sp.id in self._descendant_ids:
                    continue
                if sp.parent_span_id != target.parent_span_id:
                    continue
                s_start = sp.metadata.get("start_offset_ns")
                s_end = sp.metadata.get("end_offset_ns")
                if (
                    isinstance(t_start, (int, float))
                    and isinstance(t_end, (int, float))
                    and isinstance(s_start, (int, float))
                    and isinstance(s_end, (int, float))
                ):
                    if s_start < t_end and t_start < s_end:
                        self._concurrent_sibling_ids.add(sp.id)
                elif target.ended_at and sp.ended_at and sp.started_at and target.started_at:
                    if sp.started_at < target.ended_at and target.started_at < sp.ended_at:
                        self._concurrent_sibling_ids.add(sp.id)
        elif self.fork_from_seq is not None:
            # Fork requested past all recorded spans.
            self._fork_active = True
            self._target_seq = self.fork_from_seq

    def record_error(self, message: str) -> None:
        with self._lock:
            self._recorded_errors.append(message)

    def _consume(self, sp: Span) -> None:
        self._used_span_ids.add(sp.id)

    def _find_candidate(self, name: str, args_hash: str, call_path: str) -> tuple[Span | None, bool]:
        """Return `(candidate_or_none, matched_by_hash_or_path)`. Caller holds `_lock`."""
        if call_path and call_path in self._by_call_path:
            cand = self._by_call_path[call_path]
            if cand.id not in self._used_span_ids:
                return cand, cand.args_hash == args_hash
            # Already consumed (e.g. loop/retry outside recorded path): fall through.

        # Legacy fixtures without call_path (or non-matching path in step_index/hybrid).
        if not self._by_call_path or self.mode in ("step_index", "hybrid"):
            if self.mode in ("strict_hash", "hybrid"):
                bucket = self._by_hash.get((name, args_hash), [])
                while self._cursor_hash.get((name, args_hash), 0) < len(bucket):
                    idx = self._cursor_hash.get((name, args_hash), 0)
                    self._cursor_hash[(name, args_hash)] = idx + 1
                    cand = bucket[idx]
                    if cand.id not in self._used_span_ids:
                        return cand, True
            if self.mode in ("step_index", "hybrid"):
                bucket = self._by_name.get(name, [])
                while self._cursor_name.get(name, 0) < len(bucket):
                    idx = self._cursor_name.get(name, 0)
                    self._cursor_name[name] = idx + 1
                    cand = bucket[idx]
                    if cand.id not in self._used_span_ids:
                        return cand, cand.args_hash == args_hash
        return None, False

    def resolve(
        self,
        seq: int,
        name: str,
        args_hash: str,
        span_type: SpanType = "tool",
        *,
        call_path: str = "",
    ) -> tuple[_MatchStatus, Span | None]:
        """Resolve how a span should execute: live, replay, override, or fallback."""
        with self._lock:
            cand, hash_ok = self._find_candidate(name, args_hash, call_path)

            if cand is not None:
                # 1. Fork mode: decide using RECORDED fixture ancestry/order, never shifted live `seq` (C9).
                if self._fork_active:
                    if cand.id in self._ancestor_ids:
                        self._consume(cand)
                        return "live", None
                    if cand.id == self._target_id or cand.id in self._descendant_ids:
                        self._consume(cand)
                        self._fork_reached = True
                        return "live", None
                    if (
                        self._target_seq is not None
                        and cand.seq > self._target_seq
                        and cand.id not in self._concurrent_sibling_ids
                    ):
                        self._consume(cand)
                        self._fork_reached = True
                        return "live", None
                    # Pre-fork span or concurrent sibling: replay strictly if args match.
                    if self.mode == "strict_hash" and not hash_ok:
                        if self.allow_live_fallback:
                            return "fallback", None
                        msg = (
                            f"Strict replay miss for span '{name}' (call_path={call_path or 'n/a'}, "
                            f"expected_hash={cand.args_hash}, got_hash={args_hash}, mode={self.mode}). "
                            "Pass allow_live_fallback=True to opt into live execution on misses."
                        )
                        self._recorded_errors.append(msg)
                        raise ReplayMissError(msg)
                    self._consume(cand)
                    return "replay", cand

                # 2. Non-fork replay: descend ONLY into THIS container span if it actually has children (C8).
                if span_type == "agent" and cand.id in self._has_children:
                    self._consume(cand)
                    return "live", None

                if self.mode == "strict_hash" and not hash_ok:
                    if self.allow_live_fallback:
                        return "fallback", None
                    msg = (
                        f"Strict replay miss for span '{name}' (call_path={call_path or 'n/a'}, "
                        f"expected_hash={cand.args_hash}, got_hash={args_hash}, mode={self.mode}). "
                        "Pass allow_live_fallback=True to opt into live execution on misses."
                    )
                    self._recorded_errors.append(msg)
                    raise ReplayMissError(msg)

                self._consume(cand)
                return "replay", cand

            # No candidate matched this call.
            # If we are already inside a forked live tail, allow new calls to execute live.
            if self._fork_active and self._fork_reached:
                return "live", None

            # Legacy callers using fork_from_seq without call_path metadata or fork_from_span_id.
            if (
                self._fork_active
                and self._target_id is None
                and self._target_seq is not None
                and seq >= self._target_seq
            ):
                self._fork_reached = True
                return "live", None

            # Non-fork strict replay fallback lookup by (name, args_hash) for fixtures recorded without call_path.
            if self.mode in ("strict_hash", "hybrid") and not self._by_call_path:
                expected = [s.args_hash for s in self._by_name.get(name, [])]
            else:
                expected = [s.args_hash for s in self._by_name.get(name, [])]

        if self.allow_live_fallback:
            return "fallback", None

        msg = (
            f"Strict replay miss for span '{name}' (call_path={call_path or 'n/a'}, seq={seq}, "
            f"args_hash={args_hash}, mode={self.mode}). "
            f"Recorded hashes for '{name}': {expected or 'none'}. "
            "Pass allow_live_fallback=True to opt into live execution on misses."
        )
        self.record_error(msg)
        raise ReplayMissError(msg)

    def unused_recorded_spans(self) -> list[Span]:
        with self._lock:
            return [
                s
                for s in sorted(self.fixtures, key=lambda x: x.seq)
                if s.id not in self._used_span_ids
            ]

    def match(self, seq: int, name: str, args_hash: str, span_type: SpanType = "tool", *, call_path: str = "") -> Span | None:
        status, sp = self.resolve(seq, name, args_hash, span_type, call_path=call_path)
        return sp if status == "replay" else None


@dataclass
class _ActiveRun:
    store: TraceStore
    trace: Trace
    replay: ReplayContext | None = None
    chaos: ChaosInjector | None = None
    on_event: Callable[[dict[str, Any]], None] | None = None
    _seq: int = 0
    _t0_ns: int = field(default_factory=time.perf_counter_ns)
    _child_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def next_seq(self) -> int:
        with self._lock:
            val = self._seq
            self._seq += 1
            return val

    def next_call_path(self, parent_path: str, span_name: str) -> str:
        with self._lock:
            bucket = self._child_counts.setdefault(parent_path, {})
            idx = bucket.get(span_name, 0)
            bucket[span_name] = idx + 1
        return f"{parent_path}/{span_name}#{idx}" if parent_path else f"{span_name}#{idx}"

    def offset_ns(self) -> int:
        return time.perf_counter_ns() - self._t0_ns

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        if self.on_event is not None:
            try:
                self.on_event({"event": event, **payload})
            except Exception:
                pass


_current_run: contextvars.ContextVar[_ActiveRun | None] = contextvars.ContextVar("agent_replay_run", default=None)
_current_span_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("agent_replay_span", default=None)
_current_span_obj: contextvars.ContextVar[Span | None] = contextvars.ContextVar("agent_replay_span_obj", default=None)
_current_call_path: contextvars.ContextVar[str] = contextvars.ContextVar("agent_replay_call_path", default="")


def get_active_run() -> _ActiveRun | None:
    return _current_run.get()


def submit_traced(
    executor: concurrent.futures.Executor,
    fn: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> concurrent.futures.Future[Any]:
    """Submit a callable to a `ThreadPoolExecutor` while preserving active trace/replay context (C7 fix)."""
    ctx = contextvars.copy_context()
    return executor.submit(ctx.run, fn, *args, **kwargs)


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
    """Create a root trace context for sync or async agent executions.

    In strict replay mode, any swallowed `ReplayMissError` or unexecuted recorded span
    causes `ReplayVerificationError` to be raised on clean exit (C6 fix).
    """
    tr = Trace(
        agent_name=agent_name,
        version_tag=version_tag,
        parent_trace_id=parent_trace_id,
        fork_from_span_id=fork_from_span_id,
        input_summary=scrub_text(input_summary),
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
    path_tok = _current_call_path.set("")
    final_status = "ok"
    try:
        yield tr
        # Fail closed on clean exit if any miss was swallowed or recorded spans were skipped (C6).
        if replay is not None:
            with replay._lock:
                swallowed = list(replay._recorded_errors)
            if swallowed:
                final_status = "error"
                raise ReplayVerificationError(
                    f"Replay failed ({len(swallowed)} miss/error(s) caught inside agent): " + "; ".join(swallowed),
                    misses=swallowed,
                )
            if (
                not replay._fork_active
                and not replay.allow_live_fallback
                and replay.mode == "strict_hash"
            ):
                unused = replay.unused_recorded_spans()
                if unused:
                    final_status = "error"
                    names = [s.name for s in unused]
                    raise ReplayVerificationError(
                        f"Strict replay left {len(unused)} recorded call(s) unexecuted: {names}",
                        unused_spans=names,
                    )
    except BaseException:
        final_status = "error"
        raise
    finally:
        safe_final = scrub_data(tr.final_output) if tr.final_output is not None else None
        store.finalize_trace_rollups(tr.id, final_status, safe_final, utc_now())
        _current_call_path.reset(path_tok)
        _current_span_id.reset(span_tok)
        _current_run.reset(run_tok)


def _extract_input(
    func: Callable[..., Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    ignore_args: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Bind ALL arguments including `self`/`cls` so distinct instances/tenants never collide (C2)."""
    try:
        sig = inspect.signature(func)
        bound = sig.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        return {k: v for k, v in bound.arguments.items() if k.lower() not in ignore_args}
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

    clean_out: Any = None
    if output_data is not None:
        if encode_typed and error is None:
            typed_env, unreplayable, env_redacted = encode_replay_value(output_data)
            if typed_env is not None:
                sp.metadata["typed_output"] = typed_env
            if unreplayable is not None:
                sp.metadata["unreplayable_type"] = unreplayable
            if env_redacted:
                sp.metadata["redacted_output"] = True
            clean_out, plain_redacted = scrub_with_flag(output_data)
            if plain_redacted and typed_env is None:
                sp.metadata["redacted_output"] = True
        else:
            clean_out = scrub_data(output_data)

    sp.output_data = clean_out
    sp.error = scrub_text(error) if error is not None else None
    sp.status = "error" if error else "ok"
    sp.latency_ms = round(sp.latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
    sp.metadata["end_offset_ns"] = run.offset_ns()
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    _emit_span_end(run, sp)
    return output_data, error


def _record_live_exception(run: _ActiveRun, sp: Span, exc: BaseException, t0: float) -> None:
    sp.metadata["recorded_exception"] = encode_exception(exc)
    sp.metadata["end_offset_ns"] = run.offset_ns()
    sp.error = scrub_text(f"{type(exc).__name__}: {exc}")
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
    path_tok: contextvars.Token[str]
    t0: float


def _begin_decorated_span(
    run: _ActiveRun,
    func: Callable[..., Any],
    span_name: str,
    span_type: SpanType,
    model: str | None,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    ignore_args: frozenset[str] = frozenset(),
) -> _PreparedSpan:
    raw_input = _extract_input(func, args, kwargs, ignore_args=ignore_args)
    args_hash = canonical_hash(span_name, raw_input, volatile_keys=ignore_args or None, strict_objects=True)
    clean_input = scrub_data(raw_input)
    seq = run.next_seq()
    parent_id = _current_span_id.get()
    parent_path = _current_call_path.get()
    call_path = run.next_call_path(parent_path, span_name)

    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=seq,
        span_type=span_type,
        name=span_name,
        args_hash=args_hash,
        input_data=clean_input,
        model=model,
        metadata={"call_path": call_path, "start_offset_ns": run.offset_ns()},
    )

    match_mode: _MatchStatus = "live"
    replayed: Span | None = None
    if run.replay is not None:
        match_mode, replayed = run.replay.resolve(seq, span_name, args_hash, span_type, call_path=call_path)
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
    path_tok = _current_call_path.set(call_path)
    return _PreparedSpan(
        sp=sp,
        mode=match_mode,
        replayed=replayed,
        has_override=has_ov,
        override_value=ov_val,
        span_tok=span_tok,
        obj_tok=obj_tok,
        path_tok=path_tok,
        t0=time.perf_counter(),
    )


def _close_span_tokens(prep: _PreparedSpan) -> None:
    _current_call_path.reset(prep.path_tok)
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
        for k in ("recorded_exception", "typed_output", "unreplayable_type", "redacted_output"):
            if k in rec.metadata:
                sp.metadata[k] = rec.metadata[k]

        if rec.error:
            _finish_span_with_chaos(run, sp, None, prep.t0, rec.error, encode_typed=False)
            if rec.chaos_applied:
                raise ChaosInjectedError(rec.error)
            raise reconstruct_exception(rec.metadata, rec.error)

        try:
            restored = decode_replay_value(sp.name, rec.metadata, rec.output_data)
        except UnreplayableValueError as exc:
            if run.replay is not None:
                run.replay.record_error(str(exc))
            _finish_span_with_chaos(run, sp, None, prep.t0, str(exc), encode_typed=False)
            raise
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
    parent_path = _current_call_path.get()
    call_path = run.next_call_path(parent_path, name)
    args_hash = canonical_hash(name, input_data)
    clean_input = scrub_data(input_data)
    merged_meta = scrub_data(metadata or {})
    merged_meta["call_path"] = call_path
    merged_meta["start_offset_ns"] = run.offset_ns()
    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=run.next_seq(),
        span_type=span_type,
        name=name,
        args_hash=args_hash,
        input_data=clean_input,
        model=model,
        metadata=merged_meta,
    )
    run.store.save_span(sp)
    run.emit(
        "span_start",
        {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model},
    )
    tok = _current_span_id.set(sp.id)
    obj_tok = _current_span_obj.set(sp)
    path_tok = _current_call_path.set(call_path)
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
        _current_call_path.reset(path_tok)
        _current_span_obj.reset(obj_tok)
        _current_span_id.reset(tok)


def trace(
    name: str | None = None,
    *,
    span_type: SpanType = "tool",
    model: str | None = None,
    tokens_fn: Callable[[Any], tuple[int, int]] | None = None,
    ignore_args: tuple[str, ...] | set[str] | frozenset[str] = (),
) -> Callable[[F], F]:
    """Decorator for sync/async agent steps with strict cassette replay & chaos hooks."""
    ignored = frozenset(k.lower() for k in ignore_args)

    def decorator(func: F) -> F:
        span_name = name or func.__name__

        if inspect.isgeneratorfunction(func):

            @functools.wraps(func)
            def gen_wrapper(*args: Any, **kwargs: Any) -> Any:
                run = _current_run.get()
                if run:
                    msg = (
                        f"Generator function '{span_name}' cannot be faithfully traced or replayed; "
                        "materialize and return a list/tuple instead."
                    )
                    if run.replay is not None:
                        run.replay.record_error(msg)
                    raise UnreplayableValueError(msg)
                return func(*args, **kwargs)

            return gen_wrapper  # type: ignore[return-value]

        if inspect.isasyncgenfunction(func):

            @functools.wraps(func)
            async def agen_wrapper(*args: Any, **kwargs: Any) -> Any:
                run = _current_run.get()
                if run:
                    msg = (
                        f"Async generator function '{span_name}' cannot be faithfully traced or replayed; "
                        "materialize and return a list/tuple instead."
                    )
                    if run.replay is not None:
                        run.replay.record_error(msg)
                    raise UnreplayableValueError(msg)
                return func(*args, **kwargs)

            return agen_wrapper  # type: ignore[return-value]

        if asyncio.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                run = _current_run.get()
                if not run:
                    return await func(*args, **kwargs)
                prep = _begin_decorated_span(run, func, span_name, span_type, model, args, kwargs, ignored)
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
            prep = _begin_decorated_span(run, func, span_name, span_type, model, args, kwargs, ignored)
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
