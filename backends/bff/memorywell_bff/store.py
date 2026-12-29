"""BFF Cosmos/in-memory entity store with optional versioned CAS semantics."""

from __future__ import annotations

import asyncio
import copy
import threading
from collections.abc import Callable, Mapping
from typing import Any

from azure.core import MatchConditions
from azure.cosmos import CosmosClient, PartitionKey
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from memorywell_core.errors import InvalidOperationError
from memorywell_core.persistence import CosmosConfiguration
from memorywell_core.time_util import iso, utc_now

from .models import BffEntities, BffVersionedDocument, read_string

_HOUSEHOLD_ID_PATH = "/householdId"
_CHRONICLE_ID_PATH = "/chronicleId"


class BffCosmosStoreDefaults:
    @property
    def is_configured(self) -> bool:
        return True

    async def is_ready_async(self) -> bool:
        await asyncio.sleep(0)
        return self.is_configured

    async def find_versioned_async(
        self: Any, entity: str, document_id: str, partition_key: str | None
    ) -> BffVersionedDocument | None:
        document = await self.find_async(entity, document_id, partition_key)
        return BffVersionedDocument(document, "") if document is not None else None

    async def replace_if_version_async(
        self,
        entity: str,
        document: dict[str, Any],
        expected_version: str,
    ) -> BffVersionedDocument | None:
        await asyncio.sleep(0)
        del entity, document, expected_version
        return None

    async def delete_async(
        self: Any, entity: str, document_id: str, partition_key: str | None
    ) -> None:
        existing = await self.find_async(entity, document_id, partition_key)
        if existing is None:
            return
        existing["isDeleted"] = True
        existing["deletedAt"] = iso(utc_now())
        await self.upsert_async(entity, existing)

    async def delete_if_version_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str | None,
        expected_version: str,
    ) -> bool:
        if not expected_version.strip():
            return False
        current = await self.find_versioned_async(entity, document_id, partition_key)
        if current is None or current.version != expected_version:
            return False
        await self.delete_async(entity, document_id, partition_key)
        return True

    async def create_if_absent_async(self: Any, entity: str, document: dict[str, Any]) -> bool:
        document_id = read_string(document, "id") or ""
        existing = await self.find_async(
            entity,
            document_id,
            read_string(document, "chronicleId") or read_string(document, "householdId"),
        )
        if existing is not None:
            return False
        await self.upsert_async(entity, document)
        return True

    async def mutate_entity_async(
        self: Any,
        entity: str,
        document_id: str,
        partition_key: str | None,
        mutator: Callable[[dict[str, Any]], dict[str, Any] | None],
        max_attempts: int = 5,
    ) -> dict[str, Any] | None:
        for attempt in range(1, max_attempts + 1):
            current = await self.find_versioned_async(entity, document_id, partition_key)
            if current is None:
                return None
            replacement = mutator(copy.deepcopy(current.document))
            if replacement is None:
                return None
            replacement = copy.deepcopy(replacement)
            replacement.pop("_etag", None)
            if not current.version.strip():
                raise InvalidOperationError("Store does not support conditional updates.")
            replaced = await self.replace_if_version_async(entity, replacement, current.version)
            if replaced is not None:
                return copy.deepcopy(replaced.document)
            if attempt < max_attempts:
                await asyncio.sleep(0.01 * attempt)
        raise InvalidOperationError("Concurrent update conflict.")


class InMemoryBffCosmosStore(BffCosmosStoreDefaults):
    def __init__(self) -> None:
        self._gate = threading.Lock()
        self._items: dict[str, list[dict[str, Any]]] = {}
        self._versions: dict[str, int] = {}
        self._seed_owner_from_environment()

    @property
    def is_configured(self) -> bool:
        return True

    async def list_async(self, entity: str, filters: Mapping[str, str]) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.get(entity, [])
            return [
                copy.deepcopy(item)
                for item in items
                if all(
                    (item.get(key) if isinstance(item.get(key), str) else None) == value
                    for key, value in filters.items()
                )
            ]

    async def find_async(
        self, entity: str, document_id: str, partition_key: str | None
    ) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        with self._gate:
            for item in self._items.get(entity, []):
                if item.get("id") == document_id:
                    return copy.deepcopy(item)
            return None

    async def upsert_async(self, entity: str, document: dict[str, Any]) -> None:
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.setdefault(entity, [])
            document_id = read_string(document, "id") or ""
            for index, item in enumerate(items):
                if item.get("id") == document_id:
                    items[index] = copy.deepcopy(document)
                    break
            else:
                items.append(copy.deepcopy(document))
            self._touch_version(entity, document_id)

    async def create_if_absent_async(self, entity: str, document: dict[str, Any]) -> bool:
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.setdefault(entity, [])
            document_id = read_string(document, "id") or ""
            if any(item.get("id") == document_id for item in items):
                return False
            cloned = copy.deepcopy(document)
            cloned.pop("_etag", None)
            items.append(cloned)
            self._touch_version(entity, document_id)
            return True

    async def find_versioned_async(
        self: Any, entity: str, document_id: str, partition_key: str | None
    ) -> BffVersionedDocument | None:
        await asyncio.sleep(0)
        with self._gate:
            for item in self._items.get(entity, []):
                if item.get("id") == document_id:
                    return BffVersionedDocument(
                        copy.deepcopy(item), self._current_version(entity, document_id)
                    )
            return None

    async def replace_if_version_async(
        self,
        entity: str,
        document: dict[str, Any],
        expected_version: str,
    ) -> BffVersionedDocument | None:
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.get(entity)
            if items is None:
                return None
            document_id = read_string(document, "id") or ""
            index = next(
                (index for index, item in enumerate(items) if item.get("id") == document_id),
                None,
            )
            if index is None or self._current_version(entity, document_id) != expected_version:
                return None
            cloned = copy.deepcopy(document)
            items[index] = cloned
            version = self._touch_version(entity, document_id)
            return BffVersionedDocument(copy.deepcopy(cloned), version)

    async def delete_async(
        self: Any, entity: str, document_id: str, partition_key: str | None
    ) -> None:
        await asyncio.sleep(0)
        with self._gate:
            items = self._items.get(entity)
            if items is not None:
                items[:] = [item for item in items if item.get("id") != document_id]
            self._versions.pop(self._version_key(entity, document_id), None)

    async def delete_if_version_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str | None,
        expected_version: str,
    ) -> bool:
        await asyncio.sleep(0)
        with self._gate:
            if not expected_version.strip() or entity not in self._items:
                return False
            items = self._items[entity]
            index = next(
                (index for index, item in enumerate(items) if item.get("id") == document_id),
                None,
            )
            if index is None or self._current_version(entity, document_id) != expected_version:
                return False
            items.pop(index)
            self._versions.pop(self._version_key(entity, document_id), None)
            return True

    def _seed_owner_from_environment(self) -> None:
        import os

        provider = os.environ.get("BFF_E2E_INITIAL_OWNER_PROVIDER")
        user_id = os.environ.get("BFF_E2E_INITIAL_OWNER_USER_ID")
        if provider is None or not provider.strip() or user_id is None or not user_id.strip():
            return
        self._items["instance"] = [
            {
                "id": "owner",
                "identityProvider": provider.strip().lower(),
                "userId": user_id.strip(),
                "status": "pending",
                "schemaVersion": 1,
            }
        ]
        self._versions[self._version_key("instance", "owner")] = 1

    @staticmethod
    def _version_key(entity: str, document_id: str) -> str:
        return entity + "\u001f" + document_id

    def _current_version(self, entity: str, document_id: str) -> str:
        return str(self._versions.get(self._version_key(entity, document_id), 1))

    def _touch_version(self, entity: str, document_id: str) -> str:
        key = self._version_key(entity, document_id)
        version = self._versions.get(key, 0) + 1
        self._versions[key] = version
        return str(version)


class CosmosEntityStore(BffCosmosStoreDefaults):
    ETAG_FIELD = "_etag"
    PARTITION_KEY_PATHS = {
        "households": "/id",
        "instance": "/id",
        "chronicles": _HOUSEHOLD_ID_PATH,
        "contributors": _HOUSEHOLD_ID_PATH,
        "invites": _HOUSEHOLD_ID_PATH,
        "prompts": _CHRONICLE_ID_PATH,
        "memories": _CHRONICLE_ID_PATH,
        "transcripts": _CHRONICLE_ID_PATH,
        "flags": _CHRONICLE_ID_PATH,
        "aliasHistory": _CHRONICLE_ID_PATH,
        "digests": _CHRONICLE_ID_PATH,
    }

    def __init__(self, settings: Any) -> None:
        self._database_name = CosmosConfiguration.database_name(settings)
        self._client = CosmosConfiguration.create_client(settings)

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    async def is_ready_async(self) -> bool:
        if self._client is None:
            return False
        try:
            await asyncio.to_thread(self._read_account, self._client)
            return True
        except Exception:
            return False

    @staticmethod
    def _read_account(client: CosmosClient) -> None:
        client.get_database_account()

    @classmethod
    def _partition_path(cls, entity: str) -> str:
        path = cls.PARTITION_KEY_PATHS.get(entity)
        if path is not None:
            return path
        return BffEntities.get(entity).partition_key_field

    async def _container(self, entity: str) -> Any:
        if self._client is None:
            raise RuntimeError("Cosmos not configured")
        path = self._partition_path(entity)
        return await asyncio.to_thread(self._resolve_container, self._client, entity, path)

    def _resolve_container(self, client: CosmosClient, entity: str, path: str) -> Any:
        database = client.create_database_if_not_exists(id=self._database_name)
        return database.create_container_if_not_exists(
            id=entity, partition_key=PartitionKey(path=path)
        )

    async def list_async(self, entity: str, filters: Mapping[str, str]) -> list[dict[str, Any]]:
        container = await self._container(entity)
        query = "SELECT * FROM c"
        parameters: list[dict[str, Any]] = []
        if filters:
            conditions = [f"c.{key} = @{key}" for key in filters]
            query = "SELECT * FROM c WHERE " + " AND ".join(conditions)
            parameters = [{"name": f"@{key}", "value": value} for key, value in filters.items()]
        return await asyncio.to_thread(self._query, container, query, parameters, True)

    @staticmethod
    def _query(
        container: Any,
        query: str,
        parameters: list[dict[str, Any]],
        cross_partition: bool = True,
    ) -> list[dict[str, Any]]:
        _ = cross_partition
        kwargs: dict[str, Any] = {
            "query": query,
            "parameters": parameters,
            "enable_cross_partition_query": True,
        }
        return list(container.query_items(**kwargs))

    async def find_async(
        self, entity: str, document_id: str, partition_key: str | None
    ) -> dict[str, Any] | None:
        container = await self._container(entity)
        if partition_key and partition_key.strip():
            try:
                return await asyncio.to_thread(
                    container.read_item,
                    item=document_id,
                    partition_key=partition_key,
                )
            except CosmosResourceNotFoundError:
                return None
        items = await asyncio.to_thread(
            self._query,
            container,
            "SELECT * FROM c WHERE c.id = @id",
            [{"name": "@id", "value": document_id}],
            False,
        )
        return items[0] if items else None

    async def find_versioned_async(
        self: Any, entity: str, document_id: str, partition_key: str | None
    ) -> BffVersionedDocument | None:
        container = await self._container(entity)
        if partition_key and partition_key.strip():
            try:
                document = await asyncio.to_thread(
                    container.read_item,
                    item=document_id,
                    partition_key=partition_key,
                )
            except CosmosResourceNotFoundError:
                return None
            version = read_string(document, self.ETAG_FIELD) or ""
            return BffVersionedDocument(copy.deepcopy(document), version)
        items = await asyncio.to_thread(
            self._query,
            container,
            "SELECT * FROM c WHERE c.id = @id",
            [{"name": "@id", "value": document_id}],
            False,
        )
        if not items:
            return None
        first = items[0]
        return BffVersionedDocument(copy.deepcopy(first), read_string(first, self.ETAG_FIELD) or "")

    async def upsert_async(self, entity: str, document: dict[str, Any]) -> None:
        container = await self._container(entity)
        await asyncio.to_thread(container.upsert_item, body=document)

    async def create_if_absent_async(self, entity: str, document: dict[str, Any]) -> bool:
        container = await self._container(entity)
        payload = copy.deepcopy(document)
        payload.pop("_etag", None)
        try:
            created = await asyncio.to_thread(container.create_item, body=payload)
        except CosmosResourceExistsError:
            return False
        except CosmosHttpResponseError as error:
            if error.status_code == 409:
                return False
            raise
        etag = created.get("_etag") if isinstance(created, Mapping) else None
        if isinstance(etag, str):
            document["_etag"] = etag
        return True

    async def replace_if_version_async(
        self,
        entity: str,
        document: dict[str, Any],
        expected_version: str,
    ) -> BffVersionedDocument | None:
        if not expected_version.strip():
            return None
        container = await self._container(entity)
        document_id = read_string(document, "id")
        if document_id is None or not document_id.strip():
            raise ValueError("Document id is required.")
        payload = copy.deepcopy(document)
        payload.pop(self.ETAG_FIELD, None)
        try:
            replaced = await asyncio.to_thread(
                container.replace_item,
                item=document_id,
                body=payload,
                etag=expected_version,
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
        version = read_string(replaced, self.ETAG_FIELD) or expected_version
        return BffVersionedDocument(copy.deepcopy(document), version)

    async def delete_async(
        self: Any, entity: str, document_id: str, partition_key: str | None
    ) -> None:
        container = await self._container(entity)
        if partition_key is None or not partition_key.strip():
            raise ValueError("Partition key is required for delete.")
        try:
            await asyncio.to_thread(
                container.delete_item, item=document_id, partition_key=partition_key
            )
        except CosmosResourceNotFoundError:
            return

    async def delete_if_version_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str | None,
        expected_version: str,
    ) -> bool:
        if not expected_version.strip():
            return False
        container = await self._container(entity)
        if partition_key is None or not partition_key.strip():
            raise ValueError("Partition key is required for delete.")
        try:
            await asyncio.to_thread(
                self._delete_if_match,
                container,
                document_id,
                partition_key,
                expected_version,
            )
            return True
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

    @staticmethod
    def _delete_if_match(
        container: Any,
        document_id: str,
        partition_key: str,
        expected_version: str,
    ) -> None:
        container.delete_item(
            item=document_id,
            partition_key=partition_key,
            etag=expected_version,
            match_condition=MatchConditions.IfNotModified,
        )

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
