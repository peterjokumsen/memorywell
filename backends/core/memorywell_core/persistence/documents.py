"""Document store contracts, partition map and Cosmos/in-memory adapters."""

from __future__ import annotations

import asyncio
import copy
import threading
import uuid
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from azure.core import MatchConditions
from azure.cosmos import CosmosClient
from azure.cosmos.documents import ConnectionMode
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)
from azure.identity import ManagedIdentityCredential

from ..config import Settings
from ..errors import InvalidOperationError

_CHRONICLE_ID_PATH = "/chronicleId"
_HOUSEHOLD_ID_PATH = "/householdId"


@runtime_checkable
class IDocumentStore(Protocol):
    @property
    def is_configured(self) -> bool: ...

    async def get_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> dict[str, Any] | None: ...

    async def list_async(
        self, container_name: str, filters: Mapping[str, str] | None = None
    ) -> list[dict[str, Any]]: ...

    async def upsert_async(self, container_name: str, document: dict[str, Any]) -> None: ...

    async def delete_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> None: ...


@runtime_checkable
class IConditionalDocumentStore(IDocumentStore, Protocol):
    async def try_create_async(self, container_name: str, document: dict[str, Any]) -> bool: ...

    async def try_replace_async(
        self, container_name: str, document: dict[str, Any], expected_etag: str
    ) -> bool: ...


async def create_document_async(
    documents: Any,
    container_name: str,
    document: dict[str, Any],
) -> bool:
    if hasattr(documents, "try_create_async"):
        return await documents.try_create_async(container_name, document)
    document_id = document.get("id") if isinstance(document.get("id"), str) else ""
    partition_key = (
        document.get("chronicleId") if isinstance(document.get("chronicleId"), str) else None
    )
    existing = await documents.get_async(container_name, document_id, partition_key)
    if existing is not None:
        return False
    await documents.upsert_async(container_name, document)
    return True


async def mutate_document_async(
    documents: Any,
    container_name: str,
    document_id: str,
    partition_key: str | None,
    mutator: Any,
    max_attempts: int = 5,
) -> dict[str, Any] | None:
    if hasattr(documents, "mutate_document_async"):
        return await documents.mutate_document_async(
            container_name, document_id, partition_key, mutator, max_attempts
        )
    current = await documents.get_async(container_name, document_id, partition_key)
    if current is None:
        return None
    candidate = copy.deepcopy(current)
    candidate.pop("_etag", None)
    replacement = mutator(candidate)
    if replacement is None:
        return None
    await documents.upsert_async(container_name, replacement)
    return replacement


class DocumentContainers:
    CHRONICLE_ID_PARTITION_KEY = _CHRONICLE_ID_PATH
    CONSUMER_EVENTS_CONTAINER = "consumerEvents"
    PARTITION_KEYS: dict[str, str] = {
        "households": "/id",
        "chronicles": _HOUSEHOLD_ID_PATH,
        "contributors": _HOUSEHOLD_ID_PATH,
        "invites": _HOUSEHOLD_ID_PATH,
        "prompts": _CHRONICLE_ID_PATH,
        "memories": _CHRONICLE_ID_PATH,
        "transcripts": _CHRONICLE_ID_PATH,
        "flags": _CHRONICLE_ID_PATH,
        "aliasHistory": _CHRONICLE_ID_PATH,
        "digests": _CHRONICLE_ID_PATH,
        "consumerEvents": "/consumer",
    }

    @staticmethod
    def partition_key_field(container_name: str) -> str:
        path = DocumentContainers.PARTITION_KEYS.get(container_name)
        if path is None:
            raise ValueError(f"Unknown container: {container_name}")
        return path.lstrip("/")


class InMemoryDocumentStore:
    """Process-local IConditionalDocumentStore for tests and no-Cosmos mode."""

    ETAG_FIELD = "_etag"

    def __init__(self) -> None:
        self._gate = threading.Lock()
        self._items: dict[str, list[dict[str, Any]]] = {}

    @property
    def is_configured(self) -> bool:
        return True

    async def get_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        del partition_key
        with self._gate:
            for item in self._items.get(container_name, []):
                if item.get("id") == document_id:
                    return copy.deepcopy(item)
            return None

    async def list_async(
        self, container_name: str, filters: Mapping[str, str] | None = None
    ) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        with self._gate:
            candidates = self._items.get(container_name, [])
            results = []
            for item in candidates:
                if filters and any(
                    not isinstance(item.get(key), str) or item.get(key) != value
                    for key, value in filters.items()
                ):
                    continue
                results.append(copy.deepcopy(item))
            return results

    async def upsert_async(self, container_name: str, document: dict[str, Any]) -> None:
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.setdefault(container_name, [])
            document_id = document.get("id")
            for index, item in enumerate(items):
                if item.get("id") == document_id:
                    items[index] = copy.deepcopy(document)
                    return
            items.append(copy.deepcopy(document))

    async def delete_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> None:
        await asyncio.sleep(0)
        del partition_key
        with self._gate:
            items = self._items.get(container_name)
            if items is None:
                return
            self._items[container_name] = [item for item in items if item.get("id") != document_id]

    async def try_create_async(self, container_name: str, document: dict[str, Any]) -> bool:
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.setdefault(container_name, [])
            document_id = document.get("id")
            if any(item.get("id") == document_id for item in items):
                return False
            stored = copy.deepcopy(document)
            stored[self.ETAG_FIELD] = uuid.uuid4().hex
            items.append(stored)
            document[self.ETAG_FIELD] = stored[self.ETAG_FIELD]
            return True

    async def try_replace_async(
        self, container_name: str, document: dict[str, Any], expected_etag: str
    ) -> bool:
        await asyncio.sleep(0)
        if not expected_etag or not expected_etag.strip():
            return False
        with self._gate:
            items = self._items.get(container_name)
            if items is None:
                return False
            document_id = document.get("id")
            for index, item in enumerate(items):
                if item.get("id") != document_id:
                    continue
                if item.get(self.ETAG_FIELD) != expected_etag:
                    return False
                stored = copy.deepcopy(document)
                stored[self.ETAG_FIELD] = uuid.uuid4().hex
                items[index] = stored
                document[self.ETAG_FIELD] = stored[self.ETAG_FIELD]
                return True
            return False

    async def mutate_document_async(
        self,
        container_name: str,
        document_id: str,
        partition_key: str | None,
        mutator: Any,
        max_attempts: int = 5,
    ) -> dict[str, Any] | None:
        del partition_key, max_attempts
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.get(container_name)
            if items is None:
                return None
            for index, item in enumerate(items):
                if item.get("id") != document_id:
                    continue
                candidate = copy.deepcopy(item)
                candidate.pop(self.ETAG_FIELD, None)
                replacement = mutator(candidate)
                if replacement is None:
                    return None
                stored = copy.deepcopy(replacement)
                stored[self.ETAG_FIELD] = uuid.uuid4().hex
                items[index] = stored
                return copy.deepcopy(stored)
            return None


class CosmosConfiguration:
    @staticmethod
    def endpoint(settings: Settings | Mapping[str, str | None] | None) -> str | None:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        return config.first_non_empty(
            "COSMOS_ENDPOINT",
            "CosmosDBConnection:accountEndpoint",
            "CosmosDBConnection__accountEndpoint",
        )

    @staticmethod
    def database_name(settings: Settings | Mapping[str, str | None] | None) -> str:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        return (
            config.first_non_empty(
                "COSMOS_DATABASE",
                "CosmosDBConnection:databaseName",
                "CosmosDB_name",
                "CosmosDBConnection__databaseName",
            )
            or "memorywell"
        )

    @staticmethod
    def key(settings: Settings | Mapping[str, str | None] | None) -> str | None:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        return config.first_non_empty(
            "COSMOS_KEY",
            "CosmosDBConnection:accountKey",
            "CosmosDBConnection__accountKey",
        )

    @staticmethod
    def client_id(
        settings: Settings | Mapping[str, str | None] | None,
    ) -> str | None:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        return config.first_non_empty(
            "COSMOS_CLIENT_ID",
            "CosmosDBConnection:clientId",
            "CosmosDBConnection__clientId",
            "AZURE_CLIENT_ID",
        )

    @staticmethod
    def is_configured(settings: Settings | Mapping[str, str | None] | None) -> bool:
        endpoint = CosmosConfiguration.endpoint(settings)
        return endpoint is not None and bool(endpoint.strip())

    @staticmethod
    def create_client_options(
        settings: Settings | Mapping[str, str | None] | None,
    ) -> dict[str, Any]:
        endpoint = CosmosConfiguration.endpoint(settings)
        if (
            endpoint
            and "://" in endpoint
            and endpoint.startswith(
                ("http://localhost", "https://localhost", "http://127.0.0.1", "https://127.0.0.1")
            )
        ):
            return {"connection_mode": ConnectionMode.Gateway}
        return {}

    @staticmethod
    def create_client(
        settings: Settings | Mapping[str, str | None] | None,
    ) -> CosmosClient | None:
        endpoint = CosmosConfiguration.endpoint(settings)
        if endpoint is None or not endpoint.strip():
            return None
        options = CosmosConfiguration.create_client_options(settings)
        key = CosmosConfiguration.key(settings)
        if key is not None and key.strip():
            return CosmosClient(endpoint, credential=key, **options)
        client_id = CosmosConfiguration.client_id(settings)
        credential = (
            ManagedIdentityCredential(client_id=client_id)
            if client_id is not None and client_id.strip()
            else ManagedIdentityCredential()
        )
        return CosmosClient(endpoint, credential=credential, **options)


class CosmosVectorQuery:
    @staticmethod
    def build_query_text(chronicle_id: str, contributor_id: str, household_id: str | None) -> str:
        conditions = [
            "c.chronicleId = @chronicleId",
            "(NOT IS_DEFINED(c.isDeleted) OR c.isDeleted = false)",
            "IS_DEFINED(c.embedding)",
            "ARRAY_LENGTH(c.embedding) = 1536",
        ]
        if contributor_id and contributor_id.strip():
            conditions.append("c.contributorId = @contributorId")
        if household_id and household_id.strip():
            conditions.append("c.householdId = @householdId")
        return (
            "SELECT TOP @topK * FROM c WHERE "
            + " AND ".join(conditions)
            + " ORDER BY VectorDistance(c.embedding, @embedding)"
        )

    @staticmethod
    def build_parameters(
        chronicle_id: str,
        contributor_id: str,
        household_id: str | None,
        embedding: list[float],
        top_k: int,
    ) -> list[dict[str, Any]]:
        parameters: list[dict[str, Any]] = [
            {"name": "@chronicleId", "value": chronicle_id},
            {"name": "@embedding", "value": list(embedding)},
            {"name": "@topK", "value": top_k},
        ]
        if contributor_id and contributor_id.strip():
            parameters.append({"name": "@contributorId", "value": contributor_id})
        if household_id and household_id.strip():
            parameters.append({"name": "@householdId", "value": household_id})
        return parameters


def _clone_without_etag(document: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(document)
    payload.pop("_etag", None)
    return payload


class CosmosDocumentStore:
    """Cosmos DB document store preserving partition keys and ETag CAS."""

    ETAG_FIELD = "_etag"

    def __init__(self, settings: Settings | Mapping[str, str | None] | None) -> None:
        self._client = CosmosConfiguration.create_client(settings)
        self._database_name = CosmosConfiguration.database_name(settings)
        self._database: Any | None = None
        self._containers: dict[str, Any] = {}
        self._container_lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    def _require_client(self) -> CosmosClient:
        if self._client is None:
            raise InvalidOperationError("Cosmos not configured")
        return self._client

    async def _get_container(self, container_name: str) -> Any:
        self._require_client()
        if container_name not in DocumentContainers.PARTITION_KEYS:
            raise ValueError(f"Unknown container: {container_name}")
        return await asyncio.to_thread(self._resolve_container, container_name)

    def _resolve_database(self) -> Any:
        client = self._require_client()
        if self._database is None:
            self._database = client.get_database_client(self._database_name)
        return self._database

    def _resolve_container(self, container_name: str) -> Any:
        cached = self._containers.get(container_name)
        if cached is not None:
            return cached
        with self._container_lock:
            cached = self._containers.get(container_name)
            if cached is not None:
                return cached
            container = self._resolve_database().get_container_client(container_name)
            container.read()
            self._containers[container_name] = container
            return container

    async def get_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> dict[str, Any] | None:
        container = await self._get_container(container_name)
        if partition_key and partition_key.strip():
            return await asyncio.to_thread(
                self._read_in_partition, container, document_id, partition_key
            )
        items = await asyncio.to_thread(
            self._query,
            container,
            "SELECT * FROM c WHERE c.id = @id",
            [{"name": "@id", "value": document_id}],
            None,
        )
        return items[0] if items else None

    @staticmethod
    def _read_in_partition(
        container: Any, document_id: str, partition_key: str
    ) -> dict[str, Any] | None:
        try:
            return container.read_item(item=document_id, partition_key=partition_key)
        except CosmosResourceNotFoundError:
            return None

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

    async def list_async(
        self, container_name: str, filters: Mapping[str, str] | None = None
    ) -> list[dict[str, Any]]:
        container = await self._get_container(container_name)
        query = "SELECT * FROM c"
        parameters: list[dict[str, Any]] = []
        if filters:
            conditions = [f"c.{key} = @{key}" for key in filters]
            query = "SELECT * FROM c WHERE " + " AND ".join(conditions)
            parameters = [{"name": f"@{key}", "value": value} for key, value in filters.items()]
        return await asyncio.to_thread(self._query, container, query, parameters, None)

    async def upsert_async(self, container_name: str, document: dict[str, Any]) -> None:
        container = await self._get_container(container_name)
        await asyncio.to_thread(container.upsert_item, body=document)

    async def delete_async(
        self, container_name: str, document_id: str, partition_key: str | None = None
    ) -> None:
        if partition_key is None or not partition_key.strip():
            raise ValueError("Partition key is required for delete.")
        container = await self._get_container(container_name)
        try:
            await asyncio.to_thread(
                container.delete_item, item=document_id, partition_key=partition_key
            )
        except CosmosResourceNotFoundError:
            return

    async def try_create_async(self, container_name: str, document: dict[str, Any]) -> bool:
        container = await self._get_container(container_name)
        payload = _clone_without_etag(document)
        try:
            created = await asyncio.to_thread(container.create_item, body=payload)
        except CosmosResourceExistsError:
            return False
        self._copy_etag(document, created)
        return True

    async def try_replace_async(
        self, container_name: str, document: dict[str, Any], expected_etag: str
    ) -> bool:
        if not expected_etag or not expected_etag.strip():
            return False
        container = await self._get_container(container_name)
        payload = _clone_without_etag(document)
        document_id = document.get("id") if isinstance(document.get("id"), str) else ""
        try:
            replaced = await asyncio.to_thread(
                container.replace_item,
                item=document_id,
                body=payload,
                etag=expected_etag,
                match_condition=MatchConditions.IfNotModified,
            )
        except (
            CosmosAccessConditionFailedError,
            CosmosResourceNotFoundError,
            CosmosResourceExistsError,
        ):
            return False
        except CosmosHttpResponseError as error:
            if error.status_code in {404, 409, 412}:
                return False
            raise
        self._copy_etag(document, replaced)
        return True

    async def mutate_document_async(
        self,
        container_name: str,
        document_id: str,
        partition_key: str | None,
        mutator: Any,
        max_attempts: int = 5,
    ) -> dict[str, Any] | None:
        for attempt in range(1, max_attempts + 1):
            current = await self.get_async(container_name, document_id, partition_key)
            if current is None:
                return None
            etag = current.get(self.ETAG_FIELD)
            if not isinstance(etag, str) or not etag.strip():
                raise InvalidOperationError(
                    "Document store document is missing an ETag for conditional update."
                )
            candidate = copy.deepcopy(current)
            candidate.pop(self.ETAG_FIELD, None)
            replacement = mutator(candidate)
            if replacement is None:
                return None
            payload = copy.deepcopy(replacement)
            payload.pop(self.ETAG_FIELD, None)
            if await self.try_replace_async(container_name, payload, etag):
                return payload
            if attempt < max_attempts:
                await asyncio.sleep(0.01 * attempt)
        raise InvalidOperationError("Concurrent document update conflict.")

    @classmethod
    def _copy_etag(cls, target: dict[str, Any], source: Mapping[str, Any] | None) -> None:
        if source is None:
            return
        etag = source.get(cls.ETAG_FIELD)
        if etag is not None:
            target[cls.ETAG_FIELD] = copy.deepcopy(etag)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
