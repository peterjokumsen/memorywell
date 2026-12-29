"""Adapters exposing BFF entity store through Core persistence contracts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from memorywell_core.errors import InvalidOperationError

if TYPE_CHECKING:
    from memorywell_core.persistence import MemoryDocument

from .store import BffCosmosStoreDefaults, CosmosEntityStore, InMemoryBffCosmosStore


class BffMemoryStore:
    def __init__(self, store: Any) -> None:
        self._store = store

    async def upsert_async(self, memory: MemoryDocument) -> MemoryDocument:
        from memorywell_core.persistence import MemoryDocument

        document = memory.to_dict()
        await self._store.upsert_async("memories", document)
        return MemoryDocument.from_dict(document)

    async def create_async(self, memory: MemoryDocument) -> MemoryDocument:
        from memorywell_core.persistence import MemoryDocument

        document = memory.to_dict()
        created = await self._store.create_if_absent_async("memories", document)
        if created:
            return MemoryDocument.from_dict(document)
        existing = await self._store.find_async("memories", memory.id, memory.chronicle_id)
        if existing is None:
            raise InvalidOperationError("Memory already exists but could not be loaded.")
        return MemoryDocument.from_dict(existing)

    async def update_fields_async(
        self,
        memory_id: str,
        chronicle_id: str,
        updates: Mapping[str, Any],
    ) -> MemoryDocument | None:
        from memorywell_core.persistence import MemoryDocument

        def mutate(document: dict[str, Any]) -> dict[str, Any]:
            document.update(updates)
            return document

        document = await self._store.mutate_entity_async(
            "memories", memory_id, chronicle_id, mutate
        )
        return MemoryDocument.from_dict(document) if document is not None else None

    async def get_async(self, memory_id: str, chronicle_id: str | None) -> MemoryDocument | None:
        from memorywell_core.persistence import MemoryDocument

        document = await self._store.find_async("memories", memory_id, chronicle_id)
        return MemoryDocument.from_dict(document) if document is not None else None

    async def list_async(self, chronicle_id: str) -> list[MemoryDocument]:
        from memorywell_core.persistence import MemoryDocument

        documents = await self._store.list_async("memories", {"chronicleId": chronicle_id})
        memories = []
        for document in documents:
            memory = MemoryDocument.from_dict(document)
            if not memory.is_deleted:
                memories.append(memory)
        return memories


class BffDocumentStore:
    def __init__(self, store: Any) -> None:
        self._store = store

    @property
    def is_configured(self) -> bool:
        return self._store.is_configured

    async def get_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> dict[str, Any] | None:
        return await self._store.find_async(container_name, document_id, partition_key)

    async def list_async(
        self, container_name: str, filters: Mapping[str, str] | None = None
    ) -> list[dict[str, Any]]:
        return await self._store.list_async(container_name, filters or {})

    async def upsert_async(self, container_name: str, document: dict[str, Any]) -> None:
        await self._store.upsert_async(container_name, document)

    async def mutate_document_async(
        self,
        container_name: str,
        document_id: str,
        partition_key: str | None,
        mutator: Any,
        max_attempts: int = 5,
    ) -> dict[str, Any] | None:
        return await self._store.mutate_entity_async(
            container_name,
            document_id,
            partition_key,
            mutator,
            max_attempts,
        )

    async def try_create_async(self, container_name: str, document: dict[str, Any]) -> bool:
        return await self._store.create_if_absent_async(container_name, document)

    async def delete_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> None:
        await self._store.delete_async(container_name, document_id, partition_key)


def create_bff_store(settings: Any, in_memory_flag: str | None = None) -> Any:
    if in_memory_flag is not None and in_memory_flag.strip().lower() == "1":
        return InMemoryBffCosmosStore()
    return CosmosEntityStore(settings)


__all__ = [
    "BffCosmosStoreDefaults",
    "BffDocumentStore",
    "BffMemoryStore",
    "CosmosEntityStore",
    "InMemoryBffCosmosStore",
    "create_bff_store",
]
