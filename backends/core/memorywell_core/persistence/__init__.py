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

_EXPORTS: dict[str, tuple[str, str]] = {
    "AliasProcessingResult": (".processing", "AliasProcessingResult"),
    "AliasRequestedMessageHandler": (".handlers", "AliasRequestedMessageHandler"),
    "AliasUpdatedMessageHandler": (".handlers", "AliasUpdatedMessageHandler"),
    "apply_memory_updates": (".memory", "apply_memory_updates"),
    "ConsumerEventLedger": (".ledger", "ConsumerEventLedger"),
    "ConsumerEventPoisonException": (".ledger", "ConsumerEventPoisonException"),
    "CosmosConfiguration": (".documents", "CosmosConfiguration"),
    "CosmosDocumentStore": (".documents", "CosmosDocumentStore"),
    "CosmosMemoryStore": (".memory", "CosmosMemoryStore"),
    "CosmosVectorQuery": (".documents", "CosmosVectorQuery"),
    "create_document_async": (".documents", "create_document_async"),
    "DigestService": (".processing", "DigestService"),
    "DocumentContainers": (".documents", "DocumentContainers"),
    "EventLeaseHeldException": (".ledger", "EventLeaseHeldException"),
    "GuardianMessageHandler": (".handlers", "GuardianMessageHandler"),
    "GuardianProcessingService": (".processing", "GuardianProcessingService"),
    "IConditionalDocumentStore": (".documents", "IConditionalDocumentStore"),
    "IDocumentStore": (".documents", "IDocumentStore"),
    "IMemoryMirror": (".memory", "IMemoryMirror"),
    "IMemoryRepository": (".memory", "IMemoryRepository"),
    "IMemoryStore": (".memory", "IMemoryStore"),
    "IVectorMemoryStore": (".memory", "IVectorMemoryStore"),
    "InMemoryDocumentStore": (".documents", "InMemoryDocumentStore"),
    "InMemoryMemoryMirror": (".memory", "InMemoryMemoryMirror"),
    "InMemoryMemoryStore": (".memory", "InMemoryMemoryStore"),
    "MemoryChangeFeedProcessor": (".processing", "MemoryChangeFeedProcessor"),
    "MemoryDigestHandler": (".handlers", "MemoryDigestHandler"),
    "MemoryDocument": (".memory", "MemoryDocument"),
    "MemoryProcessingService": (".processing", "MemoryProcessingService"),
    "MemoryRepository": (".memory", "MemoryRepository"),
    "MemoryWriteRequest": (".processing", "MemoryWriteRequest"),
    "MemoryWriterHandler": (".handlers", "MemoryWriterHandler"),
    "mutate_document_async": (".documents", "mutate_document_async"),
    "OwnerReviewMessageHandler": (".handlers", "OwnerReviewMessageHandler"),
    "PostgresConnectionString": (".postgres", "PostgresConnectionString"),
    "PostgresMemoryMirror": (".postgres", "PostgresMemoryMirror"),
    "ReviewFlagDocuments": (".processing", "ReviewFlagDocuments"),
    "Uuid5": (".uuid5", "Uuid5"),
}

__all__ = [
    "AliasProcessingResult",
    "AliasRequestedMessageHandler",
    "AliasUpdatedMessageHandler",
    "apply_memory_updates",
    "ConsumerEventLedger",
    "ConsumerEventPoisonException",
    "CosmosConfiguration",
    "create_document_async",
    "CosmosDocumentStore",
    "CosmosMemoryStore",
    "CosmosVectorQuery",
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
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
