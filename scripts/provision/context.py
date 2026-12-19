"""Immutable runtime context shared by the provisioning layers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RunContext:
    """Runtime flags threaded from ``cli`` down to ``azure_helpers``.

    Keeping this in a leaf module lets both ``state`` and ``azure_helpers``
    depend on it without importing each other.
    """

    yes: bool = False
    dry_run: bool = False
    ignore_cache: bool = False
