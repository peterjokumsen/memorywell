"""BFF Cosmos/in-memory entity store with optional versioned CAS semantics."""

from __future__ import annotations

import asyncio
import copy
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC
from typing import Any

from azure.core import MatchConditions
from azure.cosmos import CosmosClient
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from memorywell_core.errors import InvalidOperationError
from memorywell_core.persistence import CosmosConfiguration
from memorywell_core.security import MemoryWellRole
from memorywell_core.time_util import iso, utc_now

from .models import (
    BffEntities,
    BffVersionedDocument,
    MemoryCollectionQuery,
    is_deleted,
    memory_effective_date,
    memory_timestamp,
    memory_visible_to_role,
    read_string,
)

_HOUSEHOLD_ID_PATH = "/householdId"
_CHRONICLE_ID_PATH = "/chronicleId"
_FIELD_NAME = re.compile(r"^[A-Za-z_]\w*$", re.ASCII)
_SELECT_ALL_WHERE = "SELECT * FROM c WHERE "
_AND_JOIN = " AND "


def _validated_fields(fields: Sequence[str] | None) -> tuple[str, ...] | None:
    if fields is None:
        return None
    validated: list[str] = []
    for field in fields:
        if not _FIELD_NAME.match(field):
            raise ValueError(f"Invalid projection field: {field!r}")
        validated.append(field)
    return tuple(dict.fromkeys(validated))


def _project(document: dict[str, Any], fields: Sequence[str] | None) -> dict[str, Any]:
    if fields is None:
        return copy.deepcopy(document)
    return {field: copy.deepcopy(document[field]) for field in fields if field in document}


def _projection_clause(fields: Sequence[str] | None) -> str:
    if fields is None:
        return "*"
    return ", ".join(f"c.{field}" for field in fields)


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
        self: Any,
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

    def _matching_items(self, entity: str, filters: Mapping[str, str]) -> list[dict[str, Any]]:
        return [
            item
            for item in self._items.get(entity, [])
            if all(
                (item.get(key) if isinstance(item.get(key), str) else None) == value
                for key, value in filters.items()
            )
        ]

    async def list_async(self, entity: str, filters: Mapping[str, str]) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        with self._gate:
            return [copy.deepcopy(item) for item in self._matching_items(entity, filters)]

    async def list_projected_async(
        self,
        entity: str,
        filters: Mapping[str, str],
        fields: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        validated = _validated_fields(fields)
        with self._gate:
            return [_project(item, validated) for item in self._matching_items(entity, filters)]

    async def list_by_ids_async(
        self,
        entity: str,
        document_ids: Sequence[str],
        fields: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        validated = _validated_fields(fields)
        wanted = set(document_ids)
        with self._gate:
            return [
                _project(item, validated)
                for item in self._items.get(entity, [])
                if item.get("id") in wanted
            ]

    async def find_async(
        self, entity: str, document_id: str, partition_key: str | None
    ) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        del partition_key
        with self._gate:
            for item in self._items.get(entity, []):
                if item.get("id") == document_id:
                    return copy.deepcopy(item)
            return None

    async def find_projected_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str | None,
        fields: Sequence[str] | None = None,
    ) -> dict[str, Any] | None:
        document = await InMemoryBffCosmosStore.find_async(self, entity, document_id, partition_key)
        return _project(document, _validated_fields(fields)) if document is not None else None

    async def query_memories_async(self, query: MemoryCollectionQuery) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        with self._gate:
            candidates = self._filtered_memories(query)
        candidates.sort(
            key=lambda document: (
                memory_timestamp(document),
                read_string(document, "id") or "",
            ),
            reverse=True,
        )
        if query.limit is None:
            return candidates
        end = query.offset + query.limit
        return candidates[query.offset : end]

    async def count_memories_async(self, query: MemoryCollectionQuery) -> int:
        await asyncio.sleep(0)
        with self._gate:
            return len(self._filtered_memories(query))

    def _filtered_memories(self, query: MemoryCollectionQuery) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(item)
            for item in self._items.get("memories", [])
            if _in_memory_memory_matches(item, query)
        ]

    @staticmethod
    def _matches_memory_scope(item: Mapping[str, Any], query: MemoryCollectionQuery) -> bool:
        return _in_memory_scope_matches(item, query)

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
        self: Any,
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
        "memories": _CHRONICLE_ID_PATH,
        "transcripts": _CHRONICLE_ID_PATH,
        "flags": _CHRONICLE_ID_PATH,
        "aliasHistory": _CHRONICLE_ID_PATH,
        "integrationGrants": "/userId",
        "auditEvents": _HOUSEHOLD_ID_PATH,
        "idempotencyKeys": "/userId",
        "rateLimits": "/id",
    }

    def __init__(self, settings: Any) -> None:
        self._database_name = CosmosConfiguration.database_name(settings)
        self._client = CosmosConfiguration.create_client(settings)
        self._database: Any | None = None
        self._containers: dict[str, Any] = {}
        self._container_lock = threading.Lock()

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

    def _resolve_database(self) -> Any:
        if self._client is None:
            raise RuntimeError("Cosmos not configured")
        if self._database is None:
            self._database = self._client.get_database_client(self._database_name)
        return self._database

    def _resolve_container(self, entity: str) -> Any:
        cached = self._containers.get(entity)
        if cached is not None:
            return cached
        with self._container_lock:
            cached = self._containers.get(entity)
            if cached is not None:
                return cached
            container = self._resolve_database().get_container_client(entity)
            container.read()
            self._containers[entity] = container
            return container

    async def _container(self, entity: str) -> Any:
        if self._client is None:
            raise RuntimeError("Cosmos not configured")
        self._partition_path(entity)
        return await asyncio.to_thread(self._resolve_container, entity)

    def _partition_filter_value(self, entity: str, filters: Mapping[str, str]) -> str | None:
        field = self._partition_path(entity).lstrip("/")
        value = filters.get(field)
        return value if isinstance(value, str) and value.strip() else None

    async def list_async(self, entity: str, filters: Mapping[str, str]) -> list[dict[str, Any]]:
        return await self.list_projected_async(entity, filters)

    async def list_projected_async(
        self,
        entity: str,
        filters: Mapping[str, str],
        fields: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        container = await self._container(entity)
        validated = _validated_fields(fields)
        query, parameters = _build_list_query(validated, filters)
        partition_key = self._partition_filter_value(entity, filters)
        return await asyncio.to_thread(
            self._query,
            container,
            query,
            parameters,
            partition_key,
        )

    async def list_by_ids_async(
        self,
        entity: str,
        document_ids: Sequence[str],
        fields: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        validated = _validated_fields(fields)
        if self._partition_path(entity) == "/id":
            results = await asyncio.gather(
                *(
                    self.find_projected_async(entity, document_id, document_id, validated)
                    for document_id in document_ids
                )
            )
            return [item for item in results if item is not None]
        container = await self._container(entity)
        query = f"SELECT {_projection_clause(validated)} FROM c WHERE ARRAY_CONTAINS(@ids, c.id)"
        return await asyncio.to_thread(
            self._query,
            container,
            query,
            [{"name": "@ids", "value": list(document_ids)}],
            None,
        )

    @staticmethod
    def _query(
        container: Any,
        query: str,
        parameters: list[dict[str, Any]],
        partition_key: str | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {
            "query": query,
            "parameters": parameters,
            "enable_cross_partition_query": partition_key is None,
        }
        if partition_key is not None:
            kwargs["partition_key"] = partition_key
        return list(container.query_items(**kwargs))

    async def find_async(
        self, entity: str, document_id: str, partition_key: str | None
    ) -> dict[str, Any] | None:
        return await self.find_projected_async(entity, document_id, partition_key)

    async def find_projected_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str | None,
        fields: Sequence[str] | None = None,
    ) -> dict[str, Any] | None:
        container = await self._container(entity)
        validated = _validated_fields(fields)
        if partition_key and partition_key.strip():
            try:
                document = await asyncio.to_thread(
                    container.read_item,
                    item=document_id,
                    partition_key=partition_key,
                )
            except CosmosResourceNotFoundError:
                return None
            return _project(document, validated)
        query = f"SELECT {_projection_clause(validated)} FROM c WHERE c.id = @id"
        items = await asyncio.to_thread(
            self._query,
            container,
            query,
            [{"name": "@id", "value": document_id}],
            None,
        )
        return items[0] if items else None

    async def find_versioned_async(
        self: Any, entity: str, document_id: str, partition_key: str | None
    ) -> BffVersionedDocument | None:
        document = await self.find_async(entity, document_id, partition_key)
        if document is None:
            return None
        version = read_string(document, self.ETAG_FIELD) or ""
        return BffVersionedDocument(copy.deepcopy(document), version)

    async def query_memories_async(self, query: MemoryCollectionQuery) -> list[dict[str, Any]]:
        container = await self._container("memories")
        conditions, parameters, partition_key = _memory_query_parts(query)
        if query.visibility.role is MemoryWellRole.OWNER and query.limit is None:
            sql = _SELECT_ALL_WHERE + _AND_JOIN.join(conditions)
            return await asyncio.to_thread(self._query, container, sql, parameters, partition_key)
        return await self._query_visible_memories(
            container, conditions, parameters, partition_key, query
        )

    async def count_memories_async(self, query: MemoryCollectionQuery) -> int:
        container = await self._container("memories")
        conditions, parameters, partition_key = _memory_query_parts(query)
        sql = "SELECT VALUE COUNT(1) FROM c WHERE " + _AND_JOIN.join(conditions)
        results = await asyncio.to_thread(self._query, container, sql, parameters, partition_key)
        return int(results[0]) if results and isinstance(results[0], int | float) else 0

    async def _query_visible_memories(
        self,
        container: Any,
        conditions: list[str],
        parameters: list[dict[str, Any]],
        partition_key: str | None,
        query: MemoryCollectionQuery,
    ) -> list[dict[str, Any]]:
        # Modern documents use createdAt ordering and bounded SQL paging; legacy
        # documents lacking createdAt are merged and sorted without full scans
        # in the modern branch.
        modern = "IS_DEFINED(c.createdAt) AND IS_STRING(c.createdAt)"
        legacy = f"NOT ({modern})"
        modern_params = list(parameters)
        modern_sql = (
            _SELECT_ALL_WHERE + _AND_JOIN.join([*conditions, modern]) + " ORDER BY c.createdAt DESC"
        )
        if query.limit is not None:
            modern_sql += " OFFSET 0 LIMIT @window"
            modern_params.append({"name": "@window", "value": query.offset + query.limit})
        modern_items = await asyncio.to_thread(
            self._query, container, modern_sql, modern_params, partition_key
        )
        legacy_sql = _SELECT_ALL_WHERE + _AND_JOIN.join([*conditions, legacy])
        legacy_items = await asyncio.to_thread(
            self._query, container, legacy_sql, list(parameters), partition_key
        )
        merged = sorted(
            [*modern_items, *legacy_items],
            key=lambda document: (
                memory_timestamp(document),
                read_string(document, "id") or "",
            ),
            reverse=True,
        )
        end = None if query.limit is None else query.offset + query.limit
        return merged[query.offset : end]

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
        self: Any,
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


def _build_list_query(
    fields: Sequence[str] | None, filters: Mapping[str, str]
) -> tuple[str, list[dict[str, Any]]]:
    query = f"SELECT {_projection_clause(fields)} FROM c"
    if not filters:
        return query, []
    conditions: list[str] = []
    parameters: list[dict[str, Any]] = []
    for key, value in filters.items():
        if not _FIELD_NAME.match(key):
            raise ValueError(f"Invalid filter field: {key!r}")
        conditions.append(f"c.{key} = @{key}")
        parameters.append({"name": f"@{key}", "value": value})
    return query + " WHERE " + _AND_JOIN.join(conditions), parameters


def _deleted_condition() -> str:
    return (
        "(NOT IS_DEFINED(c.isDeleted) OR c.isDeleted = false OR c.isDeleted = 0) "
        "AND (NOT IS_DEFINED(c.deletedAt) OR c.deletedAt = null OR c.deletedAt = '')"
    )


def _memory_visibility_condition(
    query: MemoryCollectionQuery,
    parameters: list[dict[str, Any]],
) -> str | None:
    role = query.visibility.role
    if role is MemoryWellRole.OBSERVER:
        return "(NOT IS_DEFINED(c.isPrivate) OR c.isPrivate != true)"
    if role is MemoryWellRole.FULL_CONTRIBUTOR:
        contributor_id = query.visibility.contributor_id
        user_id = query.visibility.user_id
        conditions: list[str] = []
        if contributor_id and contributor_id.strip():
            parameters.append({"name": "@principalContributor", "value": contributor_id.lower()})
            conditions.append("LOWER(c.contributorId) = @principalContributor")
        if user_id and user_id.strip():
            parameters.append({"name": "@principalUser", "value": user_id})
            conditions.append("c.contributorId = @principalUser")
        return "(" + " OR ".join(conditions) + ")" if conditions else "false"
    return None


def _in_memory_scope_matches(document: Mapping[str, Any], query: MemoryCollectionQuery) -> bool:
    chronicle_id = read_string(document, "chronicleId")
    if query.chronicle_id is not None:
        return chronicle_id == query.chronicle_id
    if chronicle_id is not None and chronicle_id in query.chronicle_ids:
        return True
    return read_string(document, "householdId") == query.household_id


def _in_memory_memory_matches(document: Mapping[str, Any], query: MemoryCollectionQuery) -> bool:
    if not _in_memory_scope_matches(document, query):
        return False
    if (
        query.contributor_filter
        and read_string(document, "contributorId") != query.contributor_filter
    ):
        return False
    if not query.include_deleted and is_deleted(document):
        return False
    if query.since is not None and memory_timestamp(document) < query.since:
        return False
    return memory_visible_to_role(document, query.visibility) and _in_memory_search_matches(
        document, query
    )


def _in_memory_text_matches(document: Mapping[str, Any], search_text: str | None) -> bool:
    if not search_text:
        return True
    needle = search_text.casefold()
    fields = [
        read_string(document, "text") or "",
        read_string(document, "body") or "",
        read_string(document, "topic") or "",
        read_string(document, "authorAlias") or "",
    ]
    raw_tags = document.get("tags")
    if isinstance(raw_tags, list):
        fields.extend(str(tag) for tag in raw_tags)
    return any(needle in value.casefold() for value in fields)


def _in_memory_tags(document: Mapping[str, Any]) -> set[str]:
    raw_tags = document.get("tags")
    return {str(tag).casefold() for tag in raw_tags} if isinstance(raw_tags, list) else set()


def _in_memory_date_matches(document: Mapping[str, Any], date_from: Any, date_to: Any) -> bool:
    if date_from is None and date_to is None:
        return True
    document_time = memory_effective_date(document)
    if document_time is None:
        return False
    return not (
        (date_from is not None and document_time < date_from)
        or (date_to is not None and document_time > date_to)
    )


def _in_memory_search_matches(document: Mapping[str, Any], query: MemoryCollectionQuery) -> bool:
    if query.tag_filter and query.tag_filter.casefold() not in _in_memory_tags(document):
        return False
    return _in_memory_text_matches(document, query.search_text) and _in_memory_date_matches(
        document, query.date_from, query.date_to
    )


def _cosmos_date_shape(field: str) -> str:
    return (
        f"(IS_DEFINED({field}) AND IS_STRING({field}) AND LENGTH({field}) >= 10 "
        f"AND SUBSTRING({field}, 4, 1) = '-' AND SUBSTRING({field}, 7, 1) = '-' "
        f"AND SUBSTRING({field}, 0, 4) >= '0001' AND SUBSTRING({field}, 0, 4) <= '9999' "
        f"AND SUBSTRING({field}, 5, 2) >= '01' AND SUBSTRING({field}, 5, 2) <= '12' "
        f"AND SUBSTRING({field}, 8, 2) >= '01' AND SUBSTRING({field}, 8, 2) <= '31')"
    )


def _memory_search_conditions(
    query: MemoryCollectionQuery,
    conditions: list[str],
    parameters: list[dict[str, Any]],
) -> None:
    if query.search_text:
        conditions.append(
            "(CONTAINS(LOWER(c.text), @searchText) OR CONTAINS(LOWER(c.body), @searchText) "
            "OR CONTAINS(LOWER(c.topic), @searchText) OR "
            "CONTAINS(LOWER(c.authorAlias), @searchText))"
        )
        parameters.append({"name": "@searchText", "value": query.search_text.casefold()})
    if query.tag_filter:
        conditions.append("EXISTS(SELECT VALUE t FROM t IN c.tags WHERE LOWER(t) = @tagFilter)")
        parameters.append({"name": "@tagFilter", "value": query.tag_filter.casefold()})
    has_date_bounds = query.date_from is not None or query.date_to is not None
    if has_date_bounds:
        valid_date = _cosmos_date_shape("c.date")
        valid_created = _cosmos_date_shape("c.createdAt")
        date_clause: list[str] = []
        created_clause: list[str] = []
        if query.date_from is not None:
            date_clause.append("c.date >= @dateFrom")
            created_clause.append("c.createdAt >= @dateFromIso")
            parameters.append({"name": "@dateFrom", "value": query.date_from.strftime("%Y-%m-%d")})
            parameters.append({"name": "@dateFromIso", "value": iso(query.date_from)})
        if query.date_to is not None:
            date_clause.append("c.date <= @dateTo")
            created_clause.append("c.createdAt <= @dateToIso")
            parameters.append({"name": "@dateTo", "value": query.date_to.strftime("%Y-%m-%d")})
            parameters.append({"name": "@dateToIso", "value": iso(query.date_to)})
        conditions.append(
            f"(({valid_date} AND {' AND '.join(date_clause)}) OR "
            f"((NOT {valid_date}) AND {valid_created} AND {' AND '.join(created_clause)}))"
        )


def _memory_query_parts(
    query: MemoryCollectionQuery,
) -> tuple[list[str], list[dict[str, Any]], str | None]:
    conditions: list[str] = []
    parameters: list[dict[str, Any]] = []
    partition_key: str | None = None
    if query.chronicle_id is not None:
        conditions.append("c.chronicleId = @chronicleId")
        parameters.append({"name": "@chronicleId", "value": query.chronicle_id})
        partition_key = query.chronicle_id
    elif query.chronicle_ids:
        conditions.append(
            "(ARRAY_CONTAINS(@chronicleIds, c.chronicleId) OR c.householdId = @householdId)"
        )
        parameters.append({"name": "@chronicleIds", "value": list(query.chronicle_ids)})
        parameters.append({"name": "@householdId", "value": query.household_id})
    else:
        conditions.append("c.householdId = @householdId")
        parameters.append({"name": "@householdId", "value": query.household_id})
    if query.contributor_filter:
        conditions.append("c.contributorId = @contributorFilter")
        parameters.append({"name": "@contributorFilter", "value": query.contributor_filter})
    if not query.include_deleted:
        conditions.append(_deleted_condition())
    if query.since is not None:
        since_utc = query.since.astimezone(UTC)
        conditions.append(
            "((IS_DEFINED(c.createdAt) AND IS_STRING(c.createdAt) "
            "AND c.createdAt >= @sinceIso) OR "
            "(IS_DEFINED(c.date) AND IS_STRING(c.date) AND c.date >= @sinceDate))"
        )
        parameters.append({"name": "@sinceIso", "value": iso(since_utc)})
        parameters.append({"name": "@sinceDate", "value": since_utc.strftime("%Y-%m-%d")})
    visibility = _memory_visibility_condition(query, parameters)
    if visibility is not None:
        conditions.append(visibility)
    _memory_search_conditions(query, conditions, parameters)
    return conditions, parameters, partition_key
