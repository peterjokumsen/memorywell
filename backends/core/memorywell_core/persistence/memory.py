"""Memory document, stores and repository using Cosmos/in-memory persistence."""

from __future__ import annotations

import asyncio
import copy
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from azure.core import MatchConditions
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from ..config import Settings
from ..errors import InvalidOperationError
from ..time_util import iso, parse_iso, utc_now
from .documents import CosmosConfiguration


def _string(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"Expected string, got {type(value).__name__}")
    return value


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Expected string or null, got {type(value).__name__}")
    return value


def _boolean(value: Any) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"Expected boolean, got {type(value).__name__}")
    return value


def _date_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    parsed = parse_iso(value if isinstance(value, str) else None)
    return parsed if parsed is not None else utc_now()


def _optional_date_time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ValueError("Expected timestamp string")
    return parse_iso(value)


def _optional_mapping(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("Expected mapping or null")
    return copy.deepcopy(dict(value))


def _optional_string_map(value: Any) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("Expected string mapping or null")
    result: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            continue
        if not isinstance(item, str) or not item.strip():
            continue
        result[key] = item
    return result


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("Expected list of strings")
    return [copy.deepcopy(item) for item in value if isinstance(item, str)]


@dataclass
class MemoryDocument:
    id: str = ""
    household_id: str | None = None
    chronicle_id: str = ""
    contributor_id: str = ""
    alias_at_write_time: str = ""
    author_alias: str = ""
    author_name: str = ""
    author_relation: str = ""
    body: str = ""
    text: str = ""
    topic: str = ""
    milestone: str | None = None
    milestone_chapter: str | None = None
    date: str | None = None
    alias_change_requested: bool = False
    requested_alias: str | None = None
    is_deleted: bool = False
    is_private: bool = False
    source: str = "manual"
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime | None = None
    tags: list[str] = field(default_factory=list)
    photo_url: str | None = None
    photo_media: dict[str, Any] | None = None
    audio_url: str | None = None
    audio_media: dict[str, Any] | None = None
    has_audio: bool = False
    idempotency_evidence: dict[str, str] | None = None

    @property
    def content(self) -> str:
        return self.body if not self.text or not self.text.strip() else self.text

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "householdId": self.household_id,
            "chronicleId": self.chronicle_id,
            "contributorId": self.contributor_id,
            "aliasAtWriteTime": self.alias_at_write_time,
            "authorAlias": self.author_alias,
            "authorName": self.author_name,
            "authorRelation": self.author_relation,
            "body": self.body,
            "text": self.text,
            "topic": self.topic,
            "milestone": self.milestone,
            "milestoneChapter": self.milestone_chapter,
            "date": self.date,
            "aliasChangeRequested": self.alias_change_requested,
            "requestedAlias": self.requested_alias,
            "isDeleted": self.is_deleted,
            "isPrivate": self.is_private,
            "source": self.source,
            "createdAt": iso(self.created_at),
            "updatedAt": iso(self.updated_at) if self.updated_at is not None else None,
            "tags": copy.deepcopy(self.tags),
            "photoUrl": self.photo_url,
            "photoMedia": copy.deepcopy(self.photo_media),
            "audioUrl": self.audio_url,
            "audioMedia": copy.deepcopy(self.audio_media),
            "hasAudio": self.has_audio,
            **(
                {"idempotencyEvidence": copy.deepcopy(self.idempotency_evidence)}
                if self.idempotency_evidence
                else {}
            ),
        }

    @classmethod
    def from_dict(cls, document: Any) -> MemoryDocument:
        if not isinstance(document, Mapping):
            raise ValueError("Memory document must be a mapping")
        return cls(
            id=_string(document.get("id")),
            household_id=_optional_string(document.get("householdId")),
            chronicle_id=_string(document.get("chronicleId")),
            contributor_id=_string(document.get("contributorId")),
            alias_at_write_time=_string(document.get("aliasAtWriteTime")),
            author_alias=_string(document.get("authorAlias")),
            author_name=_string(document.get("authorName")),
            author_relation=_string(document.get("authorRelation")),
            body=_string(document.get("body")),
            text=_string(document.get("text")),
            topic=_string(document.get("topic")),
            milestone=_optional_string(document.get("milestone")),
            milestone_chapter=_optional_string(document.get("milestoneChapter")),
            date=_optional_string(document.get("date")),
            alias_change_requested=_boolean(document.get("aliasChangeRequested")),
            requested_alias=_optional_string(document.get("requestedAlias")),
            is_deleted=_boolean(document.get("isDeleted")),
            is_private=_boolean(document.get("isPrivate")),
            source=_string(document.get("source"), "manual") or "manual",
            created_at=_date_time(document.get("createdAt")),
            updated_at=_optional_date_time(document.get("updatedAt")),
            tags=_string_list(document.get("tags")),
            photo_url=_optional_string(document.get("photoUrl")),
            photo_media=_optional_mapping(document.get("photoMedia")),
            audio_url=_optional_string(document.get("audioUrl")),
            audio_media=_optional_mapping(document.get("audioMedia")),
            has_audio=_boolean(document.get("hasAudio")),
            idempotency_evidence=_optional_string_map(document.get("idempotencyEvidence")),
        )


def clone_memory(memory: MemoryDocument) -> MemoryDocument:
    return MemoryDocument(
        id=memory.id,
        household_id=memory.household_id,
        chronicle_id=memory.chronicle_id,
        contributor_id=memory.contributor_id,
        alias_at_write_time=memory.alias_at_write_time,
        author_alias=memory.author_alias,
        author_name=memory.author_name,
        author_relation=memory.author_relation,
        body=memory.body,
        text=memory.text,
        topic=memory.topic,
        milestone=memory.milestone,
        milestone_chapter=memory.milestone_chapter,
        date=memory.date,
        alias_change_requested=memory.alias_change_requested,
        requested_alias=memory.requested_alias,
        is_deleted=memory.is_deleted,
        is_private=memory.is_private,
        source=memory.source,
        created_at=memory.created_at,
        updated_at=memory.updated_at,
        tags=copy.deepcopy(memory.tags),
        photo_url=memory.photo_url,
        photo_media=copy.deepcopy(memory.photo_media),
        audio_url=memory.audio_url,
        audio_media=copy.deepcopy(memory.audio_media),
        has_audio=memory.has_audio,
        idempotency_evidence=(
            copy.deepcopy(memory.idempotency_evidence) if memory.idempotency_evidence else None
        ),
    )


def apply_memory_updates(memory: MemoryDocument, updates: Mapping[str, Any]) -> MemoryDocument:
    document = memory.to_dict()
    document.update(copy.deepcopy(dict(updates)))
    return MemoryDocument.from_dict(document)


class IMemoryStore(Protocol):
    async def upsert_async(self, memory: MemoryDocument) -> MemoryDocument: ...

    async def create_async(self, memory: MemoryDocument) -> MemoryDocument: ...

    async def get_async(
        self, memory_id: str, chronicle_id: str | None
    ) -> MemoryDocument | None: ...

    async def list_async(self, chronicle_id: str) -> list[MemoryDocument]: ...

    async def update_fields_async(
        self,
        memory_id: str,
        chronicle_id: str,
        updates: Mapping[str, Any],
    ) -> MemoryDocument | None: ...


class IMemoryRepository(Protocol):
    async def save_async(self, memory: MemoryDocument) -> MemoryDocument: ...

    async def update_fields_async(
        self,
        memory_id: str,
        chronicle_id: str,
        updates: Mapping[str, Any],
    ) -> MemoryDocument | None: ...

    async def get_async(
        self, memory_id: str, chronicle_id: str | None = None
    ) -> MemoryDocument | None: ...

    async def list_async(self, chronicle_id: str) -> list[MemoryDocument]: ...


class InMemoryMemoryStore:
    def __init__(self) -> None:
        self._items: dict[str, MemoryDocument] = {}
        self._gate = asyncio.Lock()

    async def upsert_async(self, memory: MemoryDocument) -> MemoryDocument:
        await asyncio.sleep(0)
        async with self._gate:
            self._items[memory.id] = clone_memory(memory)
            return clone_memory(memory)

    async def create_async(self, memory: MemoryDocument) -> MemoryDocument:
        await asyncio.sleep(0)
        async with self._gate:
            existing = self._items.get(memory.id)
            if existing is not None:
                return clone_memory(existing)
            self._items[memory.id] = clone_memory(memory)
            return clone_memory(memory)

    async def get_async(self, memory_id: str, chronicle_id: str | None) -> MemoryDocument | None:
        await asyncio.sleep(0)
        async with self._gate:
            memory = self._items.get(memory_id)
            if memory is None:
                return None
            if chronicle_id is not None and memory.chronicle_id != chronicle_id:
                return None
            return clone_memory(memory)

    async def update_fields_async(
        self,
        memory_id: str,
        chronicle_id: str,
        updates: Mapping[str, Any],
    ) -> MemoryDocument | None:
        await asyncio.sleep(0)
        async with self._gate:
            memory = self._items.get(memory_id)
            if memory is None or memory.chronicle_id != chronicle_id:
                return None
            updated = apply_memory_updates(memory, updates)
            self._items[memory_id] = clone_memory(updated)
            return clone_memory(updated)

    async def list_async(self, chronicle_id: str) -> list[MemoryDocument]:
        await asyncio.sleep(0)
        async with self._gate:
            return [
                clone_memory(memory)
                for memory in self._items.values()
                if memory.chronicle_id == chronicle_id and not memory.is_deleted
            ]


class MemoryRepository:
    def __init__(
        self,
        store: Any,
        attempts: int = 3,
        retry_delay: float = 0.05,
    ) -> None:
        self._store = store
        self._attempts = max(1, attempts)
        self._retry_delay = retry_delay

    async def save_async(self, memory: MemoryDocument) -> MemoryDocument:
        last_error: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            try:
                return await self._create_only(memory)
            except Exception as error:
                last_error = error
                if attempt < self._attempts:
                    await asyncio.sleep(self._retry_delay)
        raise last_error or InvalidOperationError("Memory persistence failed.")

    async def _create_only(self, memory: MemoryDocument) -> MemoryDocument:
        store: Any = self._store
        if callable(getattr(store, "create_async", None)):
            created: MemoryDocument = await store.create_async(memory)
            return created
        existing = await store.get_async(memory.id, memory.chronicle_id or None)
        if existing is not None:
            return existing
        saved: MemoryDocument = await store.upsert_async(memory)
        return saved

    async def update_fields_async(
        self,
        memory_id: str,
        chronicle_id: str,
        updates: Mapping[str, Any],
    ) -> MemoryDocument | None:
        last_error: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            try:
                return await self._store.update_fields_async(memory_id, chronicle_id, updates)
            except Exception as error:
                last_error = error
                if attempt < self._attempts:
                    await asyncio.sleep(self._retry_delay)
        raise last_error or InvalidOperationError("Memory persistence failed.")

    async def get_async(
        self, memory_id: str, chronicle_id: str | None = None
    ) -> MemoryDocument | None:
        return await self._store.get_async(memory_id, chronicle_id)

    async def list_async(self, chronicle_id: str) -> list[MemoryDocument]:
        return await self._store.list_async(chronicle_id)


class CosmosMemoryStore:
    def __init__(self, settings: Settings | Mapping[str, str | None] | None) -> None:
        self._client = CosmosConfiguration.create_client(settings)
        self._database_name = CosmosConfiguration.database_name(settings)
        self._database: Any | None = None
        self._container: Any | None = None
        self._container_lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    def _require_client(self) -> Any:
        if self._client is None:
            raise InvalidOperationError("Cosmos not configured")
        return self._client

    async def _get_container(self) -> Any:
        self._require_client()
        return await asyncio.to_thread(self._resolve_container)

    def _resolve_container(self) -> Any:
        cached = self._container
        if cached is not None:
            return cached
        with self._container_lock:
            cached = self._container
            if cached is not None:
                return cached
            database = self._database
            if database is None:
                database = self._require_client().get_database_client(self._database_name)
                self._database = database
            container = database.get_container_client("memories")
            container.read()
            self._container = container
            return container

    async def upsert_async(self, memory: MemoryDocument) -> MemoryDocument:
        container = await self._get_container()
        payload = memory.to_dict()
        saved = await asyncio.to_thread(container.upsert_item, body=payload)
        return MemoryDocument.from_dict(saved or payload)

    @staticmethod
    def _update_payload(
        current: Mapping[str, Any], updates: Mapping[str, Any]
    ) -> tuple[dict[str, Any], str]:
        etag = current.get("_etag")
        if not isinstance(etag, str) or not etag.strip():
            raise InvalidOperationError("Memory document is missing an ETag for CAS update.")
        payload = copy.deepcopy(dict(current))
        payload.pop("_etag", None)
        payload.update(copy.deepcopy(dict(updates)))
        return payload, etag

    @staticmethod
    async def _replace_if_etag(
        container: Any,
        memory_id: str,
        payload: Mapping[str, Any],
        etag: str,
    ) -> dict[str, Any] | None:
        try:
            replaced = await asyncio.to_thread(
                container.replace_item,
                item=memory_id,
                body=dict(payload),
                etag=etag,
                match_condition=MatchConditions.IfNotModified,
            )
        except (
            CosmosAccessConditionFailedError,
            CosmosResourceNotFoundError,
            CosmosResourceExistsError,
        ):
            return None
        except CosmosHttpResponseError as error:
            if error.status_code in {404, 409, 412}:
                return None
            raise
        return dict(replaced or payload)

    async def update_fields_async(
        self,
        memory_id: str,
        chronicle_id: str,
        updates: Mapping[str, Any],
    ) -> MemoryDocument | None:
        if not chronicle_id or not chronicle_id.strip():
            raise ValueError("Chronicle id is required for conditional memory updates.")
        container = await self._get_container()
        for attempt in range(1, 6):
            try:
                current = await asyncio.to_thread(
                    container.read_item, item=memory_id, partition_key=chronicle_id
                )
            except CosmosResourceNotFoundError:
                return None
            payload, etag = self._update_payload(current, updates)
            replaced = await self._replace_if_etag(container, memory_id, payload, etag)
            if replaced is not None:
                return MemoryDocument.from_dict(replaced)
            if attempt < 5:
                await asyncio.sleep(0.01 * attempt)
        raise InvalidOperationError("Concurrent memory update conflict.")

    async def get_async(self, memory_id: str, chronicle_id: str | None) -> MemoryDocument | None:
        container = await self._get_container()
        if chronicle_id and chronicle_id.strip():
            return await asyncio.to_thread(
                self._read_in_partition, container, memory_id, chronicle_id
            )
        items = await asyncio.to_thread(
            self._query,
            container,
            "SELECT * FROM c WHERE c.id = @id",
            [{"name": "@id", "value": memory_id}],
            None,
        )
        return MemoryDocument.from_dict(items[0]) if items else None

    @staticmethod
    def _read_in_partition(
        container: Any, memory_id: str, chronicle_id: str
    ) -> MemoryDocument | None:
        try:
            document = container.read_item(item=memory_id, partition_key=chronicle_id)
        except CosmosResourceNotFoundError:
            return None
        return MemoryDocument.from_dict(document)

    @staticmethod
    def _query(
        container: Any,
        query: str,
        parameters: list[dict[str, Any]],
        partition_key: str | None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {
            "query": query,
            "parameters": parameters,
            "enable_cross_partition_query": partition_key is None,
        }
        if partition_key is not None:
            kwargs["partition_key"] = partition_key
        return list(container.query_items(**kwargs))

    async def list_async(self, chronicle_id: str) -> list[MemoryDocument]:
        container = await self._get_container()
        query = (
            "SELECT * FROM c WHERE c.chronicleId = @chronicleId "
            "AND (NOT IS_DEFINED(c.isDeleted) OR c.isDeleted = false)"
        )
        items = await asyncio.to_thread(
            self._query,
            container,
            query,
            [{"name": "@chronicleId", "value": chronicle_id}],
            chronicle_id,
        )
        return [MemoryDocument.from_dict(item) for item in items]

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
