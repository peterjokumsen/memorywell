"""Lightweight deterministic alias normalization and validation rules."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def normalize_display_aliases(token: Any) -> dict[str, str]:
    aliases: dict[str, str] = {}
    if isinstance(token, str):
        alias = token.strip()
        if alias:
            aliases["*"] = alias
        return aliases
    if isinstance(token, Mapping):
        for key, value in token.items():
            if not isinstance(value, str):
                continue
            alias = value.strip()
            if alias:
                aliases[str(key)] = alias
    return aliases


def display_alias_for(token: Any, chronicle_id: str) -> str | None:
    aliases = normalize_display_aliases(token)
    for key in (chronicle_id, "*"):
        alias = aliases.get(key)
        if alias:
            return alias
    return next(iter(aliases.values()), None)


def validate_alias(
    requested: str,
    existing: set[str],
    own_current: str | None = None,
) -> tuple[bool, str]:
    if not requested or not requested.strip():
        return False, "empty"
    if requested in existing and requested != own_current:
        return False, "not-unique"
    if len(requested) > 40:
        return False, "too-long"
    if requested != own_current and requested in existing:
        return False, "conflict"
    return True, "ok"
