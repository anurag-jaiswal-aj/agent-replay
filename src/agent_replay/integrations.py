"""SDK adapters for Gemini (`google-genai`), OpenAI (`openai`), and `httpx`."""
from __future__ import annotations

import base64
import inspect
import time
from types import SimpleNamespace
from typing import Any

import httpx

from .chaos import ChaosInjectedError
from .exceptions import UnreplayableValueError
from .models import Span, utc_now
from .scrubber import canonical_hash, scrub_data, scrub_text, scrub_with_flag
from .serde import encode_exception, reconstruct_exception
from .tracer import _current_call_path, get_active_run, record_llm_usage


def _apply_chaos_or_save(
    run: Any,
    sp: Span,
    out_payload: dict[str, Any],
    t0: float,
    *,
    is_replay: bool = False,
) -> dict[str, Any]:
    if run.chaos:
        c_out = run.chaos.apply(sp.name, sp.span_type, out_payload)
        sp.chaos_applied = list(c_out.faults_applied)
        if c_out.raise_error:
            sp.error = scrub_text(c_out.raise_error)
            sp.status = "error"
            sp.latency_ms = round(c_out.extra_latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
            sp.metadata["end_offset_ns"] = run.offset_ns()
            sp.ended_at = utc_now()
            run.store.save_span(sp)
            raise ChaosInjectedError(c_out.raise_error)
        if c_out.has_override and isinstance(c_out.override_output, dict):
            out_payload = c_out.override_output
    clean_out, did_redact = scrub_with_flag(out_payload)
    if did_redact and not is_replay:
        sp.metadata["redacted_output"] = True
    sp.output_data = clean_out
    sp.status = "ok"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.metadata["end_offset_ns"] = run.offset_ns()
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    if not is_replay:
        record_llm_usage(sp.tokens_in, sp.tokens_out, sp.model)
    return out_payload


def _record_adapter_error(run: Any, sp: Span, exc: BaseException, t0: float) -> None:
    sp.metadata["recorded_exception"] = encode_exception(exc)
    sp.metadata["end_offset_ns"] = run.offset_ns()
    sp.error = scrub_text(f"{type(exc).__name__}: {exc}")
    sp.status = "error"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.ended_at = utc_now()
    run.store.save_span(sp)


def _begin_llm_span(run: Any, span_name: str, model: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Span, str, Span | None, float]:
    # Hash ALL raw args/kwargs before scrubbing so temperature/system config/tools always affect identity (C3).
    raw_input = {"args": list(args), "kwargs": dict(kwargs)}
    args_hash = canonical_hash(span_name, raw_input)
    clean_input = scrub_data(raw_input)
    seq = run.next_seq()
    parent_path = _current_call_path.get()
    call_path = run.next_call_path(parent_path, span_name)

    sp = Span(
        trace_id=run.trace.id,
        seq=seq,
        span_type="llm",
        name=span_name,
        args_hash=args_hash,
        input_data=clean_input,
        model=model,
        metadata={"call_path": call_path, "start_offset_ns": run.offset_ns()},
    )
    match_mode = "live"
    replayed: Span | None = None
    if run.replay is not None:
        match_mode, replayed = run.replay.resolve(seq, span_name, args_hash, "llm", call_path=call_path)
        if match_mode == "fallback":
            sp.metadata["replay_fallback"] = True
    return sp, match_mode, replayed, time.perf_counter()


def _finish_replay_error_if_any(run: Any, sp: Span, replayed: Span, t0: float) -> None:
    if not replayed.error:
        return
    sp.replayed_from_span_id = replayed.id
    sp.tokens_in = replayed.tokens_in
    sp.tokens_out = replayed.tokens_out
    sp.model = replayed.model or sp.model
    sp.chaos_applied = list(replayed.chaos_applied)
    if "recorded_exception" in replayed.metadata:
        sp.metadata["recorded_exception"] = replayed.metadata["recorded_exception"]
    sp.error = replayed.error
    sp.status = "error"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.metadata["end_offset_ns"] = run.offset_ns()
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
    def __init__(self, real_interactions: Any) -> None:
        self._real = real_interactions

    def create(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return self._real.create(*args, **kwargs)
        model = str(kwargs.get("model") or "gemini")
        sp, _mode, replayed, t0 = _begin_llm_span(run, "gemini.interactions.create", model, args, kwargs)

        if replayed is not None:
            _finish_replay_error_if_any(run, sp, replayed, t0)
            _check_redacted_replay(run, sp, replayed)
            sp.replayed_from_span_id = replayed.id
            sp.tokens_in = replayed.tokens_in
            sp.tokens_out = replayed.tokens_out
            data = replayed.output_data if isinstance(replayed.output_data, dict) else {"output_text": str(replayed.output_data or "")}
            out = _apply_chaos_or_save(run, sp, data, t0, is_replay=True)
            return SimpleNamespace(
                output_text=out.get("output_text", ""),
                usage={"input_tokens": sp.tokens_in, "output_tokens": sp.tokens_out},
            )

        if inspect.iscoroutinefunction(self._real.create):
            return self._create_async(run, sp, t0, args, kwargs)

        try:
            resp = self._real.create(*args, **kwargs)
            if inspect.isawaitable(resp):
                return self._finish_awaitable(run, sp, t0, resp)
            sp.tokens_in, sp.tokens_out = _extract_gemini_interaction_usage(resp)
            _apply_chaos_or_save(run, sp, {"output_text": getattr(resp, "output_text", None)}, t0)
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _create_async(self, run: Any, sp: Span, t0: float, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        try:
            resp = await self._real.create(*args, **kwargs)
            sp.tokens_in, sp.tokens_out = _extract_gemini_interaction_usage(resp)
            _apply_chaos_or_save(run, sp, {"output_text": getattr(resp, "output_text", None)}, t0)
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
            _apply_chaos_or_save(run, sp, {"output_text": getattr(resp, "output_text", None)}, t0)
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise


class _GeminiModelsProxy:
    def __init__(self, real_models: Any) -> None:
        self._real = real_models

    def generate_content(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return self._real.generate_content(*args, **kwargs)
        model = str(kwargs.get("model") or "gemini")
        sp, _mode, replayed, t0 = _begin_llm_span(run, "gemini.models.generate_content", model, args, kwargs)

        if replayed is not None:
            _finish_replay_error_if_any(run, sp, replayed, t0)
            _check_redacted_replay(run, sp, replayed)
            sp.replayed_from_span_id = replayed.id
            sp.tokens_in = replayed.tokens_in
            sp.tokens_out = replayed.tokens_out
            data = replayed.output_data if isinstance(replayed.output_data, dict) else {"text": str(replayed.output_data or "")}
            out = _apply_chaos_or_save(run, sp, data, t0, is_replay=True)
            return SimpleNamespace(
                text=out.get("text", ""),
                usage_metadata=SimpleNamespace(
                    prompt_token_count=sp.tokens_in,
                    candidates_token_count=sp.tokens_out,
                ),
            )

        if inspect.iscoroutinefunction(self._real.generate_content):
            return self._generate_async(run, sp, t0, args, kwargs)

        try:
            resp = self._real.generate_content(*args, **kwargs)
            if inspect.isawaitable(resp):
                return self._finish_awaitable(run, sp, t0, resp)
            um = getattr(resp, "usage_metadata", None)
            if um is not None:
                sp.tokens_in = int(getattr(um, "prompt_token_count", 0) or 0)
                sp.tokens_out = int(getattr(um, "candidates_token_count", 0) or 0)
            _apply_chaos_or_save(run, sp, {"text": getattr(resp, "text", None)}, t0)
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def _generate_async(self, run: Any, sp: Span, t0: float, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        try:
            resp = await self._real.generate_content(*args, **kwargs)
            um = getattr(resp, "usage_metadata", None)
            if um is not None:
                sp.tokens_in = int(getattr(um, "prompt_token_count", 0) or 0)
                sp.tokens_out = int(getattr(um, "candidates_token_count", 0) or 0)
            _apply_chaos_or_save(run, sp, {"text": getattr(resp, "text", None)}, t0)
            return resp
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
            _apply_chaos_or_save(run, sp, {"text": getattr(resp, "text", None)}, t0)
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


class WrappedGeminiClient:
    """Instrument `google.genai.Client` (`interactions.create` + classic `models.generate_content`)."""

    def __init__(self, client: Any) -> None:
        self._client = client
        if hasattr(client, "interactions"):
            self.interactions = _InteractionsProxy(client.interactions)
        if hasattr(client, "models"):
            self.models = _GeminiModelsProxy(client.models)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


class _OpenAIChatCompletionsProxy:
    def __init__(self, real_completions: Any) -> None:
        self._real = real_completions

    def _build_replay_result(self, run: Any, sp: Span, replayed: Span, t0: float) -> Any:
        _finish_replay_error_if_any(run, sp, replayed, t0)
        _check_redacted_replay(run, sp, replayed)
        sp.replayed_from_span_id = replayed.id
        sp.tokens_in = replayed.tokens_in
        sp.tokens_out = replayed.tokens_out
        data = replayed.output_data if isinstance(replayed.output_data, dict) else {"content": str(replayed.output_data or "")}
        out = _apply_chaos_or_save(run, sp, data, t0, is_replay=True)
        return _reconstruct_openai_response(out, sp.tokens_in, sp.tokens_out)

    def create(self, *args: Any, **kwargs: Any) -> Any:
        if inspect.iscoroutinefunction(self._real.create):
            return self._create_async(*args, **kwargs)
        run = get_active_run()
        if not run:
            return self._real.create(*args, **kwargs)
        model = str(kwargs.get("model") or "openai")
        sp, _mode, replayed, t0 = _begin_llm_span(run, "openai.chat.completions.create", model, args, kwargs)
        if replayed is not None:
            return self._build_replay_result(run, sp, replayed, t0)
        try:
            resp = self._real.create(*args, **kwargs)
            if inspect.isawaitable(resp):
                return self._finish_awaitable(run, sp, t0, resp)
            payload = _serialize_openai_response(resp)
            sp.tokens_in = payload["usage"]["prompt_tokens"]
            sp.tokens_out = payload["usage"]["completion_tokens"]
            _apply_chaos_or_save(run, sp, payload, t0)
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
        model = str(kwargs.get("model") or "openai")
        sp, _mode, replayed, t0 = _begin_llm_span(run, "openai.chat.completions.create", model, args, kwargs)
        if replayed is not None:
            return self._build_replay_result(run, sp, replayed, t0)
        try:
            resp = await self._real.create(*args, **kwargs)
            payload = _serialize_openai_response(resp)
            sp.tokens_in = payload["usage"]["prompt_tokens"]
            sp.tokens_out = payload["usage"]["completion_tokens"]
            _apply_chaos_or_save(run, sp, payload, t0)
            return resp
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
            _apply_chaos_or_save(run, sp, payload, t0)
            return resp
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


def _prepare_httpx_span(run: Any, request: httpx.Request) -> tuple[Span, str, Span | None, float]:
    body_bytes = request.content if request.content else b""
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
    parent_path = _current_call_path.get()
    call_path = run.next_call_path(parent_path, span_name)
    sp = Span(
        trace_id=run.trace.id,
        seq=seq,
        span_type="tool",
        name=span_name,
        args_hash=args_hash,
        input_data=clean_input,
        metadata={"call_path": call_path, "start_offset_ns": run.offset_ns()},
    )
    match_mode = "live"
    replayed: Span | None = None
    if run.replay is not None:
        match_mode, replayed = run.replay.resolve(seq, span_name, args_hash, "tool", call_path=call_path)
        if match_mode == "fallback":
            sp.metadata["replay_fallback"] = True
    return sp, match_mode, replayed, time.perf_counter()


def _reconstruct_httpx_response(run: Any, sp: Span, replayed: Span, request: httpx.Request, t0: float) -> httpx.Response:
    _finish_replay_error_if_any(run, sp, replayed, t0)
    _check_redacted_replay(run, sp, replayed)
    data = replayed.output_data if isinstance(replayed.output_data, dict) else {}
    status_code = int(data.get("status_code", 200))
    headers = data.get("headers") or {}
    content_b64 = data.get("content_b64")
    content = base64.b64decode(content_b64.encode("ascii")) if isinstance(content_b64, str) else b""
    sp.replayed_from_span_id = replayed.id
    sp.output_data = data
    sp.status = "error" if status_code >= 400 else "ok"
    sp.error = f"HTTP {status_code}" if status_code >= 400 else None
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.metadata["end_offset_ns"] = run.offset_ns()
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    return httpx.Response(status_code=status_code, headers=headers, content=content, request=request)


def _save_httpx_response(run: Any, sp: Span, response: httpx.Response, content: bytes, t0: float) -> None:
    safe_headers = {
        k: v
        for k, v in response.headers.items()
        if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
    }
    headers_clean, hdr_redacted = scrub_with_flag(safe_headers)
    body_text = content.decode("utf-8", errors="replace")
    _, body_redacted = scrub_with_flag(body_text)
    if hdr_redacted or body_redacted:
        sp.metadata["redacted_output"] = True
    sp.status = "error" if response.status_code >= 400 else "ok"
    sp.error = f"HTTP {response.status_code}" if response.status_code >= 400 else None
    sp.output_data = {
        "status_code": response.status_code,
        "headers": headers_clean,
        "content_b64": base64.b64encode(content).decode("ascii") if not body_redacted else "",
    }
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.metadata["end_offset_ns"] = run.offset_ns()
    sp.ended_at = utc_now()
    run.store.save_span(sp)


class _ReplayHTTPTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        run = get_active_run()
        if not run:
            return self._inner.handle_request(request)
        sp, _mode, replayed, t0 = _prepare_httpx_span(run, request)
        if replayed is not None:
            return _reconstruct_httpx_response(run, sp, replayed, request, t0)
        try:
            response = self._inner.handle_request(request)
            content = response.read()
            _save_httpx_response(run, sp, response, content, t0)
            return response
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
        sp, _mode, replayed, t0 = _prepare_httpx_span(run, request)
        if replayed is not None:
            return _reconstruct_httpx_response(run, sp, replayed, request, t0)
        try:
            response = await self._inner.handle_async_request(request)
            content = await response.aread()
            _save_httpx_response(run, sp, response, content, t0)
            return response
        except Exception as exc:
            _record_adapter_error(run, sp, exc, t0)
            raise

    async def aclose(self) -> None:
        await self._inner.aclose()


def instrument_httpx_client(client: httpx.Client | httpx.AsyncClient) -> httpx.Client | httpx.AsyncClient:
    """Wrap an `httpx.Client` or `httpx.AsyncClient` transport for strict replay interception (C5 fix).

    During strict replay, matching requests return the recorded `httpx.Response` without
    touching the network, and misses raise `ReplayMissError` before sending any request.
    """
    if isinstance(client, httpx.AsyncClient):
        if not isinstance(client._transport, _AsyncReplayHTTPTransport):
            client._transport = _AsyncReplayHTTPTransport(client._transport)
        return client
    if not isinstance(client._transport, _ReplayHTTPTransport):
        client._transport = _ReplayHTTPTransport(client._transport)
    return client
