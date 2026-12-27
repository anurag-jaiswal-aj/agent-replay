from __future__ import annotations

import asyncio
import copy
import inspect
import json
from pathlib import Path
from typing import Any, Callable

from .chaos import ChaosInjector
from .exceptions import UnreplayableValueError
from .models import (
    Cassette,
    ChaosRule,
    ReplayMode,
    Span,
    SpanDiffItem,
    Trace,
    TraceDetail,
    TraceDiff,
    utc_now,
)
from .scrubber import canonical_hash, scrub_data
from .store import TraceStore
from .tracer import ReplayContext, trace_run


def levenshtein_distance(seq_a: list[str], seq_b: list[str]) -> int:
    if seq_a == seq_b:
        return 0
    if not seq_a:
        return len(seq_b)
    if not seq_b:
        return len(seq_a)
    prev = list(range(len(seq_b) + 1))
    for i, a in enumerate(seq_a, start=1):
        curr = [i] + [0] * len(seq_b)
        for j, b in enumerate(seq_b, start=1):
            cost = 0 if a == b else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[-1]


def _cleanup_temp_store(store: TraceStore) -> None:
    store.close()
    db = Path(store.db_path)
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(f"{db}{suffix}").unlink(missing_ok=True)
        except Exception:
            pass


def _reject_generator_result(res: Any) -> Any:
    if inspect.isgenerator(res) or inspect.isasyncgen(res):
        raise UnreplayableValueError(
            "replay_trace/areplay_trace received a generator/async-generator callable; "
            "materialize and return a list/tuple instead."
        )
    return res


def _run_replay_with_spans(
    store: TraceStore,
    agent_name: str,
    input_summary: str,
    fixtures: list[Span],
    agent_fn: Callable[[], Any],
    *,
    parent_trace_id: str | None = None,
    mode: ReplayMode = "strict_hash",
    allow_live_fallback: bool = False,
    fork_from_span_id: str | None = None,
    span_overrides: dict[str, Any] | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    version_tag: str = "replay",
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    seed: int = 42,
) -> tuple[Trace, Any]:
    fork_seq: int | None = None
    if fork_from_span_id:
        match = next((s for s in fixtures if s.id == fork_from_span_id), None)
        if not match:
            raise KeyError(f"Span {fork_from_span_id} not found in replay fixtures")
        fork_seq = match.seq

    injector = ChaosInjector(chaos_rules or [], seed=seed) if chaos_rules else None
    replay_ctx = ReplayContext(
        fixtures=fixtures,
        mode=mode,
        allow_live_fallback=allow_live_fallback,
        fork_from_seq=fork_seq,
        fork_from_span_id=fork_from_span_id,
        span_overrides=span_overrides or {},
        chaos=injector,
    )
    run_tags = list(dict.fromkeys([*(tags or []), "replay" if not fork_from_span_id else "fork"]))
    if chaos_rules:
        run_tags.append("chaos")

    def _invoke() -> Any:
        res = _reject_generator_result(agent_fn())
        if inspect.isawaitable(res):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return _reject_generator_result(asyncio.run(res))  # type: ignore[arg-type]
            if inspect.iscoroutine(res):
                res.close()
            raise RuntimeError(
                "replay_trace() received an async callable inside a running event loop; "
                "use `await areplay_trace(...)` instead."
            )
        return res

    result: Any = None
    with trace_run(
        agent_name=agent_name,
        store=store,
        input_summary=input_summary,
        version_tag=version_tag,
        tags=run_tags,
        metadata={"replayed_from": parent_trace_id, "mode": mode, **(metadata or {})},
        parent_trace_id=parent_trace_id,
        fork_from_span_id=fork_from_span_id,
        replay=replay_ctx,
        chaos=injector,
    ) as tr:
        result = _invoke()
        tr.final_output = scrub_data(result)

    saved = store.get_trace(tr.id)
    assert saved is not None
    return saved, result


async def areplay_trace(
    store: TraceStore,
    source_trace_id: str,
    agent_fn: Callable[[], Any],
    *,
    mode: ReplayMode = "strict_hash",
    allow_live_fallback: bool = False,
    fork_from_span_id: str | None = None,
    span_overrides: dict[str, Any] | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    version_tag: str = "replay",
    tags: list[str] | None = None,
    seed: int = 42,
) -> tuple[Trace, Any]:
    """Async counterpart to `replay_trace()` for awaiting coroutine agents (C7 fix)."""
    detail = store.get_trace_detail(source_trace_id)
    if not detail:
        raise KeyError(f"Trace not found: {source_trace_id}")
    fork_seq: int | None = None
    if fork_from_span_id:
        match = next((s for s in detail.spans if s.id == fork_from_span_id), None)
        if not match:
            raise KeyError(f"Span {fork_from_span_id} not found in trace {source_trace_id}")
        fork_seq = match.seq
    injector = ChaosInjector(chaos_rules or [], seed=seed) if chaos_rules else None
    replay_ctx = ReplayContext(
        fixtures=detail.spans,
        mode=mode,
        allow_live_fallback=allow_live_fallback,
        fork_from_seq=fork_seq,
        fork_from_span_id=fork_from_span_id,
        span_overrides=span_overrides or {},
        chaos=injector,
    )
    run_tags = list(dict.fromkeys([*(tags or []), "replay" if not fork_from_span_id else "fork"]))
    if chaos_rules:
        run_tags.append("chaos")

    result: Any = None
    with trace_run(
        agent_name=detail.trace.agent_name,
        store=store,
        input_summary=detail.trace.input_summary,
        version_tag=version_tag,
        tags=run_tags,
        metadata={"replayed_from": source_trace_id, "mode": mode},
        parent_trace_id=source_trace_id,
        fork_from_span_id=fork_from_span_id,
        replay=replay_ctx,
        chaos=injector,
    ) as tr:
        res = _reject_generator_result(agent_fn())
        result = _reject_generator_result(await res if inspect.isawaitable(res) else res)
        tr.final_output = scrub_data(result)

    saved = store.get_trace(tr.id)
    assert saved is not None
    return saved, result


def replay_trace(
    store: TraceStore,
    source_trace_id: str,
    agent_fn: Callable[[], Any],
    *,
    mode: ReplayMode = "strict_hash",
    allow_live_fallback: bool = False,
    fork_from_span_id: str | None = None,
    span_overrides: dict[str, Any] | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    version_tag: str = "replay",
    tags: list[str] | None = None,
    seed: int = 42,
) -> tuple[Trace, Any]:
    """Re-run sync or async `agent_fn` against a recorded trace cassette.

    Defaults to strict hash matching (`mode="strict_hash"`, `allow_live_fallback=False`):
    a changed argument or missing recorded call raises `ReplayMissError` rather than
    returning stale output or invoking live tools.
    """
    detail = store.get_trace_detail(source_trace_id)
    if not detail:
        raise KeyError(f"Trace not found: {source_trace_id}")

    return _run_replay_with_spans(
        store,
        detail.trace.agent_name,
        detail.trace.input_summary,
        detail.spans,
        agent_fn,
        parent_trace_id=source_trace_id,
        mode=mode,
        allow_live_fallback=allow_live_fallback,
        fork_from_span_id=fork_from_span_id,
        span_overrides=span_overrides,
        chaos_rules=chaos_rules,
        version_tag=version_tag,
        tags=tags,
        seed=seed,
    )


def replay_cassette(
    cassette_source: Cassette | dict[str, Any] | str | Path,
    agent_fn: Callable[[], Any],
    *,
    store: TraceStore | None = None,
    mode: ReplayMode = "strict_hash",
    allow_live_fallback: bool = False,
    fork_from_span_id: str | None = None,
    span_overrides: dict[str, Any] | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    version_tag: str = "cassette-replay",
    tags: list[str] | None = None,
    seed: int = 42,
) -> tuple[Trace, Any]:
    """Replay `agent_fn` directly against a committed JSON cassette file (S5 fix)."""
    import tempfile

    cassette, spans = TraceStore.load_cassette_spans(cassette_source)
    owns_store = store is None
    if store is None:
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        active_store = TraceStore(tmp.name)
    else:
        active_store = store
    try:
        return _run_replay_with_spans(
            active_store,
            cassette.agent_name,
            f"Cassette {cassette.name}",
            spans,
            agent_fn,
            parent_trace_id=None,
            mode=mode,
            allow_live_fallback=allow_live_fallback,
            fork_from_span_id=fork_from_span_id,
            span_overrides=span_overrides,
            chaos_rules=chaos_rules if chaos_rules is not None else cassette.chaos_rules,
            version_tag=version_tag,
            tags=list(dict.fromkeys([*(tags or []), "cassette"])),
            metadata={"cassette_id": cassette.id, "cassette_name": cassette.name},
            seed=seed,
        )
    finally:
        if owns_store:
            _cleanup_temp_store(active_store)


async def areplay_cassette(
    cassette_source: Cassette | dict[str, Any] | str | Path,
    agent_fn: Callable[[], Any],
    *,
    store: TraceStore | None = None,
    mode: ReplayMode = "strict_hash",
    allow_live_fallback: bool = False,
    fork_from_span_id: str | None = None,
    span_overrides: dict[str, Any] | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    version_tag: str = "cassette-replay",
    tags: list[str] | None = None,
    seed: int = 42,
) -> tuple[Trace, Any]:
    """Async counterpart to `replay_cassette()` for coroutine agents (S5 + C7 fix)."""
    import tempfile

    cassette, spans = TraceStore.load_cassette_spans(cassette_source)
    owns_store = store is None
    if store is None:
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        active_store = TraceStore(tmp.name)
    else:
        active_store = store
    try:
        fork_seq: int | None = None
        if fork_from_span_id:
            match = next((s for s in spans if s.id == fork_from_span_id), None)
            if not match:
                raise KeyError(f"Span {fork_from_span_id} not found in cassette {cassette.name}")
            fork_seq = match.seq
        effective_chaos = chaos_rules if chaos_rules is not None else cassette.chaos_rules
        injector = ChaosInjector(effective_chaos, seed=seed) if effective_chaos else None
        replay_ctx = ReplayContext(
            fixtures=spans,
            mode=mode,
            allow_live_fallback=allow_live_fallback,
            fork_from_seq=fork_seq,
            fork_from_span_id=fork_from_span_id,
            span_overrides=span_overrides or {},
            chaos=injector,
        )
        run_tags = list(dict.fromkeys([*(tags or []), "cassette", "replay" if not fork_from_span_id else "fork"]))
        if injector:
            run_tags.append("chaos")
        with trace_run(
            agent_name=cassette.agent_name,
            store=active_store,
            input_summary=f"Cassette {cassette.name}",
            version_tag=version_tag,
            tags=run_tags,
            metadata={"cassette_id": cassette.id, "cassette_name": cassette.name, "mode": mode},
            fork_from_span_id=fork_from_span_id,
            replay=replay_ctx,
            chaos=injector,
        ) as tr:
            res = _reject_generator_result(agent_fn())
            result = _reject_generator_result(await res if inspect.isawaitable(res) else res)
            tr.final_output = scrub_data(result)
        saved = active_store.get_trace(tr.id)
        assert saved is not None
        return saved, result
    finally:
        if owns_store:
            _cleanup_temp_store(active_store)


def fork_trace_snapshot(
    store: TraceStore,
    source_trace_id: str,
    *,
    fork_from_span_id: str | None = None,
    span_overrides: dict[str, Any] | None = None,
    chaos_rules: list[ChaosRule] | None = None,
    version_tag: str = "fork",
    note: str = "",
    seed: int = 42,
) -> TraceDetail:
    """Create a forked snapshot **preview** directly from a recorded trace (no agent code executed).

    Because the agent callable is not re-run, downstream error/retry behavior cannot be verified here;
    use `replay_trace(...)` or `agentreplay run --target module:fn --chaos rules.yaml` to test real code.
    """
    detail = store.get_trace_detail(source_trace_id)
    if not detail:
        raise KeyError(f"Trace not found: {source_trace_id}")

    overrides = span_overrides or {}
    injector = ChaosInjector(chaos_rules or [], seed=seed) if chaos_rules else None

    fork_seq: int | None = None
    if fork_from_span_id:
        target = next((s for s in detail.spans if s.id == fork_from_span_id), None)
        if not target:
            raise KeyError(f"Span {fork_from_span_id} not found in trace {source_trace_id}")
        fork_seq = target.seq

    tags = ["fork"]
    if chaos_rules:
        tags.append("chaos")

    new_trace = Trace(
        agent_name=detail.trace.agent_name,
        version_tag=version_tag,
        parent_trace_id=source_trace_id,
        fork_from_span_id=fork_from_span_id,
        input_summary=detail.trace.input_summary,
        tags=tags,
        metadata={"forked_from": source_trace_id, "snapshot": True, "note": note},
    )
    store.save_trace(new_trace)

    id_map: dict[str, str] = {}
    new_spans: list[Span] = []
    upstream_error: str | None = None
    final_output: Any = detail.trace.final_output
    trace_status = "ok"

    for src in detail.spans:
        is_upstream = fork_seq is not None and src.seq < fork_seq
        has_override = src.id in overrides or src.name in overrides
        out_val = copy.deepcopy(overrides.get(src.id, overrides.get(src.name, src.output_data)))
        err_val = src.error
        chaos_applied: list[str] = []
        extra_latency = 0.0
        replayed_from: str | None = src.id if is_upstream or not has_override else "override"

        if upstream_error and not is_upstream:
            err_val = f"Skipped due to upstream fault: {upstream_error}"
            out_val = None
            replayed_from = None
            trace_status = "error"
        elif injector and not is_upstream:
            c_out = injector.apply(src.name, src.span_type, out_val)
            if c_out.faults_applied:
                chaos_applied = c_out.faults_applied
                replayed_from = None
                extra_latency = c_out.extra_latency_ms
            if c_out.raise_error:
                err_val = c_out.raise_error
                out_val = None
                upstream_error = err_val
                trace_status = "error"
            elif c_out.has_override:
                out_val = c_out.override_output

        if src.parent_span_id and src.parent_span_id in id_map:
            new_parent = id_map[src.parent_span_id]
        else:
            new_parent = None

        sp = Span(
            trace_id=new_trace.id,
            parent_span_id=new_parent,
            seq=src.seq,
            span_type=src.span_type,
            name=src.name,
            args_hash=src.args_hash,
            input_data=copy.deepcopy(src.input_data),
            output_data=scrub_data(out_val) if out_val is not None else None,
            error=err_val,
            status="error" if err_val else "ok",
            latency_ms=round(src.latency_ms + extra_latency, 2) if not (is_upstream and not has_override) else 0.4,
            tokens_in=0 if (is_upstream and not has_override) else src.tokens_in,
            tokens_out=0 if (is_upstream and not has_override) else src.tokens_out,
            model=src.model,
            replayed_from_span_id=replayed_from,
            chaos_applied=chaos_applied,
            metadata={
                **copy.deepcopy(src.metadata),
                **({"snapshot_override": True} if has_override else {}),
            },
            ended_at=utc_now(),
        )
        id_map[src.id] = sp.id
        store.save_span(sp)
        new_spans.append(sp)
        if has_override and src.span_type in ("agent", "llm") and err_val is None:
            final_output = sp.output_data

    if upstream_error:
        final_output = {
            "status": "aborted",
            "preview_only": True,
            "reason": upstream_error,
        }
    else:
        applied_faults = sorted({f for s in new_spans for f in s.chaos_applied})
        if applied_faults:
            final_output = {
                "preview_only": True,
                "note": (
                    f"Snapshot preview applied chaos fault(s) {applied_faults}. "
                    "Agent code was not re-executed, so downstream handling is unverified."
                ),
                "sample_output": final_output,
            }
            if any(s.status == "error" for s in new_spans):
                trace_status = "error"

    saved = store.finalize_trace_rollups(new_trace.id, trace_status, final_output, utc_now())
    assert saved is not None
    return TraceDetail(trace=saved, spans=new_spans)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, default=str)


def diff_traces(store: TraceStore, baseline_trace_id: str, candidate_trace_id: str) -> TraceDiff:
    """Compare two execution DAGs via sequence edit distance, span output diffs, and deltas."""
    base = store.get_trace_detail(baseline_trace_id)
    cand = store.get_trace_detail(candidate_trace_id)
    if not base:
        raise KeyError(f"Baseline trace not found: {baseline_trace_id}")
    if not cand:
        raise KeyError(f"Candidate trace not found: {candidate_trace_id}")

    base_seq = [f"{s.span_type}:{s.name}" for s in base.spans]
    cand_seq = [f"{s.span_type}:{s.name}" for s in cand.spans]
    edit_dist = levenshtein_distance(base_seq, cand_seq)
    max_len = max(len(base_seq), len(cand_seq), 1)
    similarity = round(max(0.0, 1.0 - (edit_dist / max_len)), 4)

    # Align spans greedily by (name, occurrence) while preserving order.
    base_buckets: dict[str, list[Span]] = {}
    for s in base.spans:
        base_buckets.setdefault(s.name, []).append(s)

    cand_buckets: dict[str, list[Span]] = {}
    for s in cand.spans:
        cand_buckets.setdefault(s.name, []).append(s)

    all_names = list(dict.fromkeys([*(s.name for s in base.spans), *(s.name for s in cand.spans)]))
    items: list[SpanDiffItem] = []
    added: list[str] = []
    removed: list[str] = []
    modified: list[str] = []
    chaos_names: list[str] = []

    for name in all_names:
        bs = base_buckets.get(name, [])
        cs = cand_buckets.get(name, [])
        count = max(len(bs), len(cs))
        for i in range(count):
            b = bs[i] if i < len(bs) else None
            c = cs[i] if i < len(cs) else None
            if b is None and c is not None:
                added.append(name)
                if c.chaos_applied:
                    chaos_names.append(name)
                items.append(
                    SpanDiffItem(
                        change="chaos" if c.chaos_applied else "added",
                        name=name,
                        span_type=c.span_type,
                        candidate_span_id=c.id,
                        candidate_output=c.output_data,
                        candidate_error=c.error,
                        latency_delta_ms=c.latency_ms,
                        token_delta=c.tokens_in + c.tokens_out,
                        notes=[f"Added span ({', '.join(c.chaos_applied)})" if c.chaos_applied else "Added in candidate"],
                    )
                )
            elif c is None and b is not None:
                removed.append(name)
                items.append(
                    SpanDiffItem(
                        change="removed",
                        name=name,
                        span_type=b.span_type,
                        baseline_span_id=b.id,
                        baseline_output=b.output_data,
                        baseline_error=b.error,
                        latency_delta_ms=-b.latency_ms,
                        token_delta=-(b.tokens_in + b.tokens_out),
                        notes=["Missing in candidate"],
                    )
                )
            elif b is not None and c is not None:
                out_changed = _canonical_json(b.output_data) != _canonical_json(c.output_data)
                err_changed = (b.error or "") != (c.error or "")
                notes: list[str] = []
                if c.chaos_applied:
                    change = "chaos"
                    chaos_names.append(name)
                    notes.append(f"Chaos: {', '.join(c.chaos_applied)}")
                elif out_changed or err_changed:
                    change = "modified"
                    modified.append(name)
                    if err_changed:
                        notes.append("Error state changed")
                    if out_changed:
                        notes.append("Output payload changed")
                elif c.replayed_from_span_id:
                    change = "replayed"
                    notes.append("Replayed from cassette (0 live calls)")
                else:
                    change = "unchanged"
                items.append(
                    SpanDiffItem(
                        change=change,  # type: ignore[arg-type]
                        name=name,
                        span_type=c.span_type,
                        baseline_span_id=b.id,
                        candidate_span_id=c.id,
                        baseline_output=b.output_data,
                        candidate_output=c.output_data,
                        baseline_error=b.error,
                        candidate_error=c.error,
                        latency_delta_ms=round(c.latency_ms - b.latency_ms, 2),
                        token_delta=(c.tokens_in + c.tokens_out) - (b.tokens_in + b.tokens_out),
                        notes=notes,
                    )
                )

    replayed_count = sum(1 for s in cand.spans if s.replayed_from_span_id and s.replayed_from_span_id != "override")
    live_count = len(cand.spans) - replayed_count
    base_tokens = base.trace.total_tokens_in + base.trace.total_tokens_out
    cand_tokens = cand.trace.total_tokens_in + cand.trace.total_tokens_out

    return TraceDiff(
        baseline_trace_id=baseline_trace_id,
        candidate_trace_id=candidate_trace_id,
        dag_edit_distance=edit_dist,
        similarity_score=similarity,
        baseline_sequence=base_seq,
        candidate_sequence=cand_seq,
        added_spans=list(dict.fromkeys(added)),
        removed_spans=list(dict.fromkeys(removed)),
        modified_spans=list(dict.fromkeys(modified)),
        chaos_spans=list(dict.fromkeys(chaos_names)),
        replayed_span_count=replayed_count,
        live_span_count=live_count,
        token_delta=cand_tokens - base_tokens,
        latency_delta_ms=round(cand.trace.total_latency_ms - base.trace.total_latency_ms, 2),
        output_changed=_canonical_json(base.trace.final_output) != _canonical_json(cand.trace.final_output),
        items=items,
    )
