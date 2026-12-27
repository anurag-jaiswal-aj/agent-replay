"""Lossless JSON-safe value & exception encoding for faithful replay (no pickle/eval)."""
from __future__ import annotations

import base64
import builtins
import dataclasses
import decimal
import sys
import weakref
from datetime import date, datetime
from typing import Any

from .exceptions import RecordedException, UnreplayableValueError
from .scrubber import SENSITIVE_KEY_PATTERN, scrub_data

# Weak references to same-process local classes (e.g. dataclasses defined inside functions)
# so tests/scripts round-trip faithfully without pickle or memory leaks.
_LOCAL_TYPES: "weakref.WeakValueDictionary[tuple[str, str], type]" = weakref.WeakValueDictionary()


def _register_type(cls: type) -> None:
    try:
        _LOCAL_TYPES[(cls.__module__, cls.__qualname__)] = cls
    except TypeError:
        pass


def _resolve_type(module_name: str, qualname: str) -> type | None:
    cached = _LOCAL_TYPES.get((module_name, qualname))
    if cached is not None:
        return cached
    if "<locals>" in qualname:
        return None
    mod = sys.modules.get(module_name)
    if mod is None:
        return None
    obj: Any = mod
    for part in qualname.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    return obj if isinstance(obj, type) else None


def _is_plain_json(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if type(value) is list:
        return all(_is_plain_json(item) for item in value)
    if type(value) is dict:
        return all(type(k) is str and _is_plain_json(v) for k, v in value.items())
    return False


def _is_pydantic_model(value: Any) -> bool:
    try:
        from pydantic import BaseModel

        return isinstance(value, BaseModel)
    except Exception:
        return False


def encode_replay_value(value: Any) -> tuple[Any | None, str | None]:
    """Return `(typed_envelope_or_none, unreplayable_type_or_none)`.

    Returns `(None, None)` when `value` is already plain JSON and needs no envelope.
    Raises nothing during recording; sets `unreplayable_type` when an opaque object
    cannot be losslessly restored, so strict replay fails loudly instead of returning a string.
    """
    if _is_plain_json(value):
        return None, None

    unreplayable: list[str] = []

    def _enc(v: Any, depth: int = 0) -> Any:
        if depth > 20:
            unreplayable.append("RecursionDepthExceeded")
            return None
        if v is None or isinstance(v, (bool, int, float, str)):
            return scrub_data(v) if isinstance(v, str) else v
        tv = type(v)
        if tv is list:
            return [_enc(x, depth + 1) for x in v]
        if tv is tuple:
            return {"__ar__": "tuple", "v": [_enc(x, depth + 1) for x in v]}
        if tv is set:
            return {"__ar__": "set", "v": [_enc(x, depth + 1) for x in v]}
        if tv is frozenset:
            return {"__ar__": "frozenset", "v": [_enc(x, depth + 1) for x in v]}
        if tv is bytes:
            return {"__ar__": "bytes", "v": base64.b64encode(v).decode("ascii")}
        if tv is datetime:
            return {"__ar__": "datetime", "v": v.isoformat()}
        if tv is date:
            return {"__ar__": "date", "v": v.isoformat()}
        if tv is decimal.Decimal:
            return {"__ar__": "decimal", "v": str(v)}
        if dataclasses.is_dataclass(v) and not isinstance(v, type):
            _register_type(tv)
            return {
                "__ar__": "dataclass",
                "mod": tv.__module__,
                "qual": tv.__qualname__,
                "v": {f.name: _enc(getattr(v, f.name), depth + 1) for f in dataclasses.fields(v)},
            }
        if _is_pydantic_model(v):
            _register_type(tv)
            return {
                "__ar__": "pydantic",
                "mod": tv.__module__,
                "qual": tv.__qualname__,
                "v": {name: _enc(getattr(v, name), depth + 1) for name in tv.model_fields},
            }
        if tv is dict:
            if all(type(k) is str for k in v.keys()):
                return {
                    k: ("[REDACTED]" if SENSITIVE_KEY_PATTERN.search(k) else _enc(val, depth + 1))
                    for k, val in v.items()
                }
            return {"__ar__": "dict", "v": [[_enc(k, depth + 1), _enc(val, depth + 1)] for k, val in v.items()]}
        unreplayable.append(f"{tv.__module__}.{tv.__qualname__}")
        return None

    encoded = _enc(value)
    if unreplayable:
        return None, unreplayable[0]
    return encoded, None


def decode_replay_value(span_name: str, metadata: dict[str, Any], raw_output: Any) -> Any:
    """Restore the original Python value stored in a span, or raise `UnreplayableValueError`."""
    bad_type = metadata.get("unreplayable_type")
    if bad_type:
        raise UnreplayableValueError(
            f"Cannot faithfully replay span '{span_name}': recorded return type '{bad_type}' "
            "is not JSON-roundtrippable (use a dict, list, primitive, dataclass, or Pydantic model)."
        )

    envelope = metadata.get("typed_output")
    if envelope is None:
        return raw_output

    def _dec(node: Any) -> Any:
        if node is None or isinstance(node, (bool, int, float, str)):
            return node
        if type(node) is list:
            return [_dec(x) for x in node]
        if type(node) is dict:
            tag = node.get("__ar__")
            if tag == "tuple":
                return tuple(_dec(x) for x in node["v"])
            if tag == "set":
                return {_dec(x) for x in node["v"]}
            if tag == "frozenset":
                return frozenset(_dec(x) for x in node["v"])
            if tag == "bytes":
                return base64.b64decode(node["v"].encode("ascii"))
            if tag == "datetime":
                return datetime.fromisoformat(node["v"])
            if tag == "date":
                return date.fromisoformat(node["v"])
            if tag == "decimal":
                return decimal.Decimal(node["v"])
            if tag == "dict":
                return {_dec(k): _dec(v) for k, v in node["v"]}
            if tag == "dataclass":
                cls = _resolve_type(node["mod"], node["qual"])
                if cls is None or not dataclasses.is_dataclass(cls):
                    raise UnreplayableValueError(
                        f"Cannot restore dataclass '{node['mod']}.{node['qual']}' for span '{span_name}'"
                    )
                return cls(**{k: _dec(v) for k, v in node["v"].items()})
            if tag == "pydantic":
                cls = _resolve_type(node["mod"], node["qual"])
                if cls is None:
                    raise UnreplayableValueError(
                        f"Cannot restore Pydantic model '{node['mod']}.{node['qual']}' for span '{span_name}'"
                    )
                return cls.model_validate({k: _dec(v) for k, v in node["v"].items()})
            return {k: _dec(v) for k, v in node.items()}
        return node

    return _dec(envelope)


def encode_exception(exc: BaseException) -> dict[str, str]:
    cls = type(exc)
    _register_type(cls)
    return {
        "module": cls.__module__,
        "qualname": cls.__qualname__,
        "message": str(exc),
    }


def reconstruct_exception(metadata: dict[str, Any], fallback_error: str) -> BaseException:
    info = metadata.get("recorded_exception")
    if not isinstance(info, dict):
        if ": " in fallback_error:
            exc_name, msg = fallback_error.split(": ", 1)
        else:
            exc_name, msg = "RuntimeError", fallback_error
        mod_name = "builtins"
    else:
        mod_name = str(info.get("module") or "builtins")
        exc_name = str(info.get("qualname") or "RuntimeError")
        msg = str(info.get("message") or "")

    cls: type | None = None
    if mod_name == "builtins":
        cand = getattr(builtins, exc_name, None)
        if isinstance(cand, type) and issubclass(cand, BaseException):
            cls = cand
    else:
        cand = _resolve_type(mod_name, exc_name)
        if isinstance(cand, type) and issubclass(cand, BaseException):
            cls = cand

    if cls is not None:
        try:
            return cls(msg)
        except Exception:
            pass
    return RecordedException(exc_name, msg)
