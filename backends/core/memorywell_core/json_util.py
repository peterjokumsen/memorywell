"""JSON helpers for document-shaped payloads."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from .errors import InvalidOperationError


def read_string(document: Mapping[str, Any] | None, key: str) -> str | None:
    if not isinstance(document, Mapping):
        return None
    value = document.get(key)
    return value if isinstance(value, str) else None


def read_any_string(document: Mapping[str, Any] | None, *keys: str) -> str | None:
    for key in keys:
        value = read_string(document, key)
        if value is not None:
            return value
    return None


def parse_object(body: str | None, message_name: str) -> Any:
    if body is None or not body.strip():
        raise InvalidOperationError(f"{message_name} message body is empty.")
    return json.loads(body)


def parse_json_object(body: str | None, message_name: str) -> dict[str, Any]:
    if body is None or not body.strip():
        raise InvalidOperationError(f"{message_name} message body is empty.")
    parsed = json.loads(body)
    if not isinstance(parsed, dict):
        raise InvalidOperationError(f"{message_name} message body must be a JSON object.")
    return parsed


def compact_json(payload: Any) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def read_number(document: Mapping[str, Any] | None, key: str) -> float | None:
    if not isinstance(document, Mapping):
        return None
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)
