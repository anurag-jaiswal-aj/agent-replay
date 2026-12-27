from __future__ import annotations

import base64
import dataclasses
import decimal
import enum
import hashlib
import hmac
import json
import os
import re
from datetime import date, datetime
from typing import Any

# Match actual credential keys without destroying benign names like `max_tokens`,
# `token_count`, `tokens_in`, `tokens_out`, `total_tokens`, or `tokenizer`.
SENSITIVE_KEY_PATTERN = re.compile(
    r"(?:api[_-]?key|secret|password|passwd|authorization|cookie|credential|private[_-]?key|"
    r"(?:access|refresh|auth|id|session|bearer|github|slack|csrf|api)[_-]?token|^token$)",
    re.IGNORECASE,
)

SENSITIVE_QUERY_PARAM_PATTERN = re.compile(
    r"^(?:key|api[_-]?key|apikey|token|access[_-]?token|refresh[_-]?token|id[_-]?token|"
    r"auth|authorization|password|passwd|secret|client[_-]?secret|sig|signature|"
    r"x-amz-signature|x-amz-security-token|x-goog-signature|private[_-]?key)$",
    re.IGNORECASE,
)

# Linear-time patterns only (no nested/overlapping quantifiers).
SENSITIVE_VALUE_PATTERNS = [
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

# Opt-in only: canonical_hash() NEVER drops arguments unless the caller asks explicitly.
VOLATILE_KEYS: frozenset[str] = frozenset()

_URL_DELIMITERS = frozenset(" \t\r\n\"'<>()[]{}")
_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")


def _is_valid_scheme(scheme: str) -> bool:
    if not scheme:
        return False
    first = scheme[0]
    if not ("a" <= first <= "z" or "A" <= first <= "Z"):
        return False
    return all(ch in _SCHEME_CHARS for ch in scheme)


def _redact_url_query(query: str) -> str:
    if not query or "=" not in query:
        return query
    parts = query.split("&")
    changed = False
    out: list[str] = []
    for part in parts:
        eq = part.find("=")
        if eq > 0:
            key = part[:eq]
            if SENSITIVE_QUERY_PARAM_PATTERN.match(key):
                out.append(f"{key}=[REDACTED]")
                changed = True
                continue
        out.append(part)
    return "&".join(out) if changed else query


def _redact_urls(text: str) -> str:
    """Redact inline URL userinfo passwords (including passwords with `@`) and secret query params in O(n)."""
    if "://" not in text:
        return text

    n = len(text)
    out: list[str] = []
    cursor = 0
    pos = 0

    while pos < n:
        sep = text.find("://", pos)
        if sep == -1:
            break

        # Walk back linearly to find scheme start (bounded by delimiters and whitespace).
        s_start = sep
        while s_start > cursor and text[s_start - 1] in _SCHEME_CHARS:
            s_start -= 1
        scheme = text[s_start:sep]
        if not _is_valid_scheme(scheme):
            pos = sep + 3
            continue

        # Find end of URL token.
        tok_end = sep + 3
        while tok_end < n and text[tok_end] not in _URL_DELIMITERS:
            tok_end += 1

        auth_start = sep + 3
        auth_end = tok_end
        for delim in ("/", "?", "#"):
            idx = text.find(delim, auth_start, tok_end)
            if idx != -1 and idx < auth_end:
                auth_end = idx

        authority = text[auth_start:auth_end]
        new_authority = authority
        at_idx = authority.rfind("@")
        if at_idx != -1:
            userinfo = authority[:at_idx]
            hostport = authority[at_idx + 1 :]
            colon_idx = userinfo.find(":")
            if colon_idx != -1 and colon_idx + 1 < len(userinfo):
                new_authority = f"{userinfo[:colon_idx]}:[REDACTED]@{hostport}"

        tail = text[auth_end:tok_end]
        new_tail = tail
        q_idx = tail.find("?")
        if q_idx != -1:
            h_idx = tail.find("#", q_idx + 1)
            q_end = h_idx if h_idx != -1 else len(tail)
            redacted_q = _redact_url_query(tail[q_idx + 1 : q_end])
            if redacted_q != tail[q_idx + 1 : q_end]:
                new_tail = f"{tail[: q_idx + 1]}{redacted_q}{tail[q_end:]}"

        if new_authority != authority or new_tail != tail:
            out.append(text[cursor:auth_start])
            out.append(new_authority)
            out.append(new_tail)
            cursor = tok_end
        pos = tok_end

    if not out:
        return text
    out.append(text[cursor:])
    return "".join(out)


def scrub_text(text: str) -> str:
    """Scrub URL credentials, secret query parameters, and known token formats from text."""
    out = _redact_urls(text)
    for pattern, replacement in SENSITIVE_VALUE_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def _is_pydantic_model(value: Any) -> bool:
    try:
        from pydantic import BaseModel

        return isinstance(value, BaseModel)
    except Exception:
        return False


def scrub_data(value: Any, _depth: int = 0) -> Any:
    """Recursively scrub secrets and credentials before persisting or sending to a judge."""
    if _depth > 20:
        return "[TRUNCATED_DEPTH]"
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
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
    if isinstance(value, (set, frozenset)):
        return [scrub_data(item, _depth + 1) for item in value]
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, enum.Enum):
        return scrub_data(value.value, _depth + 1)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields_dict = {f.name: getattr(value, f.name) for f in dataclasses.fields(value)}
        return scrub_data(fields_dict, _depth + 1)
    if _is_pydantic_model(value):
        data = {name: getattr(value, name) for name in type(value).model_fields}
        extra = getattr(value, "model_extra", None)
        if isinstance(extra, dict):
            data.update(extra)
        return scrub_data(data, _depth + 1)
    return scrub_text(str(value))


def scrub_with_flag(value: Any) -> tuple[Any, bool]:
    """Scrub `value` and return `(scrubbed, did_redact)` for keys/strings."""
    redacted = False

    def _walk(v: Any, depth: int = 0) -> Any:
        nonlocal redacted
        if depth > 20:
            return "[TRUNCATED_DEPTH]"
        if isinstance(v, dict):
            out: dict[Any, Any] = {}
            for k, item in v.items():
                if SENSITIVE_KEY_PATTERN.search(str(k)):
                    if item != "[REDACTED]":
                        redacted = True
                    out[k] = "[REDACTED]"
                else:
                    out[k] = _walk(item, depth + 1)
            return out
        if isinstance(v, list):
            return [_walk(item, depth + 1) for item in v]
        if isinstance(v, tuple):
            return [_walk(item, depth + 1) for item in v]
        if isinstance(v, str):
            s = scrub_text(v)
            if s != v:
                redacted = True
            return s
        if isinstance(v, (int, float, bool)) or v is None:
            return v
        return scrub_data(v, depth + 1)

    return _walk(value), redacted


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)


def normalize_for_hash(value: Any, volatile_keys: set[str] | frozenset[str] | None = None, _depth: int = 0) -> Any:
    """Deterministically normalize Python values for hashing.

    By default NO keys are dropped (C1 fix). Callers may explicitly pass `volatile_keys`
    to exclude specific fields. Sets are sorted canonically so hashes match across processes (S3).
    """
    if _depth > 24:
        return {"__ar_truncated__": True}
    drop = {k.lower() for k in (volatile_keys if volatile_keys is not None else VOLATILE_KEYS)}

    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return {"__ar_bytes__": base64.b64encode(value).decode("ascii")}
    if isinstance(value, datetime):
        return {"__ar_datetime__": value.isoformat()}
    if isinstance(value, date):
        return {"__ar_date__": value.isoformat()}
    if isinstance(value, decimal.Decimal):
        return {"__ar_decimal__": str(value)}
    if isinstance(value, enum.Enum):
        cls = type(value)
        return {
            "__ar_enum__": f"{cls.__module__}.{cls.__qualname__}",
            "value": normalize_for_hash(value.value, drop, _depth + 1),
        }
    if isinstance(value, type):
        return {"__ar_cls__": f"{value.__module__}.{value.__qualname__}"}
    if isinstance(value, dict):
        items = sorted(value.items(), key=lambda kv: _canonical_json(normalize_for_hash(kv[0], drop, _depth + 1)))
        if all(type(k) is str for k, _ in items):
            return {
                k: normalize_for_hash(v, drop, _depth + 1)
                for k, v in items
                if k.lower() not in drop
            }
        return {
            "__ar_dict__": [
                [normalize_for_hash(k, drop, _depth + 1), normalize_for_hash(v, drop, _depth + 1)]
                for k, v in items
                if not (type(k) is str and k.lower() in drop)
            ]
        }
    if isinstance(value, list):
        return [normalize_for_hash(item, drop, _depth + 1) for item in value]
    if isinstance(value, tuple):
        return {"__ar_tuple__": [normalize_for_hash(item, drop, _depth + 1) for item in value]}
    if isinstance(value, (set, frozenset)):
        tag = "__ar_frozenset__" if isinstance(value, frozenset) else "__ar_set__"
        encoded = [_canonical_json(normalize_for_hash(item, drop, _depth + 1)) for item in value]
        return {tag: sorted(encoded)}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        cls = type(value)
        fields_dict = {
            f.name: normalize_for_hash(getattr(value, f.name), drop, _depth + 1)
            for f in dataclasses.fields(value)
            if f.name.lower() not in drop
        }
        return {"__ar_dc__": f"{cls.__module__}.{cls.__qualname__}", "fields": fields_dict}
    if _is_pydantic_model(value):
        cls = type(value)
        fields_dict = {
            name: normalize_for_hash(getattr(value, name), drop, _depth + 1)
            for name in cls.model_fields
            if name.lower() not in drop
        }
        extra = getattr(value, "model_extra", None)
        if isinstance(extra, dict):
            for k, v in extra.items():
                if str(k).lower() not in drop:
                    fields_dict[str(k)] = normalize_for_hash(v, drop, _depth + 1)
        return {"__ar_pydantic__": f"{cls.__module__}.{cls.__qualname__}", "fields": fields_dict}

    # Explicit replay identity hook for stateful classes (e.g. tenant clients).
    replay_key_fn = getattr(value, "__replay_key__", None)
    if callable(replay_key_fn):
        cls = type(value)
        return {
            "__ar_obj__": f"{cls.__module__}.{cls.__qualname__}",
            "key": normalize_for_hash(replay_key_fn(), drop, _depth + 1),
        }

    # Generic object identity: distinguish by class + instance state (never bare str()!).
    cls = type(value)
    state: dict[str, Any] = {}
    if hasattr(value, "__dict__") and isinstance(value.__dict__, dict):
        state.update({str(k): normalize_for_hash(v, drop, _depth + 1) for k, v in sorted(value.__dict__.items()) if str(k).lower() not in drop})
    slots = getattr(cls, "__slots__", ())
    if isinstance(slots, str):
        slots = (slots,)
    for slot in slots:
        if slot not in ("__dict__", "__weakref__") and hasattr(value, slot) and slot.lower() not in drop:
            state[slot] = normalize_for_hash(getattr(value, slot), drop, _depth + 1)
    if state:
        return {"__ar_obj__": f"{cls.__module__}.{cls.__qualname__}", "state": state}
    return {"__ar_obj__": f"{cls.__module__}.{cls.__qualname__}", "repr": repr(value)}


def canonical_hash(
    name: str,
    input_data: Any,
    *,
    volatile_keys: set[str] | frozenset[str] | None = None,
) -> str:
    """Hash raw normalized input *before* redaction, without storing any secret.

    Set `AGENT_REPLAY_HASH_KEY` to enable HMAC-SHA256 keying (recommended when inputs
    may include low-entropy secrets such as PINs or short passwords).
    """
    payload = {
        "name": name,
        "input": normalize_for_hash(input_data, volatile_keys=volatile_keys),
    }
    raw = _canonical_json(payload).encode("utf-8")
    hash_key = os.environ.get("AGENT_REPLAY_HASH_KEY", "")
    if hash_key:
        digest = hmac.new(hash_key.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    else:
        digest = hashlib.sha256(raw).hexdigest()
    return digest[:16]


def prompt_cache_key(*parts: Any) -> str:
    raw = _canonical_json(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
