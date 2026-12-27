from __future__ import annotations

import hashlib
import json
import re
from typing import Any

# Match actual credential keys without destroying benign names like `max_tokens`,
# `token_count`, `tokens_in`, `tokens_out`, `total_tokens`, or `tokenizer`.
SENSITIVE_KEY_PATTERN = re.compile(
    r"(?:api[_-]?key|secret|password|passwd|authorization|cookie|credential|private[_-]?key|"
    r"(?:access|refresh|auth|id|session|bearer|github|slack|csrf|api)[_-]?token|^token$)",
    re.IGNORECASE,
)

SENSITIVE_VALUE_PATTERNS = [
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^:@/\s]*):([^@/\s]+)@"), r"\1:[REDACTED]@"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]{16,}"), "Bearer [REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"AQ\.[0-9A-Za-z_\-]{20,}"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9\-]{16,}"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "[REDACTED_JWT]"),
]

VOLATILE_KEYS = {"timestamp", "ts", "request_id", "req_id", "trace_id", "span_id", "uuid", "nonce"}


def scrub_data(value: Any, _depth: int = 0) -> Any:
    """Recursively scrub secrets and credentials before persisting or sending to a judge."""
    if _depth > 20:
        return "[TRUNCATED_DEPTH]"
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if SENSITIVE_KEY_PATTERN.search(str(k)):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = scrub_data(v, _depth + 1)
        return cleaned
    if isinstance(value, list):
        return [scrub_data(item, _depth + 1) for item in value]
    if isinstance(value, tuple):
        return [scrub_data(item, _depth + 1) for item in value]
    if isinstance(value, str):
        out = value
        for pattern, replacement in SENSITIVE_VALUE_PATTERNS:
            out = pattern.sub(replacement, out)
        return out
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return scrub_data(str(value), _depth + 1)


def normalize_for_hash(value: Any, volatile_keys: set[str] | None = None) -> Any:
    """Strip volatile keys (timestamps, UUIDs, request IDs) for deterministic replay hashing."""
    drop = volatile_keys if volatile_keys is not None else VOLATILE_KEYS
    if isinstance(value, dict):
        return {
            str(k): normalize_for_hash(v, drop)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
            if str(k).lower() not in drop
        }
    if isinstance(value, list):
        return [normalize_for_hash(item, drop) for item in value]
    if isinstance(value, tuple):
        return [normalize_for_hash(item, drop) for item in value]
    if isinstance(value, (int, float, bool, str)) or value is None:
        return value
    return str(value)


def canonical_hash(name: str, input_data: Any) -> str:
    """Hash raw normalized input with SHA-256 *before* redaction, without storing any secret.

    Distinct inputs differing in `max_tokens`, `api_key`, or URL credentials produce distinct hashes
    while persisted span inputs remain scrubbed.
    """
    payload = {
        "name": name,
        "input": normalize_for_hash(input_data),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def prompt_cache_key(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
