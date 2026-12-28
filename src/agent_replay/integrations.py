"""SDK adapters for Gemini (`google-genai`), OpenAI (`openai`), and `httpx`."""
from __future__ import annotations

import base64
import inspect
import json
import time
from types import SimpleNamespace
from typing import Any

import httpx

from .chaos import ChaosInjectedError
from .exceptions import UnreplayableValueError
from .models import Span, utc_now
from .scrubber import canonical_hash, scrub_data, scrub_text, scrub_with_flag
from .serde import encode_exception, reconstruct_exception
from .tracer import _current_call_path, _current_span_id, get_active_run


def _safe_resp_text(resp: Any) -> str | None:
    try:
        return getattr(resp, "text", None)
    except ValueError:
        return None


def _apply_chaos_or_save(
    run: Any,
    sp: Span,
    out_payload: dict[str, Any],
    t0: float,
    *,
    is_replay: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Apply chaos rules if configured, scrub & persist span. Returns `(final_payload, chaos_mutated)`."""
    mutated = False
    if run.chaos:
        c_out = run.chaos.apply(sp.name, sp.span_type, out_payload)
        sp.chaos_applied = list(c_out.faults_applied)
        if c_out.raise_error:
            if run.replay is not None:
                run.replay.mark_fork_reached()
            sp.error = scrub_text(c_out.raise_error)
            sp.status = "error"
            sp.latency_ms = round(c_out.extra_latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
            if "end_offset_ns" not in sp.metadata:
                sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
            sp.ended_at = utc_now()
            run.store.save_span(sp)
            raise ChaosInjectedError(c_out.raise_error)
        if c_out.has_override:
            mutated = True
            if run.replay is not None:
                run.replay.mark_fork_reached()
            if isinstance(c_out.override_output, dict):
                out_payload = c_out.override_output
    clean_out, did_redact = scrub_with_flag(out_payload)
    if did_redact and not is_replay:
        sp.metadata["redacted_output"] = True
    sp.output_data = clean_out
    sp.status = "ok"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if "end_offset_ns" not in sp.metadata:
        sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
    sp.ended_at = utc_now()
    # Save directly on this span (do NOT call record_llm_usage onto parent span to avoid double-counting).
    run.store.save_span(sp)
    return out_payload, mutated


def _record_adapter_error(run: Any, sp: Span, exc: BaseException, t0: float) -> None:
    sp.metadata["recorded_exception"] = encode_exception(exc)
    if "end_offset_ns" not in sp.metadata:
        sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
    sp.error = scrub_text(f"{type(exc).__name__}: {exc}")
    sp.status = "error"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.ended_at = utc_now()
    run.store.save_span(sp)


def _lookup_adapter_override(run: Any, span_name: str, replayed: Span | None) -> Any:
    if run.replay is None or not run.replay.span_overrides:
        return None
    ov = run.replay.span_overrides
    if replayed is not None and replayed.id in ov:
        return ov[replayed.id]
    return ov.get(span_name)


def _finish_adapter_override(
    run: Any,
    sp: Span,
    replayed: Span | None,
    override_val: Any,
    t0: float,
    default_payload: dict[str, Any],
) -> dict[str, Any]:
    sp.replayed_from_span_id = replayed.id if replayed is not None else "override"
    if replayed is not None:
        for tk in ("start_offset_ns", "end_offset_ns"):
            if tk in replayed.metadata:
                sp.metadata[tk] = replayed.metadata[tk]
        if isinstance(replayed.metadata.get("end_offset_ns"), (int, float)):
            run.note_replayed_end_ns(replayed.metadata["end_offset_ns"])
    out, _ = _apply_chaos_or_save(run, sp, default_payload, t0)
    return out


def _preserve_replay_offsets(run: Any, sp: Span, replayed: Span) -> None:
    for tk in ("start_offset_ns", "end_offset_ns"):
        if tk in replayed.metadata:
            sp.metadata[tk] = replayed.metadata[tk]
    if isinstance(replayed.metadata.get("end_offset_ns"), (int, float)):
        run.note_replayed_end_ns(replayed.metadata["end_offset_ns"])


def _begin_llm_span(
    run: Any,
    span_name: str,
    model: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> tuple[Span, str, Span | None, float]:
    # Hash ALL raw args/kwargs before scrubbing so temperature/system config/tools always affect identity.
    raw_input = {"args": list(args), "kwargs": dict(kwargs)}
    args_hash = canonical_hash(span_name, raw_input, strict_objects=True)
    clean_input = scrub_data(raw_input)
    seq = run.next_seq()
    parent_id = _current_span_id.get()
    parent_path = _current_call_path.get()
    call_path = run.next_call_path(parent_path, span_name)

    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=seq,
        span_type="llm",
        name=span_name,
        args_hash=args_hash,
        input_data=clean_input,
        model=model,
        metadata={"call_path": call_path},
    )
    match_mode = "live"
    replayed: Span | None = None
    if run.replay is not None:
        match_mode, replayed = run.replay.resolve(seq, span_name, args_hash, "llm", call_path=call_path)
        if match_mode == "fallback":
            sp.metadata["replay_fallback"] = True
    sp.metadata["start_offset_ns"] = run.start_offset_ns_for(sp.id, replayed, match_mode)  # type: ignore[arg-type]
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
    return sp, match_mode, replayed, time.perf_counter()


def _finish_replay_error_if_any(run: Any, sp: Span, replayed: Span, t0: float) -> None:
    if not replayed.error:
        return
    sp.replayed_from_span_id = replayed.id
    sp.tokens_in = replayed.tokens_in
    sp.tokens_out = replayed.tokens_out
    sp.model = replayed.model or sp.model
    sp.chaos_applied = list(replayed.chaos_applied)
    _preserve_replay_offsets(run, sp, replayed)
    if "recorded_exception" in replayed.metadata:
        sp.metadata["recorded_exception"] = replayed.metadata["recorded_exception"]
    sp.error = replayed.error
    sp.status = "error"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if "end_offset_ns" not in sp.metadata:
        sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    if replayed.chaos_applied:
        raise ChaosInjectedError(replayed.error)
    raise reconstruct_exception(replayed.metadata, replayed.error)


def _check_redacted_replay(run: Any, sp: Span, replayed: Span) -> None:
    if replayed.metadata.get("redacted_output"):
        msg = (
            f"Cannot faithfully replay span '{sp.name}': recorded response contained "
            "redacted secret fields/values."
        )
        if run.replay is not None:
            run.replay.record_error(msg)
        raise UnreplayableValueError(msg)


def _serialize_gemini_gen_response(resp: Any) -> dict[str, Any]:
    fcs_out: list[dict[str, Any]] = []
    for fc in getattr(resp, "function_calls", None) or []:
        raw_args = getattr(fc, "args", None)
        fcs_out.append(
            {
                "id": getattr(fc, "id", None),
                "name": getattr(fc, "name", None),
                "args": dict(raw_args) if isinstance(raw_args, dict) else raw_args,
            }
        )
    cands_out: list[dict[str, Any]] = []
    for cand in getattr(resp, "candidates", None) or []:
        content = getattr(cand, "content", None)
        parts_out: list[dict[str, Any]] = []
        for part in getattr(content, "parts", None) or []:
            p_fc = getattr(part, "function_call", None)
            parts_out.append(
                {
                    "text": getattr(part, "text", None),
                    "function_call": (
                        {
                            "id": getattr(p_fc, "id", None),
                            "name": getattr(p_fc, "name", None),
                            "args": dict(getattr(p_fc, "args", {}) or {}) if isinstance(getattr(p_fc, "args", None), dict) else getattr(p_fc, "args", None),
                        }
                        if p_fc is not None
                        else None
                    ),
                }
            )
        cands_out.append(
            {
                "finish_reason": getattr(cand, "finish_reason", None),
                "content": {"role": getattr(content, "role", "model"), "parts": parts_out} if content is not None else None,
            }
        )
    payload: dict[str, Any] = {"text": _safe_resp_text(resp)}
    if fcs_out:
        payload["function_calls"] = fcs_out
    if cands_out:
        payload["candidates"] = cands_out
    return payload


def _reconstruct_gemini_gen_response(data: dict[str, Any], tokens_in: int, tokens_out: int) -> Any:
    fcs = [
        SimpleNamespace(id=fc.get("id"), name=fc.get("name"), args=fc.get("args"))
        for fc in (data.get("function_calls") or [])
    ] or None
    cands = None
    if data.get("candidates"):
        cands = []
        for c in data["candidates"]:
            cont = c.get("content")
            parts = None
            if isinstance(cont, dict):
                parts = [
                    SimpleNamespace(
                        text=p.get("text"),
                        function_call=(
                            SimpleNamespace(
                                id=p["function_call"].get("id"),
                                name=p["function_call"].get("name"),
                                args=p["function_call"].get("args"),
                            )
                            if isinstance(p.get("function_call"), dict)
                            else None
                        ),
                    )
                    for p in (cont.get("parts") or [])
                ]
            cands.append(
                SimpleNamespace(
                    finish_reason=c.get("finish_reason"),
                    content=SimpleNamespace(role=cont.get("role", "model"), parts=parts) if isinstance(cont, dict) else None,
                )
            )
    return SimpleNamespace(
        text=data.get("text", ""),
        function_calls=fcs,
        candidates=cands,
        usage_metadata=SimpleNamespace(
            prompt_token_count=tokens_in,
            candidates_token_count=tokens_out,
        ),
    )


def _serialize_openai_response(resp: Any) -> dict[str, Any]:
    choices_out: list[dict[str, Any]] = []
    for idx, ch in enumerate(getattr(resp, "choices", None) or []):
        msg = getattr(ch, "message", None)
        tool_calls_out: list[dict[str, Any]] = []
        for tc in getattr(msg, "tool_calls", None) or []:
            fn = getattr(tc, "function", None)
            tool_calls_out.append(
                {
                    "id": getattr(tc, "id", None),
                    "type": getattr(tc, "type", "function"),
                    "function": {
                        "name": getattr(fn, "name", None) if fn is not None else None,
                        "arguments": getattr(fn, "arguments", None) if fn is not None else None,
                    },
                }
            )
        func_call = getattr(msg, "function_call", None)
        func_call_out = (
            {"name": getattr(func_call, "name", None), "arguments": getattr(func_call, "arguments", None)}
            if func_call is not None
            else None
        )
        choices_out.append(
            {
                "index": getattr(ch, "index", idx),
                "finish_reason": getattr(ch, "finish_reason", None),
                "message": {
                    "role": getattr(msg, "role", "assistant"),
                    "content": getattr(msg, "content", None),
                    "refusal": getattr(msg, "refusal", None),
                    "tool_calls": tool_calls_out or None,
                    "function_call": func_call_out,
                },
            }
        )
    usage = getattr(resp, "usage", None)
    tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0) if usage is not None else 0
    tokens_out = int(getattr(usage, "completion_tokens", 0) or 0) if usage is not None else 0
    return {
        "id": getattr(resp, "id", None),
        "model": getattr(resp, "model", None),
        "choices": choices_out,
        "content": choices_out[0]["message"]["content"] if choices_out else None,
        "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out},
    }


def _reconstruct_openai_response(data: dict[str, Any], tokens_in: int, tokens_out: int) -> Any:
    raw_choices = data.get("choices")
    choices_ns: list[SimpleNamespace] = []
    if isinstance(raw_choices, list) and raw_choices:
        for ch in raw_choices:
            m = ch.get("message") or {}
            tcs = m.get("tool_calls")
            tc_ns = (
                [
                    SimpleNamespace(
                        id=tc.get("id"),
                        type=tc.get("type", "function"),
                        function=SimpleNamespace(
                            name=(tc.get("function") or {}).get("name"),
                            arguments=(tc.get("function") or {}).get("arguments"),
                        ),
                    )
                    for tc in tcs
                ]
                if tcs
                else None
            )
            fc = m.get("function_call")
            fc_ns = (
                SimpleNamespace(name=fc.get("name"), arguments=fc.get("arguments"))
                if isinstance(fc, dict)
                else None
            )
            choices_ns.append(
                SimpleNamespace(
                    index=ch.get("index", 0),
                    finish_reason=ch.get("finish_reason"),
                    message=SimpleNamespace(
                        role=m.get("role", "assistant"),
                        content=m.get("content"),
                        refusal=m.get("refusal"),
                        tool_calls=tc_ns,
                        function_call=fc_ns,
                    ),
                )
            )
    else:
        choices_ns.append(
            SimpleNamespace(
                index=0,
                finish_reason="stop",
                message=SimpleNamespace(
                    role="assistant",
                    content=data.get("content", ""),
                    refusal=None,
                    tool_calls=None,
                    function_call=None,
                ),
            )
        )
    return SimpleNamespace(
        id=data.get("id"),
        model=data.get("model"),
        choices=choices_ns,
        usage=SimpleNamespace(prompt_tokens=tokens_in, completion_tokens=tokens_out),
    )


def _extract_gemini_interaction_usage(resp: Any) -> tuple[int, int]:
    usage = getattr(resp, "usage", None) or {}
    if isinstance(usage, dict):
        return (
            int(usage.get("input_tokens") or usage.get("total_input_tokens") or 0),
            int(usage.get("output_tokens") or usage.get("total_output_tokens") or 0),
        )
    return (
        int(getattr(usage, "total_input_tokens", 0) or 0),
        int(getattr(usage, "total_output_tokens", 0) or 0),
    )


class _InteractionsProxy:
    def __init__(self, real_interactions: Any, *, force_async: bool = False) -> None:
        self._real = real_interactions
        self._force_async = force_async

    def _build_replay(self, run: Any, sp: Span, replayed: Span, t0: float) -> Any:
        _finish_replay_error_if_any(run, sp, replayed, t0)
        _check_redacted_replay(run, sp, replayed)
        _preserve_replay_offsets(run, sp, replayed)
        sp.replayed_from_span_id = replayed.id
        sp.tokens_in = replayed.tokens_in
        sp.tokens_out = replayed.tokens_out
        data = replayed.output_data if isinstance(replayed.output_data, dict) else {"output_text": str(replayed.output_data or "")}
        out, _ = _apply_chaos_or_save(run, sp, data, t0, is_replay=True)
        return SimpleNamespace(
            output_text=out.get("output_text", ""),
            usage={"input_tokens": sp.tokens_in, "output_tokens": sp.tokens_out},
        )

    def _build_override(self, run: Any, sp: Span, replayed: Span | None, t0: float) -> Any:
        ov = _lookup_adapter_override(run, sp.name, replayed)
        payload = ov if isinstance(ov, dict) else {"output_text": str(ov if ov is not None else "")}
        out = _finish_adapter_override(run, sp, replayed, ov, t0, payload)
        if not isinstance(ov, dict) and ov is not None and hasattr(ov, "output_text"):
            return ov
        return SimpleNamespace(
            output_text=out.get("output_text", ""),
            usage={"input_tokens": sp.tokens_in, "output_tokens": sp.tokens_out},
        )

    def create(self, *args: Any, **kwargs: Any) -> Any:
        if self._force_async or inspect.iscoroutinefunction(self._real.create):
            return self._create_async(*args, **kwargs)
        run = get_active_run()
        if not run:
            return self._real.create(*args, **kwargs)
        model = str(kwargs.get("model") or "gemini")
        sp, match_mode, replayed, t0 = _begin_llm_span(run, "gemini.interactions.create", model, args, kwargs)
        if match_mode == "override":
            return self._build_override(run, sp, replayed, t0)
        if match_mode == "replay" and replayed is not None:
            return self._build_replay(run, sp, replayed, t0)
        try:
            resp = self._real.create(*args, **kwargs)
            if inspect.isawaitable(resp):
                return self._finish_awaitable(run, sp, t0, resp)
            sp.tokens_in, sp.tokens_out = _extract_gemini_interaction_usage(resp)
            out, mutated = _apply_chaos_or_save(run, sp, {"output_text": getattr(resp, "output_text", None)}, t0)
            if mutated:
                return SimpleNamespace(output_text=out.get("output_text", ""), usage={"input_tokens": sp.tokens_in, "output_tokens": sp.tokens_out})
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _create_async(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return await self._real.create(*args, **kwargs)
        model = str(kwargs.get("model") or "gemini")
        sp, match_mode, replayed, t0 = _begin_llm_span(run, "gemini.interactions.create", model, args, kwargs)
        if match_mode == "override":
            return self._build_override(run, sp, replayed, t0)
        if match_mode == "replay" and replayed is not None:
            return self._build_replay(run, sp, replayed, t0)
        try:
            resp = await self._real.create(*args, **kwargs)
            sp.tokens_in, sp.tokens_out = _extract_gemini_interaction_usage(resp)
            out, mutated = _apply_chaos_or_save(run, sp, {"output_text": getattr(resp, "output_text", None)}, t0)
            if mutated:
                return SimpleNamespace(output_text=out.get("output_text", ""), usage={"input_tokens": sp.tokens_in, "output_tokens": sp.tokens_out})
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _finish_awaitable(self, run: Any, sp: Span, t0: float, awaitable: Any) -> Any:
        try:
            resp = await awaitable
            sp.tokens_in, sp.tokens_out = _extract_gemini_interaction_usage(resp)
            out, mutated = _apply_chaos_or_save(run, sp, {"output_text": getattr(resp, "output_text", None)}, t0)
            if mutated:
                return SimpleNamespace(output_text=out.get("output_text", ""), usage={"input_tokens": sp.tokens_in, "output_tokens": sp.tokens_out})
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


class _GeminiModelsProxy:
    def __init__(self, real_models: Any, *, force_async: bool = False) -> None:
        self._real = real_models
        self._force_async = force_async

    def _build_replay(self, run: Any, sp: Span, replayed: Span, t0: float) -> Any:
        _finish_replay_error_if_any(run, sp, replayed, t0)
        _check_redacted_replay(run, sp, replayed)
        _preserve_replay_offsets(run, sp, replayed)
        sp.replayed_from_span_id = replayed.id
        sp.tokens_in = replayed.tokens_in
        sp.tokens_out = replayed.tokens_out
        data = replayed.output_data if isinstance(replayed.output_data, dict) else {"text": str(replayed.output_data or "")}
        out, _ = _apply_chaos_or_save(run, sp, data, t0, is_replay=True)
        return _reconstruct_gemini_gen_response(out, sp.tokens_in, sp.tokens_out)

    def _build_override(self, run: Any, sp: Span, replayed: Span | None, t0: float) -> Any:
        ov = _lookup_adapter_override(run, sp.name, replayed)
        payload = ov if isinstance(ov, dict) else {"text": str(ov if ov is not None else "")}
        out = _finish_adapter_override(run, sp, replayed, ov, t0, payload)
        if not isinstance(ov, dict) and ov is not None and hasattr(ov, "text"):
            return ov
        return _reconstruct_gemini_gen_response(out, sp.tokens_in, sp.tokens_out)

    def generate_content(self, *args: Any, **kwargs: Any) -> Any:
        if self._force_async or inspect.iscoroutinefunction(self._real.generate_content):
            return self._generate_async(*args, **kwargs)
        run = get_active_run()
        if not run:
            return self._real.generate_content(*args, **kwargs)
        model = str(kwargs.get("model") or "gemini")
        sp, match_mode, replayed, t0 = _begin_llm_span(run, "gemini.models.generate_content", model, args, kwargs)
        if match_mode == "override":
            return self._build_override(run, sp, replayed, t0)
        if match_mode == "replay" and replayed is not None:
            return self._build_replay(run, sp, replayed, t0)
        try:
            resp = self._real.generate_content(*args, **kwargs)
            if inspect.isawaitable(resp):
                return self._finish_awaitable(run, sp, t0, resp)
            um = getattr(resp, "usage_metadata", None)
            if um is not None:
                sp.tokens_in = int(getattr(um, "prompt_token_count", 0) or 0)
                sp.tokens_out = int(getattr(um, "candidates_token_count", 0) or 0)
            payload = _serialize_gemini_gen_response(resp)
            out, mutated = _apply_chaos_or_save(run, sp, payload, t0)
            return _reconstruct_gemini_gen_response(out, sp.tokens_in, sp.tokens_out) if mutated else resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _generate_async(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return await self._real.generate_content(*args, **kwargs)
        model = str(kwargs.get("model") or "gemini")
        sp, match_mode, replayed, t0 = _begin_llm_span(run, "gemini.models.generate_content", model, args, kwargs)
        if match_mode == "override":
            return self._build_override(run, sp, replayed, t0)
        if match_mode == "replay" and replayed is not None:
            return self._build_replay(run, sp, replayed, t0)
        try:
            resp = await self._real.generate_content(*args, **kwargs)
            um = getattr(resp, "usage_metadata", None)
            if um is not None:
                sp.tokens_in = int(getattr(um, "prompt_token_count", 0) or 0)
                sp.tokens_out = int(getattr(um, "candidates_token_count", 0) or 0)
            payload = _serialize_gemini_gen_response(resp)
            out, mutated = _apply_chaos_or_save(run, sp, payload, t0)
            return _reconstruct_gemini_gen_response(out, sp.tokens_in, sp.tokens_out) if mutated else resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _finish_awaitable(self, run: Any, sp: Span, t0: float, awaitable: Any) -> Any:
        try:
            resp = await awaitable
            um = getattr(resp, "usage_metadata", None)
            if um is not None:
                sp.tokens_in = int(getattr(um, "prompt_token_count", 0) or 0)
                sp.tokens_out = int(getattr(um, "candidates_token_count", 0) or 0)
            payload = _serialize_gemini_gen_response(resp)
            out, mutated = _apply_chaos_or_save(run, sp, payload, t0)
            return _reconstruct_gemini_gen_response(out, sp.tokens_in, sp.tokens_out) if mutated else resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


class _GeminiAioProxy:
    """Wrap `google.genai.Client.aio` async namespace so strict replay intercepts `client.aio.*`."""

    def __init__(self, real_aio: Any) -> None:
        self._real = real_aio
        if hasattr(real_aio, "interactions"):
            self.interactions = _InteractionsProxy(real_aio.interactions, force_async=True)
        if hasattr(real_aio, "models"):
            self.models = _GeminiModelsProxy(real_aio.models, force_async=True)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


class WrappedGeminiClient:
    """Instrument `google.genai.Client` (`interactions`, `models`, and async `aio`)."""

    def __init__(self, client: Any) -> None:
        self._client = client
        if hasattr(client, "interactions"):
            self.interactions = _InteractionsProxy(client.interactions)
        if hasattr(client, "models"):
            self.models = _GeminiModelsProxy(client.models)
        if hasattr(client, "aio"):
            self.aio = _GeminiAioProxy(client.aio)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


class _OpenAIChatCompletionsProxy:
    def __init__(self, real_completions: Any) -> None:
        self._real = real_completions

    def _build_replay_result(self, run: Any, sp: Span, replayed: Span, t0: float) -> Any:
        _finish_replay_error_if_any(run, sp, replayed, t0)
        _check_redacted_replay(run, sp, replayed)
        _preserve_replay_offsets(run, sp, replayed)
        sp.replayed_from_span_id = replayed.id
        sp.tokens_in = replayed.tokens_in
        sp.tokens_out = replayed.tokens_out
        data = replayed.output_data if isinstance(replayed.output_data, dict) else {"content": str(replayed.output_data or "")}
        out, _ = _apply_chaos_or_save(run, sp, data, t0, is_replay=True)
        return _reconstruct_openai_response(out, sp.tokens_in, sp.tokens_out)

    def _build_override_result(self, run: Any, sp: Span, replayed: Span | None, t0: float) -> Any:
        ov = _lookup_adapter_override(run, sp.name, replayed)
        payload = ov if isinstance(ov, dict) else {"content": str(ov if ov is not None else "")}
        out = _finish_adapter_override(run, sp, replayed, ov, t0, payload)
        if not isinstance(ov, dict) and ov is not None and hasattr(ov, "choices"):
            return ov
        return _reconstruct_openai_response(out, sp.tokens_in, sp.tokens_out)

    def create(self, *args: Any, **kwargs: Any) -> Any:
        if inspect.iscoroutinefunction(self._real.create):
            return self._create_async(*args, **kwargs)
        run = get_active_run()
        if not run:
            return self._real.create(*args, **kwargs)
        model = str(kwargs.get("model") or "openai")
        sp, match_mode, replayed, t0 = _begin_llm_span(run, "openai.chat.completions.create", model, args, kwargs)
        if match_mode == "override":
            return self._build_override_result(run, sp, replayed, t0)
        if match_mode == "replay" and replayed is not None:
            return self._build_replay_result(run, sp, replayed, t0)
        try:
            resp = self._real.create(*args, **kwargs)
            if inspect.isawaitable(resp):
                return self._finish_awaitable(run, sp, t0, resp)
            payload = _serialize_openai_response(resp)
            sp.tokens_in = payload["usage"]["prompt_tokens"]
            sp.tokens_out = payload["usage"]["completion_tokens"]
            out, mutated = _apply_chaos_or_save(run, sp, payload, t0)
            return _reconstruct_openai_response(out, sp.tokens_in, sp.tokens_out) if mutated else resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _create_async(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return await self._real.create(*args, **kwargs)
        model = str(kwargs.get("model") or "openai")
        sp, match_mode, replayed, t0 = _begin_llm_span(run, "openai.chat.completions.create", model, args, kwargs)
        if match_mode == "override":
            return self._build_override_result(run, sp, replayed, t0)
        if match_mode == "replay" and replayed is not None:
            return self._build_replay_result(run, sp, replayed, t0)
        try:
            resp = await self._real.create(*args, **kwargs)
            payload = _serialize_openai_response(resp)
            sp.tokens_in = payload["usage"]["prompt_tokens"]
            sp.tokens_out = payload["usage"]["completion_tokens"]
            out, mutated = _apply_chaos_or_save(run, sp, payload, t0)
            return _reconstruct_openai_response(out, sp.tokens_in, sp.tokens_out) if mutated else resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _finish_awaitable(self, run: Any, sp: Span, t0: float, awaitable: Any) -> Any:
        try:
            resp = await awaitable
            payload = _serialize_openai_response(resp)
            sp.tokens_in = payload["usage"]["prompt_tokens"]
            sp.tokens_out = payload["usage"]["completion_tokens"]
            out, mutated = _apply_chaos_or_save(run, sp, payload, t0)
            return _reconstruct_openai_response(out, sp.tokens_in, sp.tokens_out) if mutated else resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise


class _OpenAIChatProxy:
    def __init__(self, real_chat: Any) -> None:
        self._real = real_chat
        self.completions = _OpenAIChatCompletionsProxy(real_chat.completions)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


class WrappedOpenAIClient:
    """Instrument `openai.OpenAI` and `openai.AsyncOpenAI` (`chat.completions.create`)."""

    def __init__(self, client: Any) -> None:
        self._client = client
        if hasattr(client, "chat"):
            self.chat = _OpenAIChatProxy(client.chat)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def wrap_gemini(client: Any) -> WrappedGeminiClient:
    return WrappedGeminiClient(client)


def wrap_openai(client: Any) -> WrappedOpenAIClient:
    return WrappedOpenAIClient(client)


def _prepare_httpx_span(run: Any, request: httpx.Request, body_bytes: bytes) -> tuple[Span, str, Span | None, float]:
    headers_dict = {k.lower(): v for k, v in request.headers.items()}
    span_name = f"http:{request.method} {request.url.path}"
    raw_input = {
        "method": request.method,
        "url": str(request.url),
        "headers": headers_dict,
        "body_b64": base64.b64encode(body_bytes).decode("ascii") if body_bytes else "",
    }
    args_hash = canonical_hash(span_name, raw_input)
    clean_input = scrub_data(
        {
            "method": request.method,
            "url": str(request.url),
            "headers": headers_dict,
            "body_preview": body_bytes.decode("utf-8", errors="replace")[:2000] if body_bytes else "",
        }
    )
    seq = run.next_seq()
    parent_id = _current_span_id.get()
    parent_path = _current_call_path.get()
    call_path = run.next_call_path(parent_path, span_name)
    sp = Span(
        trace_id=run.trace.id,
        parent_span_id=parent_id,
        seq=seq,
        span_type="tool",
        name=span_name,
        args_hash=args_hash,
        input_data=clean_input,
        metadata={"call_path": call_path},
    )
    match_mode = "live"
    replayed: Span | None = None
    if run.replay is not None:
        match_mode, replayed = run.replay.resolve(seq, span_name, args_hash, "tool", call_path=call_path)
        if match_mode == "fallback":
            sp.metadata["replay_fallback"] = True
    sp.metadata["start_offset_ns"] = run.start_offset_ns_for(sp.id, replayed, match_mode)  # type: ignore[arg-type]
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
    return sp, match_mode, replayed, time.perf_counter()


def _build_httpx_override_response(
    run: Any,
    sp: Span,
    replayed: Span | None,
    request: httpx.Request,
    t0: float,
) -> httpx.Response:
    ov = _lookup_adapter_override(run, sp.name, replayed)
    if isinstance(ov, httpx.Response):
        resp = ov
    elif isinstance(ov, dict):
        status_code = int(ov.get("status_code", 200))
        headers = ov.get("headers") or []
        if isinstance(ov.get("content_b64"), str):
            raw_content = base64.b64decode(ov["content_b64"].encode("ascii"))
        elif "content" in ov:
            c = ov["content"]
            raw_content = c if isinstance(c, bytes) else (c.encode("utf-8") if isinstance(c, str) else json.dumps(c).encode("utf-8"))
        else:
            raw_content = json.dumps(ov).encode("utf-8")
        resp = httpx.Response(status_code=status_code, headers=headers, content=raw_content, request=request)
    else:
        raw_content = ov if isinstance(ov, bytes) else (str(ov).encode("utf-8") if ov is not None else b"")
        resp = httpx.Response(status_code=200, content=raw_content, request=request)
    sp.replayed_from_span_id = replayed.id if replayed is not None else "override"
    if replayed is not None:
        _preserve_replay_offsets(run, sp, replayed)
    return _save_httpx_response(run, sp, resp, resp.content, t0)


def _reconstruct_httpx_response(run: Any, sp: Span, replayed: Span, request: httpx.Request, t0: float) -> httpx.Response:
    # Only re-raise if a transport exception or chaos fault was recorded — NEVER for normal HTTP 4xx/5xx!
    if replayed.metadata.get("recorded_exception") or replayed.chaos_applied:
        _finish_replay_error_if_any(run, sp, replayed, t0)
    _check_redacted_replay(run, sp, replayed)
    _preserve_replay_offsets(run, sp, replayed)
    data = dict(replayed.output_data) if isinstance(replayed.output_data, dict) else {}
    status_code = int(data.get("status_code", 200))
    raw_headers = data.get("headers_list") or data.get("headers") or []
    headers: httpx.Headers | list[tuple[str, str]]
    if isinstance(raw_headers, list):
        headers = [(str(k), str(v)) for k, v in raw_headers]
    elif isinstance(raw_headers, dict):
        headers = [(str(k), str(v)) for k, v in raw_headers.items()]
    else:
        headers = []
    content_b64 = data.get("content_b64")
    content = base64.b64decode(content_b64.encode("ascii")) if isinstance(content_b64, str) and content_b64 else b""

    if run.chaos:
        body_text = content.decode("utf-8", errors="replace")
        try:
            body_obj: Any = json.loads(body_text)
        except Exception:
            body_obj = body_text
        c_out = run.chaos.apply(sp.name, "tool", body_obj)
        sp.chaos_applied = list(c_out.faults_applied)
        if c_out.raise_error:
            if run.replay is not None:
                run.replay.mark_fork_reached()
            sp.error = scrub_text(c_out.raise_error)
            sp.status = "error"
            sp.latency_ms = round(c_out.extra_latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
            if "end_offset_ns" not in sp.metadata:
                sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
            sp.ended_at = utc_now()
            run.store.save_span(sp)
            raise ChaosInjectedError(c_out.raise_error)
        if c_out.has_override:
            if run.replay is not None:
                run.replay.mark_fork_reached()
            mutated_val = c_out.override_output
            content = mutated_val.encode("utf-8") if isinstance(mutated_val, str) else json.dumps(mutated_val).encode("utf-8")
            data["content_b64"] = base64.b64encode(content).decode("ascii") if not _response_body_contains_secret(content) else ""

    sp.replayed_from_span_id = replayed.id
    sp.output_data = data
    sp.status = "error" if status_code >= 400 else "ok"
    sp.error = f"HTTP {status_code}" if status_code >= 400 else None
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if "end_offset_ns" not in sp.metadata:
        sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    return httpx.Response(status_code=status_code, headers=headers, content=content, request=request)


def _response_body_contains_secret(content: bytes) -> bool:
    if not content:
        return False
    body_text = content.decode("utf-8", errors="replace")
    if scrub_with_flag(body_text)[1]:
        return True
    try:
        parsed = json.loads(body_text)
    except Exception:
        return False
    return scrub_with_flag(parsed)[1]


def _save_httpx_response(run: Any, sp: Span, response: httpx.Response, content: bytes, t0: float) -> httpx.Response:
    safe_headers = [
        (k, v)
        for k, v in response.headers.multi_items()
        if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
    ]
    cleaned_headers: list[list[str]] = []
    hdr_redacted = False
    for k, v in safe_headers:
        sv, did = scrub_with_flag({k: v})
        if did:
            hdr_redacted = True
        cleaned_headers.append([k, str(sv[k])])

    body_redacted = _response_body_contains_secret(content)
    if hdr_redacted or body_redacted:
        sp.metadata["redacted_output"] = True

    sp.status = "error" if response.status_code >= 400 else "ok"
    sp.error = f"HTTP {response.status_code}" if response.status_code >= 400 else None
    sp.output_data = {
        "status_code": response.status_code,
        "headers_list": cleaned_headers,
        "headers": {k: v for k, v in cleaned_headers},
        "content_b64": base64.b64encode(content).decode("ascii") if not body_redacted else "",
    }
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if "end_offset_ns" not in sp.metadata:
        sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    return response


def _check_httpx_pre_chaos(run: Any, sp: Span, t0: float) -> None:
    if not run.chaos:
        return
    matched = run.chaos.next_match(sp.name, "tool")
    for rule in matched:
        if rule.fault in ("http_500", "timeout"):
            if run.replay is not None:
                run.replay.mark_fork_reached()
            err_msg = rule.params.get("message", f"Chaos {rule.fault} on {sp.name}")
            ms = float(rule.params.get("timeout_ms", 1200)) if rule.fault == "timeout" else 0.0
            sp.chaos_applied = [rule.fault]
            sp.error = scrub_text(err_msg)
            sp.status = "error"
            sp.latency_ms = round(ms + (time.perf_counter() - t0) * 1000.0, 2)
            if "end_offset_ns" not in sp.metadata:
                sp.metadata["end_offset_ns"] = run.end_offset_ns_for(sp.id)
            sp.ended_at = utc_now()
            run.store.save_span(sp)
            raise ChaosInjectedError(err_msg)


_MAX_STREAM_CAPTURE_BYTES = 10 * 1024 * 1024


def _is_sse_response(response: httpx.Response) -> bool:
    ctype = response.headers.get("content-type", "").lower()
    return ctype.startswith("text/event-stream")


def _save_stream_response(
    run: Any,
    sp: Span,
    response: httpx.Response,
    buf: bytearray,
    t0: float,
    *,
    completed: bool,
    truncated: bool,
    compressed: bool,
) -> None:
    if compressed:
        sp.metadata["stream_compressed"] = True
        sp.metadata["unreplayable_type"] = "CompressedSSEStream"
        _save_httpx_response(run, sp, response, b"", t0)
        sp.status = "error"
        sp.error = "SSE stream used non-identity content-encoding; body not captured"
        run.store.save_span(sp)
        return
    if truncated:
        sp.metadata["stream_truncated"] = True
    if not completed:
        sp.metadata["stream_incomplete"] = True
    _save_httpx_response(run, sp, response, bytes(buf), t0)
    if truncated or not completed:
        sp.status = "error"
        sp.error = (
            "SSE stream exceeded 10MB capture limit"
            if truncated
            else "SSE stream closed before completion"
        )
        run.store.save_span(sp)


class _RecordingSyncStream(httpx.SyncByteStream):
    """Stream SSE bytes straight through while recording them safely for replay."""

    def __init__(self, inner: httpx.SyncByteStream, run: Any, sp: Span, response: httpx.Response, t0: float) -> None:
        self._inner = inner
        self._run = run
        self._sp = sp
        self._response = response
        self._t0 = t0
        self._buf = bytearray()
        self._saved = False
        self._completed = False
        self._truncated = False
        enc = response.headers.get("content-encoding", "").strip().lower()
        self._compressed = enc not in ("", "identity")

    def _finalize(self) -> None:
        if not self._saved:
            self._saved = True
            _save_stream_response(
                self._run,
                self._sp,
                self._response,
                self._buf,
                self._t0,
                completed=self._completed,
                truncated=self._truncated,
                compressed=self._compressed,
            )

    def __iter__(self):
        try:
            for chunk in self._inner:
                if not self._compressed:
                    rem = _MAX_STREAM_CAPTURE_BYTES - len(self._buf)
                    if rem <= 0:
                        self._truncated = True
                    elif len(chunk) > rem:
                        self._buf.extend(chunk[:rem])
                        self._truncated = True
                    else:
                        self._buf.extend(chunk)
                yield chunk
            self._completed = True
        except BaseException as exc:
            if not self._saved:
                self._saved = True
                if isinstance(exc, (GeneratorExit, KeyboardInterrupt)):
                    _save_stream_response(
                        self._run,
                        self._sp,
                        self._response,
                        self._buf,
                        self._t0,
                        completed=False,
                        truncated=self._truncated,
                        compressed=self._compressed,
                    )
                else:
                    _record_adapter_error(self._run, self._sp, exc, self._t0)
            raise
        finally:
            self._finalize()

    def close(self) -> None:
        try:
            self._inner.close()
        finally:
            self._finalize()


class _RecordingAsyncStream(httpx.AsyncByteStream):
    """Async SSE pass-through stream that records completion/truncation faithfully."""

    def __init__(self, inner: httpx.AsyncByteStream, run: Any, sp: Span, response: httpx.Response, t0: float) -> None:
        self._inner = inner
        self._run = run
        self._sp = sp
        self._response = response
        self._t0 = t0
        self._buf = bytearray()
        self._saved = False
        self._completed = False
        self._truncated = False
        enc = response.headers.get("content-encoding", "").strip().lower()
        self._compressed = enc not in ("", "identity")

    def _finalize(self) -> None:
        if not self._saved:
            self._saved = True
            _save_stream_response(
                self._run,
                self._sp,
                self._response,
                self._buf,
                self._t0,
                completed=self._completed,
                truncated=self._truncated,
                compressed=self._compressed,
            )

    async def __aiter__(self):
        try:
            async for chunk in self._inner:
                if not self._compressed:
                    rem = _MAX_STREAM_CAPTURE_BYTES - len(self._buf)
                    if rem <= 0:
                        self._truncated = True
                    elif len(chunk) > rem:
                        self._buf.extend(chunk[:rem])
                        self._truncated = True
                    else:
                        self._buf.extend(chunk)
                yield chunk
            self._completed = True
        except BaseException as exc:
            if not self._saved:
                self._saved = True
                if isinstance(exc, (GeneratorExit, KeyboardInterrupt)):
                    _save_stream_response(
                        self._run,
                        self._sp,
                        self._response,
                        self._buf,
                        self._t0,
                        completed=False,
                        truncated=self._truncated,
                        compressed=self._compressed,
                    )
                else:
                    _record_adapter_error(self._run, self._sp, exc, self._t0)
            raise
        finally:
            self._finalize()

    async def aclose(self) -> None:
        try:
            await self._inner.aclose()
        finally:
            self._finalize()


class _ReplayHTTPTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        run = get_active_run()
        if not run:
            return self._inner.handle_request(request)
        body_bytes = request.read()
        sp, match_mode, replayed, t0 = _prepare_httpx_span(run, request, body_bytes)
        if match_mode == "override":
            return _build_httpx_override_response(run, sp, replayed, request, t0)
        if match_mode == "replay" and replayed is not None:
            return _reconstruct_httpx_response(run, sp, replayed, request, t0)
        _check_httpx_pre_chaos(run, sp, t0)
        try:
            response = self._inner.handle_request(request)
            if _is_sse_response(response):
                return httpx.Response(
                    status_code=response.status_code,
                    headers=response.headers,
                    stream=_RecordingSyncStream(response.stream, run, sp, response, t0),
                    extensions=response.extensions,
                    request=request,
                )
            content = response.read()
            return _save_httpx_response(run, sp, response, content, t0)
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    def close(self) -> None:
        self._inner.close()


class _AsyncReplayHTTPTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        run = get_active_run()
        if not run:
            return await self._inner.handle_async_request(request)
        body_bytes = await request.aread()
        sp, match_mode, replayed, t0 = _prepare_httpx_span(run, request, body_bytes)
        if match_mode == "override":
            return _build_httpx_override_response(run, sp, replayed, request, t0)
        if match_mode == "replay" and replayed is not None:
            return _reconstruct_httpx_response(run, sp, replayed, request, t0)
        _check_httpx_pre_chaos(run, sp, t0)
        try:
            response = await self._inner.handle_async_request(request)
            if _is_sse_response(response):
                return httpx.Response(
                    status_code=response.status_code,
                    headers=response.headers,
                    stream=_RecordingAsyncStream(response.stream, run, sp, response, t0),
                    extensions=response.extensions,
                    request=request,
                )
            content = await response.aread()
            return _save_httpx_response(run, sp, response, content, t0)
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def aclose(self) -> None:
        await self._inner.aclose()


def instrument_httpx_client(client: httpx.Client | httpx.AsyncClient) -> httpx.Client | httpx.AsyncClient:
    """Wrap `httpx.Client`/`AsyncClient` default transport AND mounted transports for strict replay."""
    if isinstance(client, httpx.AsyncClient):
        if not isinstance(client._transport, _AsyncReplayHTTPTransport):
            client._transport = _AsyncReplayHTTPTransport(client._transport)
        for pattern, tr in list(getattr(client, "_mounts", {}).items()):
            if tr is not None and not isinstance(tr, _AsyncReplayHTTPTransport):
                client._mounts[pattern] = _AsyncReplayHTTPTransport(tr)
        return client
    if not isinstance(client._transport, _ReplayHTTPTransport):
        client._transport = _ReplayHTTPTransport(client._transport)
    for pattern, tr in list(getattr(client, "_mounts", {}).items()):
        if tr is not None and not isinstance(tr, _ReplayHTTPTransport):
            client._mounts[pattern] = _ReplayHTTPTransport(tr)
    return client
