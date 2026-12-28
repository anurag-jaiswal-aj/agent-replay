from __future__ import annotations

import base64
import dataclasses
import decimal
import enum
import hashlib
import hmac
import inspect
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
    r"(?:^key$|^apikey$|api[_-]?key|secret|password|passwd|authorization|credential|private[_-]?key|"
    r"(?:access|refresh|auth|id|session|bearer|github|slack|csrf|api|x-amz-security)[_-]?token|"
    r"^token$|^auth$|^sig$|^signature$|^x-amz-signature$|^x-goog-signature$)",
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

_URL_DELIMITERS = frozenset(" \t\r\n\"'<>()[]{},;")
_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_MEMORY_ADDR_RE = re.compile(r" at 0x[0-9a-fA-F]+>")


def _is_valid_scheme(scheme: str) -> bool:
    if not scheme:
        return False
    first = scheme[0]
    if not ("a" <= first <= "z" or "A" <= first <= "Z"):
        return False
    return all(ch in _SCHEME_CHARS for ch in scheme)


def _redact_url_kv_pairs(segment: str) -> str:
    if not segment or "=" not in segment:
        return segment
    parts = segment.split("&")
    changed = False
    out: list[str] = []
    for part in parts:
        eq = part.find("=")
        if eq > 0:
            key = part[:eq]
            if SENSITIVE_QUERY_PARAM_PATTERN.search(key):
                out.append(f"{key}=[REDACTED]")
                changed = True
                continue
        out.append(part)
    return "&".join(out) if changed else segment


def _redact_urls(text: str) -> str:
    """Redact URL userinfo passwords/tokens (including `@`), query params, and fragment params in O(n)."""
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

        # Walk back linearly to find scheme start (':' excluded from _SCHEME_CHARS).
        s_start = sep
        while s_start > cursor and text[s_start - 1] in _SCHEME_CHARS:
            s_start -= 1
        scheme = text[s_start:sep]
        if not _is_valid_scheme(scheme):
            pos = sep + 3
            continue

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
            if colon_idx == -1 or colon_idx == len(userinfo) - 1:
                # Token-only userinfo (`https://secret@host` or `https://secret:@host`).
                if userinfo:
                    new_authority = f"[REDACTED]@{hostport}"
            else:
                new_authority = f"{userinfo[:colon_idx]}:[REDACTED]@{hostport}"

        tail = text[auth_end:tok_end]
        new_tail = tail
        q_idx = tail.find("?")
        h_idx = tail.find("#")
        if q_idx != -1 and (h_idx == -1 or q_idx < h_idx):
            q_end = h_idx if h_idx != -1 else len(tail)
            redacted_q = _redact_url_kv_pairs(tail[q_idx + 1 : q_end])
            frag_part = tail[q_end:]
            if h_idx != -1:
                red_frag = _redact_url_kv_pairs(tail[h_idx + 1 :])
                frag_part = f"#{red_frag}"
            candidate_tail = f"{tail[: q_idx + 1]}{redacted_q}{frag_part}"
            if candidate_tail != tail:
                new_tail = candidate_tail
        elif h_idx != -1:
            red_frag = _redact_url_kv_pairs(tail[h_idx + 1 :])
            if red_frag != tail[h_idx + 1 :]:
                new_tail = f"{tail[: h_idx + 1]}{red_frag}"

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
    """Scrub URL credentials, secret query/fragment parameters, and known token formats from text."""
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


def _collect_all_slots(cls: type) -> list[str]:
    slots: list[str] = []
    seen_slots: set[str] = set()
    for base in cls.__mro__:
        raw = base.__dict__.get("__slots__", ())
        if isinstance(raw, str):
            raw = (raw,)
        for slot in raw:
            if slot not in ("__dict__", "__weakref__") and slot not in seen_slots:
                seen_slots.add(slot)
                slots.append(slot)
    return slots


def _scrub_impl(value: Any, _depth: int, _seen: set[int]) -> tuple[Any, bool]:
    if _depth > 32:
        return "[TRUNCATED_DEPTH]", True
    if value is None or isinstance(value, (bool, int, float)):
        return value, False
    if isinstance(value, enum.Enum):
        return _scrub_impl(value.value, _depth + 1, _seen)
    if isinstance(value, str):
        s = scrub_text(value)
        return s, s != value
    if isinstance(value, bytes):
        decoded = value.decode("utf-8", errors="ignore")
        if scrub_text(decoded) != decoded:
            return "[REDACTED_BYTES]", True
        if decoded:
            try:
                parsed = json.loads(decoded)
            except Exception:
                parsed = None
            if parsed is not None and _scrub_impl(parsed, _depth + 1, _seen)[1]:
                return "[REDACTED_BYTES]", True
        return scrub_text(repr(value)), False

    vid = id(value)
    if isinstance(value, (dict, list, tuple, set, frozenset)) or dataclasses.is_dataclass(value) or _is_pydantic_model(value):
        if vid in _seen:
            return "[CYCLE]", False
        _seen.add(vid)
    else:
        vid = -1

    try:
        if isinstance(value, dict):
            cleaned: dict[Any, Any] = {}
            redacted = False
            for k, v in value.items():
                if SENSITIVE_KEY_PATTERN.search(str(k)):
                    if v != "[REDACTED]":
                        redacted = True
                    cleaned[k] = "[REDACTED]"
                else:
                    sv, sr = _scrub_impl(v, _depth + 1, _seen)
                    if sr:
                        redacted = True
                    cleaned[k] = sv
            return cleaned, redacted
        if isinstance(value, (list, tuple, set, frozenset)):
            items: list[Any] = []
            redacted = False
            for item in value:
                si, sr = _scrub_impl(item, _depth + 1, _seen)
                if sr:
                    redacted = True
                items.append(si)
            return items, redacted
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            fields_dict = {f.name: getattr(value, f.name) for f in dataclasses.fields(value) if hasattr(value, f.name)}
            return _scrub_impl(fields_dict, _depth + 1, _seen)
        if _is_pydantic_model(value):
            data = {name: getattr(value, name) for name in type(value).model_fields if hasattr(value, name)}
            extra = getattr(value, "model_extra", None)
            if isinstance(extra, dict):
                data.update(extra)
            return _scrub_impl(data, _depth + 1, _seen)
        s = scrub_text(str(value))
        return s, s != str(value)
    finally:
        if vid != -1:
            _seen.discard(vid)


def scrub_data(value: Any, _depth: int = 0) -> Any:
    """Recursively scrub secrets and credentials before persisting or sending to a judge."""
    out, _ = _scrub_impl(value, _depth, set())
    return out


def scrub_with_flag(value: Any) -> tuple[Any, bool]:
    """Scrub `value` and return `(scrubbed, did_redact)` across dicts, dataclasses, Pydantic, sets, and strings."""
    return _scrub_impl(value, 0, set())


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)


def normalize_for_hash(
    value: Any,
    volatile_keys: set[str] | frozenset[str] | None = None,
    _depth: int = 0,
    _seen: set[int] | None = None,
    *,
    strict_objects: bool = False,
) -> Any:
    """Deterministically normalize Python values for hashing.

    - By default NO keys are dropped (explicit `volatile_keys` opt-in only).
    - `Enum` (including `IntEnum`/`StrEnum`) is checked BEFORE `(bool, int, float, str)`.
    - Inherited `__slots__` across the full MRO are included.
    - Cyclic graphs terminate safely without exponential blowup.
    - Callables hash by `module.qualname` instead of memory address.
    - User dicts containing `"__ar_*"` keys are escaped so they cannot collide with internal tags.
    """
    if _depth > 24:
        return {"__ar_truncated__": True}
    drop = {k.lower() for k in (volatile_keys if volatile_keys is not None else VOLATILE_KEYS)}
    seen = _seen if _seen is not None else set()

    # Check Enum FIRST so StrEnum / IntEnum never collide with raw str / int!
    if isinstance(value, enum.Enum):
        cls = type(value)
        return {
            "__ar_enum__": f"{cls.__module__}.{cls.__qualname__}",
            "value": normalize_for_hash(value.value, drop, _depth + 1, seen, strict_objects=strict_objects),
        }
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
    if isinstance(value, type):
        return {"__ar_cls__": f"{value.__module__}.{value.__qualname__}"}
    if inspect.ismethod(value) and not hasattr(value, "__replay_key__"):
        return {
            "__ar_method__": f"{getattr(value, '__module__', '')}.{value.__qualname__}",
            "self": normalize_for_hash(value.__self__, drop, _depth + 1, seen, strict_objects=strict_objects),
        }
    if callable(value) and not hasattr(value, "__replay_key__") and hasattr(value, "__qualname__"):
        return {"__ar_fn__": f"{getattr(value, '__module__', '')}.{value.__qualname__}"}

    vid = id(value)
    if vid in seen:
        return {"__ar_cycle__": True}
    seen.add(vid)
    try:
        if isinstance(value, dict):
            items = sorted(
                value.items(),
                key=lambda kv: _canonical_json(normalize_for_hash(kv[0], drop, _depth + 1, seen, strict_objects=strict_objects)),
            )
            if all(type(k) is str for k, _ in items):
                out_dict = {
                    k: normalize_for_hash(v, drop, _depth + 1, seen, strict_objects=strict_objects)
                    for k, v in items
                    if k.lower() not in drop
                }
                if any(k.startswith("__ar_") for k in out_dict):
                    return {"__ar_raw_dict__": out_dict}
                return out_dict
            return {
                "__ar_dict__": [
                    [
                        normalize_for_hash(k, drop, _depth + 1, seen, strict_objects=strict_objects),
                        normalize_for_hash(v, drop, _depth + 1, seen, strict_objects=strict_objects),
                    ]
                    for k, v in items
                    if not (type(k) is str and k.lower() in drop)
                ]
            }
        if isinstance(value, list):
            return [normalize_for_hash(item, drop, _depth + 1, seen, strict_objects=strict_objects) for item in value]
        if isinstance(value, tuple):
            return {"__ar_tuple__": [normalize_for_hash(item, drop, _depth + 1, seen, strict_objects=strict_objects) for item in value]}
        if isinstance(value, (set, frozenset)):
            tag = "__ar_frozenset__" if isinstance(value, frozenset) else "__ar_set__"
            encoded = [
                _canonical_json(normalize_for_hash(item, drop, _depth + 1, seen, strict_objects=strict_objects))
                for item in value
            ]
            return {tag: sorted(encoded)}
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            cls = type(value)
            fields_dict = {
                f.name: normalize_for_hash(getattr(value, f.name), drop, _depth + 1, seen, strict_objects=strict_objects)
                for f in dataclasses.fields(value)
                if f.name.lower() not in drop and hasattr(value, f.name)
            }
            return {"__ar_dc__": f"{cls.__module__}.{cls.__qualname__}", "fields": fields_dict}
        if _is_pydantic_model(value):
            cls = type(value)
            fields_dict = {
                name: normalize_for_hash(getattr(value, name), drop, _depth + 1, seen, strict_objects=strict_objects)
                for name in cls.model_fields
                if name.lower() not in drop and hasattr(value, name)
            }
            extra = getattr(value, "model_extra", None)
            if isinstance(extra, dict):
                for k, v in extra.items():
                    if str(k).lower() not in drop:
                        fields_dict[str(k)] = normalize_for_hash(v, drop, _depth + 1, seen, strict_objects=strict_objects)
            return {"__ar_pydantic__": f"{cls.__module__}.{cls.__qualname__}", "fields": fields_dict}

        replay_key_fn = getattr(value, "__replay_key__", None)
        if callable(replay_key_fn):
            cls = type(value)
            return {
                "__ar_obj__": f"{cls.__module__}.{cls.__qualname__}",
                "key": normalize_for_hash(replay_key_fn(), drop, _depth + 1, seen, strict_objects=strict_objects),
            }

        cls = type(value)
        state: dict[str, Any] = {}
        if hasattr(value, "__dict__") and isinstance(value.__dict__, dict):
            state.update(
                {
                    str(k): normalize_for_hash(v, drop, _depth + 1, seen, strict_objects=strict_objects)
                    for k, v in sorted(value.__dict__.items())
                    if str(k).lower() not in drop
                }
            )
        for slot in _collect_all_slots(cls):
            if hasattr(value, slot) and slot.lower() not in drop:
                state[slot] = normalize_for_hash(getattr(value, slot), drop, _depth + 1, seen, strict_objects=strict_objects)
        if state:
            return {"__ar_obj__": f"{cls.__module__}.{cls.__qualname__}", "state": state}

        r = repr(value)
        if _MEMORY_ADDR_RE.search(r):
            if strict_objects:
                from .exceptions import UnreplayableValueError

                raise UnreplayableValueError(
                    f"Cannot deterministically hash '{cls.__module__}.{cls.__qualname__}' "
                    "(default object repr contains a memory address). Implement __replay_key__(self)."
                )
            return {"__ar_obj__": f"{cls.__module__}.{cls.__qualname__}", "unhashable": True}
        return {"__ar_obj__": f"{cls.__module__}.{cls.__qualname__}", "repr": r}
    finally:
        seen.discard(vid)


def canonical_hash(
    name: str,
    input_data: Any,
    *,
    volatile_keys: set[str] | frozenset[str] | None = None,
    strict_objects: bool = False,
) -> str:
    """Hash raw normalized input *before* redaction, without storing any secret.

    Set `AGENT_REPLAY_HASH_KEY` to enable HMAC-SHA256 keying (recommended when inputs
    may include low-entropy secrets such as PINs or short passwords).
    """
    payload = {
        "name": name,
        "input": normalize_for_hash(input_data, volatile_keys=volatile_keys, strict_objects=strict_objects),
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
