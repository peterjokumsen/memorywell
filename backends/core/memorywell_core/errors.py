"""Domain exceptions shared by MemoryWell backend modules."""

from __future__ import annotations


class InvalidOperationError(RuntimeError):
    """Operation cannot proceed in the current configuration or state."""
