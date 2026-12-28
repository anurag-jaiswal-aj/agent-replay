from __future__ import annotations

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


def _spans_overlapped(a: Span, b: Span) -> bool:
    """Return True if two recorded spans overlapped in execution time (concurrent siblings)."""
    a_start, a_end = a.metadata.get("start_offset_ns"), a.metadata.get("end_offset_ns")
    b_start, b_end = b.metadata.get("start_offset_ns"), b.metadata.get("end_offset_ns")
    if (
        isinstance(a_start, (int, float))
        and isinstance(a_end, (int, float))
        and isinstance(b_start, (int, float))
        and isinstance(b_end, (int, float))
    ):
        return a_start < b_end and b_start < a_end
    if a.started_at and a.ended_at and b.started_at and b.ended_at:
        return a.started_at < b.ended_at and b.started_at < a.ended_at
    return False


def _parent_of_call_path(call_path: str) -> str:
    idx = call_path.rfind("/")
    return call_path[:idx] if idx != -1 else ""


@dataclass
class ReplayContext:
    """Cassette replay + time-travel fork controller attached to a trace run.

    Invariants:
    - Any span with recorded children (regardless of `span_type`) descends after verifying
      its own `args_hash` in non-fork strict mode — unless explicitly overridden, in which
      case its descendants are transitively marked consumed.
    - Sequential sibling reordering under the same parent raises `ReplayMissError`, while
      genuinely overlapping concurrent siblings (`asyncio.gather` / `submit_traced`) match
      by `(parent_path, name, args_hash)` regardless of arrival order.
    - `span_overrides` matches fork targets by span ID or name before live execution.
    - Swallowed misses/unreplayable errors fail closed on `trace_run` exit even when masked
      by another exception.
    - `with span(...):` context blocks participate cleanly in strict verification.
    """

    fixtures: list[Span]
    mode: ReplayMode = "strict_hash"
    allow_live_fallback: bool = False
    fork_from_seq: int | None = None
    fork_from_span_id: str | None = None
    span_overrides: dict[str, Any] = field(default_factory=dict)
    chaos: ChaosInjector | None = None
    _by_id: dict[str, Span] = field(default_factory=dict, init=False)
    _children_map: dict[str, list[Span]] = field(default_factory=dict, init=False)
    _by_call_path: dict[str, Span] = field(default_factory=dict, init=False)
    _by_parent_name_hash: dict[tuple[str, str, str], list[Span]] = field(default_factory=dict, init=False)
    _by_hash: dict[tuple[str, str], list[Span]] = field(default_factory=dict, init=False)
    _by_name: dict[str, list[Span]] = field(default_factory=dict, init=False)
    _cursor_hash: dict[tuple[str, str], int] = field(default_factory=dict, init=False)
    _cursor_name: dict[str, int] = field(default_factory=dict, init=False)
    _has_children: set[str] = field(default_factory=set, init=False)
    _ancestor_ids: set[str] = field(default_factory=set, init=False)
    _descendant_ids: set[str] = field(default_factory=set, init=False)
    _concurrent_sibling_ids: set[str] = field(default_factory=set, init=False)
    _consumed_by_parent: dict[str, list[Span]] = field(default_factory=dict, init=False)
    _target_id: str | None = field(default=None, init=False)
    _target_seq: int | None = field(default=None, init=False)
    _fork_active: bool = field(default=False, init=False)
    _fork_reached: bool = field(default=False, init=False)
    _used_span_ids: set[str] = field(default_factory=set, init=False)
    _recorded_errors: list[str] = field(default_factory=list, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        ordered = sorted(self.fixtures, key=lambda s: s.seq)
        self._by_id = {s.id: s for s in ordered}
        for sp in ordered:
            if sp.parent_span_id:
                self._has_children.add(sp.parent_span_id)
                self._children_map.setdefault(sp.parent_span_id, []).append(sp)
            cp = sp.metadata.get("call_path")
            if isinstance(cp, str) and cp:
                self._by_call_path[cp] = sp
                self._by_parent_name_hash.setdefault(
                    (_parent_of_call_path(cp), sp.name, sp.args_hash), []
                ).append(sp)
            self._by_hash.setdefault((sp.name, sp.args_hash), []).append(sp)
            self._by_name.setdefault(sp.name, []).append(sp)

        target: Span | None = None
        if self.fork_from_span_id:
            target = self._by_id.get(self.fork_from_span_id)
            if target is None:
                raise KeyError(f"Span '{self.fork_from_span_id}' not found in replay fixtures")
        elif self.fork_from_seq is not None:
            target = next((s for s in ordered if s.seq == self.fork_from_seq), None)
            if target is None:
                target = next((s for s in ordered if s.seq >= self.fork_from_seq), None)

        if target is not None:
            self._fork_active = True
            self._target_id = target.id
            self._target_seq = target.seq

            cur_pid = target.parent_span_id
            while cur_pid and cur_pid not in self._ancestor_ids:
                self._ancestor_ids.add(cur_pid)
                parent_sp = self._by_id.get(cur_pid)
                cur_pid = parent_sp.parent_span_id if parent_sp else None

            stack = list(self._children_map.get(target.id, []))
            while stack:
                node = stack.pop()
                if node.id not in self._descendant_ids:
                    self._descendant_ids.add(node.id)
                    stack.extend(self._children_map.get(node.id, []))

            for sp in ordered:
                if sp.id == target.id or sp.id in self._ancestor_ids or sp.id in self._descendant_ids:
                    continue
                if sp.parent_span_id != target.parent_span_id:
                    continue
                if _spans_overlapped(sp, target):
                    self._concurrent_sibling_ids.add(sp.id)
        elif self.fork_from_seq is not None:
            self._fork_active = True
            self._target_seq = self.fork_from_seq

    def record_error(self, message: str) -> None:
        with self._lock:
            self._recorded_errors.append(message)

    def mark_fork_reached(self) -> None:
        with self._lock:
            if self._fork_active:
                self._fork_reached = True

    def _consume(self, sp: Span) -> None:
        self._used_span_ids.add(sp.id)

    def _consume_subtree(self, span_id: str) -> None:
        stack = [span_id]
        while stack:
            sid = stack.pop()
            if sid not in self._used_span_ids:
                self._used_span_ids.add(sid)
                for child in self._children_map.get(sid, []):
                    stack.append(child.id)

    def _has_override(self, cand: Span, name: str) -> bool:
        return bool(self.span_overrides and (cand.id in self.span_overrides or name in self.span_overrides))

    def _check_sequential_order(self, parent_key: str, cand: Span) -> None:
        """Fail if a non-overlapping sequential sibling with higher seq already executed. Caller holds `_lock`."""
        prior_list = self._consumed_by_parent.get(parent_key, [])
        for prev in prior_list:
            if prev.seq > cand.seq and not _spans_overlapped(prev, cand):
                msg = (
                    f"Strict replay order violation: span '{cand.name}' (seq={cand.seq}) "
                    f"executed after non-overlapping sibling '{prev.name}' (seq={prev.seq})."
                )
                self._recorded_errors.append(msg)
                raise ReplayMissError(msg)
        prior_list.append(cand)
        self._consumed_by_parent[parent_key] = prior_list

    def _find_candidate(self, name: str, args_hash: str, call_path: str) -> tuple[Span | None, bool]:
        """Return `(candidate_or_none, hash_ok)`. Caller holds `_lock`."""
        if call_path and call_path in self._by_call_path:
            cand = self._by_call_path[call_path]
            if cand.id not in self._used_span_ids:
                if cand.args_hash == args_hash or self.mode != "strict_hash":
                    return cand, cand.args_hash == args_hash
                # Arrival-order race tolerance strictly for overlapping concurrent siblings!
                parent_path = _parent_of_call_path(call_path)
                for alt in self._by_parent_name_hash.get((parent_path, name, args_hash), []):
                    if alt.id not in self._used_span_ids and _spans_overlapped(cand, alt):
                        return alt, True
                return cand, False

        # Fallback: when thread-pool arrival shifted `#0`/`#1` beyond recorded path, check unused concurrent sibling.
        if call_path and self._by_call_path:
            parent_path = _parent_of_call_path(call_path)
            for alt in self._by_parent_name_hash.get((parent_path, name, args_hash), []):
                if alt.id not in self._used_span_ids:
                    return alt, True

        # Legacy fixtures without call_path (or step_index / hybrid modes).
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
        is_context_span: bool = False,
    ) -> tuple[_MatchStatus, Span | None]:
        """Resolve how a span should execute: live, replay, override, or fallback."""
        with self._lock:
            cand, hash_ok = self._find_candidate(name, args_hash, call_path)
            parent_key = _parent_of_call_path(call_path) if call_path else (cand.parent_span_id or "" if cand else "")

            if cand is not None:
                # 1. Explicit override wins even on fork targets & container spans!
                if self._has_override(cand, name):
                    if not is_context_span:
                        self._consume_subtree(cand.id)
                    else:
                        self._consume(cand)
                    if self._fork_active:
                        self._fork_reached = True
                    return "override", cand

                # 2. Fork mode: decide using RECORDED fixture ancestry/order, never shifted live `seq`.
                if self._fork_active:
                    if cand.id in self._ancestor_ids:
                        if self.mode == "strict_hash" and not hash_ok and not self.allow_live_fallback:
                            msg = (
                                f"Strict replay miss for container span '{name}' (call_path={call_path or 'n/a'}, "
                                f"expected_hash={cand.args_hash}, got_hash={args_hash}, mode={self.mode})."
                            )
                            self._recorded_errors.append(msg)
                            raise ReplayMissError(msg)
                        self._consume(cand)
                        return "live", cand
                    if cand.id == self._target_id or cand.id in self._descendant_ids:
                        self._consume(cand)
                        self._fork_reached = True
                        return "live", cand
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
                        if self._fork_reached:
                            self._consume_subtree(cand.id)
                            return "live", None
                        if self.allow_live_fallback:
                            return "fallback", None
                        msg = (
                            f"Strict replay miss for span '{name}' (call_path={call_path or 'n/a'}, "
                            f"expected_hash={cand.args_hash}, got_hash={args_hash}, mode={self.mode}). "
                            "Pass allow_live_fallback=True to opt into live execution on misses."
                        )
                        self._recorded_errors.append(msg)
                        raise ReplayMissError(msg)
                    if cand.id in self._has_children and not is_context_span:
                        # Replaying a pre-fork container skips its recorded children — mark subtree consumed.
                        self._consume_subtree(cand.id)
                    else:
                        self._consume(cand)
                    if is_context_span:
                        return "live", cand
                    return "replay", cand

                # 3. Non-fork strict replay: check hash AND sequential sibling order!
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

                if self.mode == "strict_hash" and not self.allow_live_fallback:
                    self._check_sequential_order(parent_key, cand)

                # Descend into ANY container span that actually has recorded children (regardless of span_type!).
                if cand.id in self._has_children or is_context_span:
                    self._consume(cand)
                    return "live", cand

                self._consume(cand)
                return "replay", cand

            # No candidate matched this call.
            if self._fork_active and self._fork_reached:
                return "live", None

            if (
                self._fork_active
                and self._target_id is None
                and self._target_seq is not None
                and seq >= self._target_seq
            ):
                self._fork_reached = True
                return "live", None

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
    _max_replayed_end_ns: int = 0
    _fork_epoch_shift_ns: int | None = None
    _span_epoch_shifts: dict[str, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def next_seq(self) -> int:
        with self._lock:
            val = self._seq
            self._seq += 1
            return val

    def next_call_path(self, parent_path: str, span_name: str) -> str:
        safe_name = span_name.replace("%", "%25").replace("/", "%2F")
        with self._lock:
            bucket = self._child_counts.setdefault(parent_path, {})
            idx = bucket.get(safe_name, 0)
            bucket[safe_name] = idx + 1
        return f"{parent_path}/{safe_name}#{idx}" if parent_path else f"{safe_name}#{idx}"

    def offset_ns(self) -> int:
        return time.perf_counter_ns() - self._t0_ns

    def note_replayed_end_ns(self, end_ns: int | float) -> None:
        with self._lock:
            iv = int(end_ns)
            if iv > self._max_replayed_end_ns:
                self._max_replayed_end_ns = iv

    def start_offset_ns_for(self, span_id: str, replayed: Span | None, mode: _MatchStatus) -> int:
        raw_now = self.offset_ns()
        if self.replay is None or not self.replay._fork_active:
            return raw_now
        if replayed is not None:
            rec_start = replayed.metadata.get("start_offset_ns")
            rec_end = replayed.metadata.get("end_offset_ns")
            if isinstance(rec_start, (int, float)) and isinstance(rec_end, (int, float)):
                is_concurrent_target = (
                    mode == "live"
                    and replayed.id == self.replay._target_id
                    and bool(self.replay._concurrent_sibling_ids)
                )
                if mode in ("replay", "override") or is_concurrent_target:
                    self.note_replayed_end_ns(rec_end)
                    return int(rec_start)
                if mode == "live" and replayed.id in self.replay._ancestor_ids:
                    return int(rec_start)
        with self._lock:
            if self.replay._fork_reached or self._max_replayed_end_ns > 0:
                needed = max(0, self._max_replayed_end_ns + 1 - raw_now)
                if self._fork_epoch_shift_ns is None or needed > self._fork_epoch_shift_ns:
                    self._fork_epoch_shift_ns = needed
                shift = self._fork_epoch_shift_ns
                self._span_epoch_shifts[span_id] = shift
                return raw_now + shift
        return raw_now

    def end_offset_ns_for(self, span_id: str, *, is_ancestor: bool = False) -> int:
        raw_now = self.offset_ns()
        with self._lock:
            shift = self._span_epoch_shifts.pop(span_id, 0)
            max_end = self._max_replayed_end_ns
        val = raw_now + shift
        if is_ancestor and max_end > val:
            return max_end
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
_current_call_path: contextvars.ContextVar[str] = contextvars.ContextVar("agent_replay_call_path", default="")


def get_active_run() -> _ActiveRun | None:
    return _current_run.get()


def submit_traced(
    executor: concurrent.futures.Executor,
    fn: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> concurrent.futures.Future[Any]:
    """Submit a callable to a `ThreadPoolExecutor` while preserving active trace/replay context."""
    ctx = contextvars.copy_context()
    return executor.submit(ctx.run, fn, *args, **kwargs)


def record_llm_usage(tokens_in: int = 0, tokens_out: int = 0, model: str | None = None) -> None:
    """Attach token usage / model metadata to the currently open span (thread-safe)."""
    run = _current_run.get()
    sp = _current_span_obj.get()
    if sp is not None and run is not None:
        with run._lock:
            sp.tokens_in += tokens_in
            sp.tokens_out += tokens_out
            if model:
                sp.model = model
        run.store.save_span(sp)
        return
    sid = _current_span_id.get()
    if not run or not sid:
        return
    for row in reversed(run.store.get_spans(run.trace.id)):
        if row.id == sid:
            with run._lock:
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

    In strict replay mode, any swallowed `ReplayMissError`/`UnreplayableValueError` or
    unexecuted recorded span causes `ReplayVerificationError` to be raised on exit —
    even if the agent masked the miss by raising a different exception.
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
    span_obj_tok = _current_span_obj.set(None)
    path_tok = _current_call_path.set("")
    final_status = "ok"
    try:
        yield tr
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
    except BaseException as exc:
        final_status = "error"
        if replay is not None and not isinstance(exc, (ReplayMissError, UnreplayableValueError)):
            with replay._lock:
                swallowed = list(replay._recorded_errors)
            if swallowed:
                raise ReplayVerificationError(
                    f"Replay failed ({len(swallowed)} miss/error(s) masked by {type(exc).__name__}): "
                    + "; ".join(swallowed),
                    misses=swallowed,
                ) from exc
        raise
    finally:
        safe_final = scrub_data(tr.final_output) if tr.final_output is not None else None
        store.finalize_trace_rollups(tr.id, final_status, safe_final, utc_now())
        _current_call_path.reset(path_tok)
        _current_span_obj.reset(span_obj_tok)
        _current_span_id.reset(span_tok)
        _current_run.reset(run_tok)


def _extract_input(
    func: Callable[..., Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    ignore_args: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Bind ALL arguments including `self`/`cls` and drop ONLY top-level `ignore_args` names."""
    try:
        sig = inspect.signature(func)
        bound = sig.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        result: dict[str, Any] = {}
        for k, v in bound.arguments.items():
            if k.lower() in ignore_args:
                continue
            param = sig.parameters.get(k)
            if param is not None and param.kind == inspect.Parameter.VAR_KEYWORD and isinstance(v, dict):
                result[k] = {wk: wv for wk, wv in v.items() if wk.lower() not in ignore_args}
            else:
                result[k] = v
        return result
    except Exception:
        return {"args": list(args), "kwargs": {k: v for k, v in kwargs.items() if k.lower() not in ignore_args}}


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
    is_ancestor: bool = False,
) -> tuple[Any, str | None]:
    chaos_mutated = False
    if run.chaos and error is None:
        chaos_out = run.chaos.apply(sp.name, sp.span_type, output_data)
        sp.chaos_applied = list(chaos_out.faults_applied)
        if chaos_out.extra_latency_ms:
            sp.latency_ms += chaos_out.extra_latency_ms
        if chaos_out.raise_error:
            error = chaos_out.raise_error
            chaos_mutated = True
        elif chaos_out.has_override:
            output_data = chaos_out.override_output
            chaos_mutated = True
            # Discard stale pre-chaos typed envelope so mutated chaos output is freshly encoded!
            sp.metadata.pop("typed_output", None)
            sp.metadata.pop("unreplayable_type", None)
            sp.metadata.pop("redacted_output", None)
            encode_typed = True

    if chaos_mutated and run.replay is not None:
        run.replay.mark_fork_reached()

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
    if "end_offset_ns" not in sp.metadata:
        sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id, is_ancestor=is_ancestor)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    _emit_span_end(run, sp)
    return output_data, error


def _record_live_exception(
    run: _ActiveRun,
    sp: Span,
    exc: BaseException,
    t0: float,
    *,
    is_ancestor: bool = False,
) -> None:
    sp.metadata["recorded_exception"] = encode_exception(exc)
    if "end_offset_ns" not in sp.metadata:
        sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id, is_ancestor=is_ancestor)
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
    is_ancestor: bool = False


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
    # Filter `ignore_args` ONLY at top-level bound params (never recursively inside nested dicts/models!).
    raw_input = _extract_input(func, args, kwargs, ignore_args=ignore_args)
    try:
        args_hash = canonical_hash(span_name, raw_input, volatile_keys=None, strict_objects=True)
    except UnreplayableValueError as exc:
        if run.replay is not None:
            run.replay.record_error(str(exc))
        raise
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
        metadata={"call_path": call_path},
    )

    match_mode: _MatchStatus = "live"
    replayed: Span | None = None
    if run.replay is not None:
        match_mode, replayed = run.replay.resolve(seq, span_name, args_hash, span_type, call_path=call_path)
        if match_mode == "fallback":
            sp.metadata["replay_fallback"] = True

    effective_call_path = call_path
    if replayed is not None:
        rec_cp = replayed.metadata.get("call_path")
        if isinstance(rec_cp, str) and rec_cp:
            effective_call_path = rec_cp
        sp.metadata["call_path"] = effective_call_path

    is_ancestor = bool(
        run.replay is not None
        and run.replay._fork_active
        and match_mode == "live"
        and replayed is not None
        and replayed.id in run.replay._ancestor_ids
    )
    sp.metadata["start_offset_ns"] = run.start_offset_ns_for(sp.id, replayed, match_mode)
    if (
        run.replay is not None
        and run.replay._fork_active
        and match_mode == "live"
        and replayed is not None
        and replayed.id == run.replay._target_id
        and run.replay._concurrent_sibling_ids
    ):
        rec_end = replayed.metadata.get("end_offset_ns")
        if isinstance(rec_end, (int, float)):
            sp.metadata["end_offset_ns"] = int(rec_end)
            run.note_replayed_end_ns(rec_end)

    has_ov, ov_val = _check_override(run, span_name, replayed)
    run.store.save_span(sp)
    run.emit(
        "span_start",
        {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model},
    )
    span_tok = _current_span_id.set(sp.id)
    obj_tok = _current_span_obj.set(sp)
    path_tok = _current_call_path.set(effective_call_path)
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
        is_ancestor=is_ancestor,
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
        if prep.replayed is not None:
            for tk in ("start_offset_ns", "end_offset_ns"):
                if tk in prep.replayed.metadata:
                    sp.metadata[tk] = prep.replayed.metadata[tk]
            if isinstance(prep.replayed.metadata.get("end_offset_ns"), (int, float)):
                run.note_replayed_end_ns(prep.replayed.metadata["end_offset_ns"])
        out, err = _finish_span_with_chaos(run, sp, prep.override_value, prep.t0)
        if err:
            raise ChaosInjectedError(err)
        return True, out

    if prep.mode == "replay" and prep.replayed is not None:
        rec = prep.replayed
        sp.replayed_from_span_id = rec.id
        sp.tokens_in = rec.tokens_in
        sp.tokens_out = rec.tokens_out
        sp.model = rec.model or default_model
        sp.chaos_applied = list(rec.chaos_applied)
        # Preserve original recorded overlap offsets so nested forks still detect concurrent siblings!
        for k in ("recorded_exception", "typed_output", "unreplayable_type", "redacted_output", "start_offset_ns", "end_offset_ns"):
            if k in rec.metadata:
                sp.metadata[k] = rec.metadata[k]
        if isinstance(rec.metadata.get("end_offset_ns"), (int, float)):
            run.note_replayed_end_ns(rec.metadata["end_offset_ns"])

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
    out, err = _finish_span_with_chaos(run, prep.sp, result, prep.t0, is_ancestor=prep.is_ancestor)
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

    Participates in strict replay verification (consuming the matching recorded span
    and verifying `args_hash`), though Python cannot skip the `with`-block body itself.
    """
    run = _current_run.get()
    if not run:
        yield Span(trace_id="untracked", name=name, span_type=span_type, input_data=input_data)
        return

    parent_id = _current_span_id.get()
    parent_path = _current_call_path.get()
    call_path = run.next_call_path(parent_path, name)
    try:
        args_hash = canonical_hash(name, input_data, strict_objects=True)
    except UnreplayableValueError as exc:
        if run.replay is not None:
            run.replay.record_error(str(exc))
        raise
    clean_input = scrub_data(input_data)
    seq = run.next_seq()
    matched_mode: _MatchStatus = "live"
    matched_span: Span | None = None
    if run.replay is not None:
        matched_mode, matched_span = run.replay.resolve(
            seq, name, args_hash, span_type, call_path=call_path, is_context_span=True
        )
    effective_call_path = call_path
    if matched_span is not None:
        rec_cp = matched_span.metadata.get("call_path")
        if isinstance(rec_cp, str) and rec_cp:
            effective_call_path = rec_cp
    is_ancestor = bool(
        run.replay is not None
        and run.replay._fork_active
        and matched_mode == "live"
        and matched_span is not None
        and (matched_span.id in run.replay._ancestor_ids or matched_span.id in run.replay._has_children)
    )
    merged_meta = scrub_data(metadata or {})
    merged_meta["call_path"] = effective_call_path
    merged_meta["context_span"] = True
    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=seq,
        span_type=span_type,
        name=name,
        args_hash=args_hash,
        input_data=clean_input,
        model=model,
        metadata=merged_meta,
    )
    sp.metadata["start_offset_ns"] = run.start_offset_ns_for(sp.id, matched_span, matched_mode)
    if (
        run.replay is not None
        and run.replay._fork_active
        and matched_mode == "live"
        and matched_span is not None
        and matched_span.id == run.replay._target_id
        and run.replay._concurrent_sibling_ids
    ):
        rec_end = matched_span.metadata.get("end_offset_ns")
        if isinstance(rec_end, (int, float)):
            sp.metadata["end_offset_ns"] = int(rec_end)
            run.note_replayed_end_ns(rec_end)
    run.store.save_span(sp)
    run.emit(
        "span_start",
        {"span_id": sp.id, "seq": sp.seq, "name": sp.name, "span_type": sp.span_type, "model": sp.model},
    )
    tok = _current_span_id.set(sp.id)
    obj_tok = _current_span_obj.set(sp)
    path_tok = _current_call_path.set(effective_call_path)
    t0 = time.perf_counter()
    try:
        yield sp
        out, err = _finish_span_with_chaos(run, sp, sp.output_data, t0, sp.error, is_ancestor=is_ancestor)
        sp.output_data = out
        if err:
            raise ChaosInjectedError(err)
    except ChaosInjectedError:
        raise
    except BaseException as exc:
        _record_live_exception(run, sp, exc, t0, is_ancestor=is_ancestor)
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
                yield from func(*args, **kwargs)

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
                async for item in func(*args, **kwargs):
                    yield item

            return agen_wrapper  # type: ignore[return-value]

        if inspect.iscoroutinefunction(func):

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
                except BaseException as exc:
                    if prep.mode != "replay":
                        _record_live_exception(run, prep.sp, exc, prep.t0, is_ancestor=prep.is_ancestor)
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
            except BaseException as exc:
                if prep.mode != "replay":
                    _record_live_exception(run, prep.sp, exc, prep.t0, is_ancestor=prep.is_ancestor)
                raise
            finally:
                _close_span_tokens(prep)

        return sync_wrapper  # type: ignore[return-value]

    return decorator
