"""Lossless JSON-safe value & exception encoding for faithful replay (no pickle/eval)."""
from __future__ import annotations

import base64
import builtins
import dataclasses
import decimal
import enum
import json
import sys
import weakref
from datetime import date, datetime
from typing import Any

from .exceptions import RecordedException, UnreplayableValueError
from .scrubber import SENSITIVE_KEY_PATTERN, scrub_text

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
        if "__ar__" in value:
            return False
        return all(type(k) is str and _is_plain_json(v) for k, v in value.items())
    return False


def _is_pydantic_model(value: Any) -> bool:
    try:
        from pydantic import BaseModel

        return isinstance(value, BaseModel)
    except Exception:
        return False


def encode_replay_value(value: Any) -> tuple[Any | None, str | None, bool]:
    """Return `(typed_envelope_or_none, unreplayable_type_or_none, redacted)`.

    Escapes real user dicts containing `"__ar__"`, preserves `Enum`, `init=False`/frozen
    dataclasses, Pydantic aliases and extra fields, and tracks whether any secret field
    or string was redacted so strict replay never silently hands back `"[REDACTED]"`.
    """
    if _is_plain_json(value):
        return None, None, False

    unreplayable: list[str] = []
    redacted = False

    def _enc(v: Any, depth: int = 0) -> Any:
        nonlocal redacted
        if depth > 20:
            unreplayable.append("RecursionDepthExceeded")
            return None
        if v is None or isinstance(v, (bool, int, float)):
            return v
        if type(v) is str:
            s = scrub_text(v)
            if s != v:
                redacted = True
            return s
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
        if isinstance(v, enum.Enum):
            _register_type(tv)
            return {
                "__ar__": "enum",
                "mod": tv.__module__,
                "qual": tv.__qualname__,
                "v": _enc(v.value, depth + 1),
            }
        if dataclasses.is_dataclass(v) and not isinstance(v, type):
            _register_type(tv)
            dc_fields: dict[str, Any] = {}
            for f in dataclasses.fields(v):
                if SENSITIVE_KEY_PATTERN.search(f.name):
                    redacted = True
                    dc_fields[f.name] = "[REDACTED]"
                else:
                    dc_fields[f.name] = _enc(getattr(v, f.name), depth + 1)
            return {
                "__ar__": "dataclass",
                "mod": tv.__module__,
                "qual": tv.__qualname__,
                "v": dc_fields,
            }
        if _is_pydantic_model(v):
            _register_type(tv)
            pm_fields: dict[str, Any] = {}
            for name in tv.model_fields:
                if SENSITIVE_KEY_PATTERN.search(name):
                    redacted = True
                    pm_fields[name] = "[REDACTED]"
                else:
                    pm_fields[name] = _enc(getattr(v, name), depth + 1)
            extra = getattr(v, "model_extra", None)
            extra_enc: dict[str, Any] = {}
            if isinstance(extra, dict) and extra:
                for k, val in extra.items():
                    if SENSITIVE_KEY_PATTERN.search(str(k)):
                        redacted = True
                        extra_enc[str(k)] = "[REDACTED]"
                    else:
                        extra_enc[str(k)] = _enc(val, depth + 1)
            env: dict[str, Any] = {
                "__ar__": "pydantic",
                "mod": tv.__module__,
                "qual": tv.__qualname__,
                "v": pm_fields,
            }
            if extra_enc:
                env["extra"] = extra_enc
            return env
        if tv is dict:
            if all(type(k) is str for k in v.keys()):
                inner: dict[str, Any] = {}
                for k, val in v.items():
                    if SENSITIVE_KEY_PATTERN.search(k):
                        redacted = True
                        inner[k] = "[REDACTED]"
                    else:
                        inner[k] = _enc(val, depth + 1)
                if "__ar__" in v:
                    return {"__ar__": "raw_dict", "v": inner}
                return inner
            return {
                "__ar__": "dict",
                "v": [
                    [
                        _enc(k, depth + 1),
                        ("[REDACTED]" if SENSITIVE_KEY_PATTERN.search(str(k)) else _enc(val, depth + 1)),
                    ]
                    for k, val in v.items()
                ],
            }
        unreplayable.append(f"{tv.__module__}.{tv.__qualname__}")
        return None

    encoded = _enc(value)
    if unreplayable:
        return None, unreplayable[0], redacted
    return encoded, None, redacted


def decode_replay_value(span_name: str, metadata: dict[str, Any], raw_output: Any) -> Any:
    """Restore the original Python value stored in a span, or raise `UnreplayableValueError`."""
    bad_type = metadata.get("unreplayable_type")
    if bad_type:
        raise UnreplayableValueError(
            f"Cannot faithfully replay span '{span_name}': recorded return type '{bad_type}' "
            "is not JSON-roundtrippable (use a dict, list, primitive, Enum, dataclass, or Pydantic model)."
        )

    if metadata.get("redacted_output"):
        raise UnreplayableValueError(
            f"Cannot faithfully replay span '{span_name}': recorded output contained redacted "
            "secret fields/values and would return '[REDACTED]' instead of the original data."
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
            if tag == "raw_dict":
                return {k: _dec(v) for k, v in node["v"].items()}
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
            if tag == "enum":
                cls = _resolve_type(node["mod"], node["qual"])
                if cls is None or not issubclass(cls, enum.Enum):
                    raise UnreplayableValueError(
                        f"Cannot restore Enum '{node['mod']}.{node['qual']}' for span '{span_name}'"
                    )
                return cls(_dec(node["v"]))
            if tag == "dict":
                return {_dec(k): _dec(v) for k, v in node["v"]}
            if tag == "dataclass":
                cls = _resolve_type(node["mod"], node["qual"])
                if cls is None or not dataclasses.is_dataclass(cls):
                    raise UnreplayableValueError(
                        f"Cannot restore dataclass '{node['mod']}.{node['qual']}' for span '{span_name}'"
                    )
                # Construct via object.__new__ + object.__setattr__ to handle init=False and frozen fields.
                obj = object.__new__(cls)
                for k, v in node["v"].items():
                    object.__setattr__(obj, k, _dec(v))
                return obj
            if tag == "pydantic":
                cls = _resolve_type(node["mod"], node["qual"])
                if cls is None:
                    raise UnreplayableValueError(
                        f"Cannot restore Pydantic model '{node['mod']}.{node['qual']}' for span '{span_name}'"
                    )
                field_values = {k: _dec(v) for k, v in node["v"].items()}
                extra_values = {k: _dec(v) for k, v in (node.get("extra") or {}).items()}
                if extra_values:
                    field_values.update(extra_values)
                try:
                    return cls.model_validate(field_values, by_name=True)
                except TypeError:
                    # Fallback for older Pydantic v2 releases without by_name=True.
                    return cls.model_construct(_fields_set=set(node["v"].keys()), **field_values)
            return {k: _dec(v) for k, v in node.items()}
        return node

    return _dec(envelope)


def encode_exception(exc: BaseException) -> dict[str, Any]:
    """Encode exception class, args, message (scrubbed), and key attributes faithfully."""
    cls = type(exc)
    _register_type(cls)
    safe_msg = scrub_text(str(exc))
    args_enc: list[Any] = []
    for arg in exc.args:
        env, bad, _ = encode_replay_value(arg)
        if bad is not None:
            args_enc.append(scrub_text(str(arg)))
        elif env is not None:
            args_enc.append(env)
        else:
            args_enc.append(scrub_text(arg) if isinstance(arg, str) else arg)

    info: dict[str, Any] = {
        "module": cls.__module__,
        "qualname": cls.__qualname__,
        "message": safe_msg,
        "args": args_enc,
    }
    if isinstance(exc, json.JSONDecodeError):
        info["json_decode"] = {
            "msg": scrub_text(exc.msg),
            "doc": scrub_text(exc.doc),
            "pos": exc.pos,
        }
    elif isinstance(exc, OSError):
        info["os_error"] = {
            "errno": exc.errno,
            "strerror": scrub_text(exc.strerror) if exc.strerror is not None else None,
            "filename": scrub_text(str(exc.filename)) if exc.filename is not None else None,
        }
    if getattr(exc, "__dict__", None):
        attrs: dict[str, Any] = {}
        for k, v in exc.__dict__.items():
            if SENSITIVE_KEY_PATTERN.search(str(k)):
                attrs[k] = "[REDACTED]"
                continue
            env, bad, _ = encode_replay_value(v)
            if bad is not None:
                attrs[k] = scrub_text(str(v))
            elif env is not None:
                attrs[k] = env
            else:
                attrs[k] = scrub_text(v) if isinstance(v, str) else v
        if attrs:
            info["attrs"] = attrs
    return info


def _decode_simple(node: Any) -> Any:
    if node is None or isinstance(node, (bool, int, float, str)):
        return node
    if type(node) is list:
        return [_decode_simple(x) for x in node]
    if type(node) is dict:
        tag = node.get("__ar__")
        if tag in ("raw_dict", "tuple", "set", "frozenset", "bytes", "datetime", "date", "decimal", "enum", "dict", "dataclass", "pydantic"):
            try:
                return decode_replay_value("exception_arg", {"typed_output": node}, None)
            except Exception:
                return node
        return {k: _decode_simple(v) for k, v in node.items()}
    return node


def reconstruct_exception(metadata: dict[str, Any], fallback_error: str) -> BaseException:
    info = metadata.get("recorded_exception")
    if not isinstance(info, dict):
        if ": " in fallback_error:
            exc_name, msg = fallback_error.split(": ", 1)
        else:
            exc_name, msg = "RuntimeError", fallback_error
        mod_name = "builtins"
        raw_args: list[Any] | None = None
        attrs: dict[str, Any] = {}
        os_info = None
        json_info = None
    else:
        mod_name = str(info.get("module") or "builtins")
        exc_name = str(info.get("qualname") or "RuntimeError")
        msg = str(info.get("message") or "")
        raw_args = info.get("args") if isinstance(info.get("args"), list) else None
        attrs = info.get("attrs") if isinstance(info.get("attrs"), dict) else {}
        os_info = info.get("os_error") if isinstance(info.get("os_error"), dict) else None
        json_info = info.get("json_decode") if isinstance(info.get("json_decode"), dict) else None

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
        args = tuple(_decode_simple(a) for a in raw_args) if raw_args is not None else (msg,)
        inst: BaseException | None = None
        try:
            if issubclass(cls, json.JSONDecodeError) and json_info is not None:
                inst = cls(str(json_info["msg"]), str(json_info["doc"]), int(json_info["pos"]))
            elif issubclass(cls, OSError) and os_info is not None and os_info.get("errno") is not None:
                if os_info.get("filename") is not None:
                    inst = cls(os_info["errno"], os_info.get("strerror") or "", os_info["filename"])
                else:
                    inst = cls(os_info["errno"], os_info.get("strerror") or "")
            else:
                inst = cls(*args)
        except Exception:
            try:
                inst = BaseException.__new__(cls)
                inst.args = args
            except Exception:
                inst = None
        if inst is not None:
            for k, v in attrs.items():
                try:
                    setattr(inst, k, _decode_simple(v))
                except Exception:
                    pass
            return inst

    return RecordedException(exc_name, msg)
