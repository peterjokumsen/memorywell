"""Persistence layer exports (loaded lazily to keep cold starts small)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .documents import (
        CosmosConfiguration,
        CosmosDocumentStore,
        DocumentContainers,
        IConditionalDocumentStore,
        IDocumentStore,
        InMemoryDocumentStore,
        create_document_async,
        mutate_document_async,
    )
    from .memory import (
        CosmosMemoryStore,
        IMemoryRepository,
        IMemoryStore,
        InMemoryMemoryStore,
        MemoryDocument,
        MemoryRepository,
        apply_memory_updates,
    )
    from .uuid5 import Uuid5

_LAZY_MODULES: dict[str, tuple[str, ...]] = {
    ".documents": (
        "CosmosConfiguration",
        "CosmosDocumentStore",
        "DocumentContainers",
        "IConditionalDocumentStore",
        "IDocumentStore",
        "InMemoryDocumentStore",
        "create_document_async",
        "mutate_document_async",
    ),
    ".memory": (
        "CosmosMemoryStore",
        "IMemoryRepository",
        "IMemoryStore",
        "InMemoryMemoryStore",
        "MemoryDocument",
        "MemoryRepository",
        "apply_memory_updates",
    ),
    ".uuid5": ("Uuid5",),
}
_EXPORT_MODULES = {
    export: module_name for module_name, exports in _LAZY_MODULES.items() for export in exports
}

__all__ = [
    "apply_memory_updates",
    "CosmosConfiguration",
    "CosmosDocumentStore",
    "CosmosMemoryStore",
    "create_document_async",
    "DocumentContainers",
    "IConditionalDocumentStore",
    "IDocumentStore",
    "IMemoryRepository",
    "IMemoryStore",
    "InMemoryDocumentStore",
    "InMemoryMemoryStore",
    "MemoryDocument",
    "MemoryRepository",
    "mutate_document_async",
    "Uuid5",
]


def __getattr__(name: str) -> Any:
    module_name = _EXPORT_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
