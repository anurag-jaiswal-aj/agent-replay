"""SDK adapters for Gemini (`google-genai`), OpenAI (`openai`), and `httpx`."""
from __future__ import annotations

import time
from typing import Any

import httpx

from .chaos import ChaosInjectedError
from .models import Span, utc_now
from .scrubber import canonical_hash, scrub_data
from .tracer import get_active_run, record_llm_usage


def _apply_chaos_or_save(run: Any, sp: Span, out_payload: dict[str, Any], t0: float) -> dict[str, Any]:
    if run.chaos:
        c_out = run.chaos.apply(sp.name, "llm", out_payload)
        sp.chaos_applied = c_out.faults_applied
        if c_out.raise_error:
            sp.error = c_out.raise_error
            sp.status = "error"
            sp.latency_ms = round(c_out.extra_latency_ms + (time.perf_counter() - t0) * 1000.0, 2)
            sp.ended_at = utc_now()
            run.store.save_span(sp)
            raise ChaosInjectedError(c_out.raise_error)
        if c_out.has_override and isinstance(c_out.override_output, dict):
            out_payload = c_out.override_output
    sp.output_data = scrub_data(out_payload)
    sp.status = "ok"
    sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sp.ended_at = utc_now()
    run.store.save_span(sp)
    record_llm_usage(sp.tokens_in, sp.tokens_out, sp.model)
    return out_payload


class _InteractionsProxy:
    def __init__(self, real_interactions: Any) -> None:
        self._real = real_interactions

    def create(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return self._real.create(*args, **kwargs)

        model = str(kwargs.get("model") or "gemini")
        raw_input = scrub_data(
            {"model": model, "input": kwargs.get("input"), "response_format": kwargs.get("response_format")}
        )
        seq = run.next_seq()
        args_hash = canonical_hash("gemini.interactions.create", raw_input)
        sp = Span(
            trace_id=run.trace.id,
            seq=seq,
            span_type="llm",
            name="gemini.interactions.create",
            args_hash=args_hash,
            input_data=raw_input,
            model=model,
        )
        replayed = run.replay.match(seq, sp.name, args_hash, "llm") if run.replay else None
        t0 = time.perf_counter()
        if replayed is not None:
            sp.replayed_from_span_id = replayed.id
            sp.output_data = replayed.output_data
            sp.tokens_in = replayed.tokens_in
            sp.tokens_out = replayed.tokens_out
            sp.status = "error" if replayed.error else "ok"
            sp.error = replayed.error
            sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            sp.ended_at = utc_now()
            run.store.save_span(sp)

            class _ReplayedInteraction:
                output_text = (
                    replayed.output_data.get("output_text", "")
                    if isinstance(replayed.output_data, dict)
                    else str(replayed.output_data or "")
                )
                usage = {"input_tokens": replayed.tokens_in, "output_tokens": replayed.tokens_out}

            return _ReplayedInteraction()

        try:
            resp = self._real.create(*args, **kwargs)
            usage = getattr(resp, "usage", None) or {}
            if isinstance(usage, dict):
                sp.tokens_in = int(usage.get("input_tokens") or usage.get("total_input_tokens") or 0)
                sp.tokens_out = int(usage.get("output_tokens") or usage.get("total_output_tokens") or 0)
            else:
                sp.tokens_in = int(getattr(usage, "total_input_tokens", 0) or 0)
                sp.tokens_out = int(getattr(usage, "total_output_tokens", 0) or 0)
            _apply_chaos_or_save(run, sp, {"output_text": getattr(resp, "output_text", None)}, t0)
            return resp
        except ChaosInjectedError:
            raise
        except Exception as exc:
            sp.error = f"{type(exc).__name__}: {exc}"
            sp.status = "error"
            sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            sp.ended_at = utc_now()
            run.store.save_span(sp)
            raise


class _GeminiModelsProxy:
    def __init__(self, real_models: Any) -> None:
        self._real = real_models

    def generate_content(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return self._real.generate_content(*args, **kwargs)

        model = str(kwargs.get("model") or "gemini")
        raw_input = scrub_data({"model": model, "contents": kwargs.get("contents")})
        seq = run.next_seq()
        args_hash = canonical_hash("gemini.models.generate_content", raw_input)
        sp = Span(
            trace_id=run.trace.id,
            seq=seq,
            span_type="llm",
            name="gemini.models.generate_content",
            args_hash=args_hash,
            input_data=raw_input,
            model=model,
        )
        replayed = run.replay.match(seq, sp.name, args_hash, "llm") if run.replay else None
        t0 = time.perf_counter()
        if replayed is not None:
            sp.replayed_from_span_id = replayed.id
            sp.output_data = replayed.output_data
            sp.tokens_in = replayed.tokens_in
            sp.tokens_out = replayed.tokens_out
            sp.status = "ok"
            sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            sp.ended_at = utc_now()
            run.store.save_span(sp)

            class _ReplayedGen:
                text = (
                    replayed.output_data.get("text", "")
                    if isinstance(replayed.output_data, dict)
                    else str(replayed.output_data or "")
                )

            return _ReplayedGen()

        resp = self._real.generate_content(*args, **kwargs)
        um = getattr(resp, "usage_metadata", None)
        if um is not None:
            sp.tokens_in = int(getattr(um, "prompt_token_count", 0) or 0)
            sp.tokens_out = int(getattr(um, "candidates_token_count", 0) or 0)
        _apply_chaos_or_save(run, sp, {"text": getattr(resp, "text", None)}, t0)
        return resp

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

    def create(self, *args: Any, **kwargs: Any) -> Any:
        run = get_active_run()
        if not run:
            return self._real.create(*args, **kwargs)

        model = str(kwargs.get("model") or "openai")
        raw_input = scrub_data({"model": model, "messages": kwargs.get("messages")})
        seq = run.next_seq()
        args_hash = canonical_hash("openai.chat.completions.create", raw_input)
        sp = Span(
            trace_id=run.trace.id,
            seq=seq,
            span_type="llm",
            name="openai.chat.completions.create",
            args_hash=args_hash,
            input_data=raw_input,
            model=model,
        )
        replayed = run.replay.match(seq, sp.name, args_hash, "llm") if run.replay else None
        t0 = time.perf_counter()
        if replayed is not None:
            sp.replayed_from_span_id = replayed.id
            sp.output_data = replayed.output_data
            sp.tokens_in = replayed.tokens_in
            sp.tokens_out = replayed.tokens_out
            sp.status = "ok"
            sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            sp.ended_at = utc_now()
            run.store.save_span(sp)

            class _Msg:
                content = (
                    replayed.output_data.get("content", "")
                    if isinstance(replayed.output_data, dict)
                    else str(replayed.output_data or "")
                )

            class _Choice:
                message = _Msg()

            class _ReplayedChat:
                choices = [_Choice()]

            return _ReplayedChat()

        resp = self._real.create(*args, **kwargs)
        usage = getattr(resp, "usage", None)
        if usage is not None:
            sp.tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
            sp.tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
        content = None
        choices = getattr(resp, "choices", None) or []
        if choices:
            msg = getattr(choices[0], "message", None)
            content = getattr(msg, "content", None)
        _apply_chaos_or_save(run, sp, {"content": content}, t0)
        return resp


class _OpenAIChatProxy:
    def __init__(self, real_chat: Any) -> None:
        self._real = real_chat
        self.completions = _OpenAIChatCompletionsProxy(real_chat.completions)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


class WrappedOpenAIClient:
    """Instrument `openai.OpenAI` (`chat.completions.create`) with replay & chaos."""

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


def instrument_httpx_client(client: httpx.Client) -> httpx.Client:
    pending: dict[int, tuple[Span, float]] = {}

    def on_request(request: httpx.Request) -> None:
        run = get_active_run()
        if not run:
            return
        sp = Span(
            trace_id=run.trace.id,
            seq=run.next_seq(),
            span_type="tool",
            name=f"http:{request.method} {request.url.path}",
            args_hash=canonical_hash(str(request.url), {"headers": dict(request.headers)}),
            input_data=scrub_data({"url": str(request.url), "method": request.method, "headers": dict(request.headers)}),
        )
        run.store.save_span(sp)
        pending[id(request)] = (sp, time.perf_counter())

    def on_response(response: httpx.Response) -> None:
        run = get_active_run()
        entry = pending.pop(id(response.request), None)
        if not run or not entry:
            return
        sp, t0 = entry
        sp.status = "error" if response.status_code >= 400 else "ok"
        sp.error = f"HTTP {response.status_code}" if response.status_code >= 400 else None
        sp.output_data = {"status_code": response.status_code}
        sp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        sp.ended_at = utc_now()
        run.store.save_span(sp)

    client.event_hooks["request"].append(on_request)
    client.event_hooks["response"].append(on_response)
    return client
