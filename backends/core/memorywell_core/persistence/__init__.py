"""Persistence layer exports (loaded lazily to keep worker cold starts small)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .documents import (
        CosmosConfiguration,
        CosmosDocumentStore,
        CosmosVectorQuery,
        DocumentContainers,
        IConditionalDocumentStore,
        IDocumentStore,
        InMemoryDocumentStore,
        create_document_async,
        mutate_document_async,
    )
    from .handlers import (
        AliasRequestedMessageHandler,
        AliasUpdatedMessageHandler,
        GuardianMessageHandler,
        MemoryDigestHandler,
        MemoryWriterHandler,
        OwnerReviewMessageHandler,
    )
    from .ledger import (
        ConsumerEventLedger,
        ConsumerEventPoisonException,
        EventLeaseHeldException,
    )
    from .memory import (
        CosmosMemoryStore,
        IMemoryMirror,
        IMemoryRepository,
        IMemoryStore,
        InMemoryMemoryMirror,
        InMemoryMemoryStore,
        IVectorMemoryStore,
        MemoryDocument,
        MemoryRepository,
        apply_memory_updates,
    )
    from .postgres import PostgresConnectionString, PostgresMemoryMirror
    from .processing import (
        AliasProcessingResult,
        DigestService,
        GuardianProcessingService,
        MemoryChangeFeedProcessor,
        MemoryProcessingService,
        MemoryWriteRequest,
        ReviewFlagDocuments,
    )
    from .uuid5 import Uuid5

_LAZY_MODULES: dict[str, tuple[str, ...]] = {
    ".documents": (
        "CosmosConfiguration",
        "CosmosDocumentStore",
        "CosmosVectorQuery",
        "DocumentContainers",
        "IConditionalDocumentStore",
        "IDocumentStore",
        "InMemoryDocumentStore",
        "create_document_async",
        "mutate_document_async",
    ),
    ".handlers": (
        "AliasRequestedMessageHandler",
        "AliasUpdatedMessageHandler",
        "GuardianMessageHandler",
        "MemoryDigestHandler",
        "MemoryWriterHandler",
        "OwnerReviewMessageHandler",
    ),
    ".ledger": (
        "ConsumerEventLedger",
        "ConsumerEventPoisonException",
        "EventLeaseHeldException",
    ),
    ".memory": (
        "CosmosMemoryStore",
        "IMemoryMirror",
        "IMemoryRepository",
        "IMemoryStore",
        "IVectorMemoryStore",
        "InMemoryMemoryMirror",
        "InMemoryMemoryStore",
        "MemoryDocument",
        "MemoryRepository",
        "apply_memory_updates",
    ),
    ".postgres": ("PostgresConnectionString", "PostgresMemoryMirror"),
    ".processing": (
        "AliasProcessingResult",
        "DigestService",
        "GuardianProcessingService",
        "MemoryChangeFeedProcessor",
        "MemoryProcessingService",
        "MemoryWriteRequest",
        "ReviewFlagDocuments",
    ),
    ".uuid5": ("Uuid5",),
}
_EXPORT_MODULES = {
    export: module_name for module_name, exports in _LAZY_MODULES.items() for export in exports
}

__all__ = [
    "AliasProcessingResult",
    "AliasRequestedMessageHandler",
    "AliasUpdatedMessageHandler",
    "apply_memory_updates",
    "ConsumerEventLedger",
    "ConsumerEventPoisonException",
    "CosmosConfiguration",
    "CosmosDocumentStore",
    "CosmosMemoryStore",
    "CosmosVectorQuery",
    "create_document_async",
    "DigestService",
    "DocumentContainers",
    "EventLeaseHeldException",
    "GuardianMessageHandler",
    "GuardianProcessingService",
    "IConditionalDocumentStore",
    "IDocumentStore",
    "IMemoryMirror",
    "IMemoryRepository",
    "IMemoryStore",
    "IVectorMemoryStore",
    "InMemoryDocumentStore",
    "InMemoryMemoryMirror",
    "InMemoryMemoryStore",
    "MemoryChangeFeedProcessor",
    "MemoryDigestHandler",
    "MemoryDocument",
    "MemoryProcessingService",
    "MemoryRepository",
    "MemoryWriteRequest",
    "MemoryWriterHandler",
    "mutate_document_async",
    "OwnerReviewMessageHandler",
    "PostgresConnectionString",
    "PostgresMemoryMirror",
    "ReviewFlagDocuments",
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
