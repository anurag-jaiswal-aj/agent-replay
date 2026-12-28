"""Transient-error retry wrapper with exponential backoff & jitter for Gemini API calls."""
from __future__ import annotations

import random
import time
from typing import Callable, TypeVar

T = TypeVar("T")

_RETRYABLE_MARKERS = (
    "429",
    "503",
    "504",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "quota",
    "timeout",
    "temporarily unavailable",
    "connection",
)


def call_with_backoff(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay_s: float = 0.8,
    max_delay_s: float = 8.0,
) -> T:
    """Retry transient API/network failures (`429`, `503`, timeouts) with jittered backoff."""
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            msg = f"{type(exc).__name__}: {exc}".lower()
            is_retryable = any(marker in msg for marker in _RETRYABLE_MARKERS)
            if not is_retryable or attempt == max_attempts:
                raise
            delay = min(max_delay_s, base_delay_s * (2 ** (attempt - 1)))
            delay += random.uniform(0.0, delay * 0.25)
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc
