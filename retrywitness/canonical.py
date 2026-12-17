"""Restricted portable canonical JSON parsing, serialization, and SHA-256 hashing."""

from __future__ import annotations

import hashlib
import json
from typing import Any

MAX_JSON_BYTES = 262_144  # 256 KiB
MAX_JSON_DEPTH = 32
MAX_SAFE_INT = (1 << 53) - 1
MIN_SAFE_INT = -((1 << 53) - 1)


class CanonicalJsonError(ValueError):
    """Raised when JSON input or a Python value violates the canonical JSON contract."""


def _reject_float(token: str) -> Any:
    raise CanonicalJsonError(f"Floating-point values are not permitted: {token!r}")


def _reject_constant(token: str) -> Any:
    raise CanonicalJsonError(f"Non-finite JSON constants are not permitted: {token!r}")


def _parse_safe_int(token: str) -> int:
    if token == "-0":
        raise CanonicalJsonError("Negative-zero token '-0' is not permitted")
    val = int(token)
    if val < MIN_SAFE_INT or val > MAX_SAFE_INT:
        raise CanonicalJsonError(f"Integer {val} is outside JS safe-integer range")
    return val


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise CanonicalJsonError(f"Duplicate JSON object key: {k!r}")
        obj[k] = v
    return obj


def _validate_string(s: str) -> str:
    try:
        s.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise CanonicalJsonError(f"Invalid Unicode surrogate in string: {exc}") from exc
    return s


def parse_canonical_json(raw: str) -> Any:
    """Parse a raw JSON string under strict canonical JSON and resource limits."""
    if not isinstance(raw, str):
        raise CanonicalJsonError("Input must be a string")
    raw_bytes = raw.encode("utf-8", errors="strict")
    if len(raw_bytes) > MAX_JSON_BYTES:
        raise CanonicalJsonError(f"JSON input exceeds {MAX_JSON_BYTES} bytes")
    try:
        parsed = json.loads(
            raw,
            object_pairs_hook=_reject_duplicate_keys,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
            parse_int=_parse_safe_int,
        )
    except CanonicalJsonError:
        raise
    except (json.JSONDecodeError, ValueError, UnicodeEncodeError) as exc:
        raise CanonicalJsonError(f"Invalid JSON: {exc}") from exc
    # Validate depth and string surrogates on the parsed structure
    canonicalize_value(parsed)
    return parsed


def canonicalize_value(value: Any, *, _depth: int = 0) -> str:
    """Serialize a Python value into restricted canonical JSON (UTF-8, no whitespace)."""
    if _depth > MAX_JSON_DEPTH:
        raise CanonicalJsonError(f"JSON nesting exceeds maximum depth of {MAX_JSON_DEPTH}")
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        if value < MIN_SAFE_INT or value > MAX_SAFE_INT:
            raise CanonicalJsonError(f"Integer {value} is outside JS safe-integer range")
        return str(value)
    if isinstance(value, float):
        raise CanonicalJsonError(f"Floating-point values are not permitted: {value!r}")
    if isinstance(value, str):
        _validate_string(value)
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        items = ",".join(canonicalize_value(item, _depth=_depth + 1) for item in value)
        return f"[{items}]"
    if isinstance(value, dict):
        parts: list[str] = []
        for k, v in sorted(value.items(), key=lambda kv: kv[0]):
            if not isinstance(k, str):
                raise CanonicalJsonError(f"Object keys must be strings, got {type(k).__name__}")
            _validate_string(k)
            key_json = json.dumps(k, ensure_ascii=False)
            val_json = canonicalize_value(v, _depth=_depth + 1)
            parts.append(f"{key_json}:{val_json}")
        return "{" + ",".join(parts) + "}"
    raise CanonicalJsonError(f"Unsupported type for canonical JSON: {type(value).__name__}")


def sha256_digest(canonical_str: str) -> str:
    """Return 'sha256:<hex>' for a canonical JSON string."""
    digest = hashlib.sha256(canonical_str.encode("utf-8", errors="strict")).hexdigest()
    return f"sha256:{digest}"


def canonical_digest(value: Any) -> str:
    """Canonicalize a value and return its SHA-256 digest."""
    return sha256_digest(canonicalize_value(value))
