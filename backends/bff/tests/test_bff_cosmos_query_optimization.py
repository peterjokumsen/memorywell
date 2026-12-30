from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from azure.cosmos.exceptions import CosmosResourceNotFoundError

from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.instance_owner import BffInstanceOwnerService
from memorywell_bff.models import (
    CALENDAR_DATE_PATTERN,
    CALENDAR_TIMESTAMP_PATTERN,
    MemoryCollectionQuery,
    MemoryQueryVisibility,
    parse_calendar_date,
    parse_calendar_timestamp,
)
from memorywell_bff.session import BffSessionService
from memorywell_bff.store import CosmosEntityStore, InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal, MemoryWellRole


class FakeContainer:
    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.calls: list[dict[str, Any]] = []
        self.read_error: Exception | None = None
        self.query_handler: Any = None

    def read(self) -> dict[str, Any]:
        self.calls.append({"op": "read_container"})
        if self.read_error is not None:
            raise self.read_error
        return {"id": "container"}

    def read_item(self, item: str, partition_key: str) -> dict[str, Any]:
        self.calls.append({"op": "read_item", "item": item, "partition_key": partition_key})
        if item not in self.docs:
            raise CosmosResourceNotFoundError(message="not found")
        return dict(self.docs[item])

    def upsert_item(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"op": "upsert", "body": dict(body)})
        stored = {**dict(body), "_etag": "etag-1"}
        self.docs[str(body.get("id"))] = stored
        return dict(stored)

    def replace_item(
        self, item: str, body: dict[str, Any], etag: str, match_condition: Any
    ) -> dict[str, Any]:
        del etag, match_condition
        self.calls.append({"op": "replace", "item": item})
        stored = {**dict(body), "_etag": "etag-2"}
        self.docs[item] = stored
        return dict(stored)

    def delete_item(
        self, item: str, partition_key: str, etag: str | None = None, match_condition: Any = None
    ) -> None:
        del partition_key, etag, match_condition
        self.calls.append({"op": "delete", "item": item})
        self.docs.pop(item, None)

    def query_items(
        self,
        query: str,
        parameters: list[dict[str, Any]],
        partition_key: str | None = None,
        enable_cross_partition_query: bool | None = None,
    ) -> list[dict[str, Any]]:
        call = {
            "op": "query",
            "query": query,
            "parameters": list(parameters),
            "partition_key": partition_key,
            "enable_cross_partition_query": enable_cross_partition_query,
        }
        self.calls.append(call)
        if self.query_handler is not None:
            return list(self.query_handler(query, parameters))
        return []


class FakeDatabase:
    def __init__(self, containers: dict[str, FakeContainer]) -> None:
        self.containers = containers
        self.calls: list[str] = []

    def get_container_client(self, container_id: str) -> FakeContainer:
        self.calls.append(container_id)
        return self.containers.setdefault(container_id, FakeContainer())


class FakeCosmosClient:
    def __init__(self) -> None:
        self.containers: dict[str, FakeContainer] = {}
        self.database_id: str | None = None
        self.database: FakeDatabase | None = None
        self.closed = False

    def get_database_client(self, database_id: str) -> FakeDatabase:
        self.database_id = database_id
        self.database = FakeDatabase(self.containers)
        return self.database

    def close(self) -> None:
        self.closed = True


def _cosmos_store(monkeypatch: pytest.MonkeyPatch) -> tuple[CosmosEntityStore, FakeCosmosClient]:
    client = FakeCosmosClient()
    monkeypatch.setattr(
        "memorywell_bff.store.CosmosConfiguration.create_client",
        staticmethod(lambda _settings: client),
    )
    store = CosmosEntityStore({"COSMOS_ENDPOINT": "https://example.documents.azure.com/"})
    return store, client


async def test_cosmos_store_reuses_proxies_and_never_runtime_provisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, client = _cosmos_store(monkeypatch)
    await store.upsert_async("contributors", {"id": "c1", "householdId": "h1"})
    await store.find_async("contributors", "c1", "h1")
    await store.list_async("contributors", {"householdId": "h1"})
    await store.upsert_async("contributors", {"id": "c2", "householdId": "h1"})

    assert client.database_id == "memorywell"
    assert client.database is not None
    assert client.database.calls == ["contributors"]
    container = client.containers["contributors"]
    assert [call["op"] for call in container.calls].count("read_container") == 1
    assert not hasattr(client, "create_database_if_not_exists")
    assert not hasattr(client, "create_container_if_not_exists")


async def test_cosmos_store_fails_visibly_for_missing_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, client = _cosmos_store(monkeypatch)
    container = FakeContainer()
    container.read_error = CosmosResourceNotFoundError(message="missing container")
    client.containers["contributors"] = container

    with pytest.raises(CosmosResourceNotFoundError):
        await store.list_async("contributors", {"householdId": "h1"})
    assert container.calls == [{"op": "read_container"}]

    healthy, healthy_client = _cosmos_store(monkeypatch)
    missing = healthy_client.containers.setdefault("contributors", FakeContainer())
    assert await healthy.find_async("contributors", "missing", "h1") is None
    assert missing.calls[-1] == {
        "op": "read_item",
        "item": "missing",
        "partition_key": "h1",
    }


async def test_cosmos_store_uses_partition_keys_projections_and_point_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, client = _cosmos_store(monkeypatch)
    container = client.containers.setdefault("contributors", FakeContainer())
    container.docs["c1"] = {"id": "c1", "householdId": "h1", "role": "Owner"}

    def handler(_query: str, _params: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"id": "c1", "role": "Owner"}]

    container.query_handler = handler

    projected = await store.list_projected_async(
        "contributors", {"householdId": "h1"}, ("id", "role")
    )
    assert projected == [{"id": "c1", "role": "Owner"}]
    call = container.calls[-1]
    assert call["query"] == ("SELECT c.id, c.role FROM c WHERE c.householdId = @householdId")
    assert call["parameters"] == [{"name": "@householdId", "value": "h1"}]
    assert call["partition_key"] == "h1"
    assert call["enable_cross_partition_query"] is False

    await store.list_projected_async("contributors", {"userId": "u1"}, ("id",))
    cross_call = container.calls[-1]
    assert "WHERE c.userId = @userId" in cross_call["query"]
    assert cross_call["partition_key"] is None
    assert cross_call["enable_cross_partition_query"] is True

    chronicles = client.containers.setdefault("chronicles", FakeContainer())
    chronicles.query_handler = lambda _query, _params: [{"id": "c1", "householdId": "h1"}]
    found = await store.find_projected_async("chronicles", "c1", None, ("id", "householdId"))
    assert found == {"id": "c1", "householdId": "h1"}
    assert chronicles.calls[-1]["query"] == ("SELECT c.id, c.householdId FROM c WHERE c.id = @id")

    households = client.containers.setdefault("households", FakeContainer())
    households.docs["h1"] = {"id": "h1", "name": "Home"}
    listed = await store.list_by_ids_async("households", ["h1", "missing"])
    assert [doc["id"] for doc in listed] == ["h1"]
    assert [call["op"] for call in households.calls].count("read_item") == 2
    assert households.calls[-1]["partition_key"] == "missing"


async def test_cosmos_memory_query_pushdown_observer_visibility_and_paging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, client = _cosmos_store(monkeypatch)
    container = client.containers.setdefault("memories", FakeContainer())
    modern = [
        {"id": "m3", "createdAt": "2026-12-03T00:00:00Z", "isPrivate": False},
        {"id": "m2", "createdAt": "2026-12-02T00:00:00Z", "isPrivate": False},
    ]
    legacy = [{"id": "legacy", "date": "2026-12-01"}]

    def handle(query: str, _params: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return legacy if "NOT (IS_DEFINED(c.createdAt)" in query else modern

    container.query_handler = handle
    query = MemoryCollectionQuery(
        household_id="h1",
        chronicle_id=None,
        chronicle_ids=("c1", "c2"),
        contributor_filter=None,
        visibility=MemoryQueryVisibility(role=MemoryWellRole.OBSERVER),
        include_deleted=False,
        since=datetime(2026, 12, 1, tzinfo=UTC),
        offset=1,
        limit=2,
    )
    result = await store.query_memories_async(query)
    assert [doc["id"] for doc in result] == ["m2", "legacy"]
    query_calls = [call for call in container.calls if call["op"] == "query"]
    assert len(query_calls) == 2
    modern_call, legacy_call = query_calls
    assert "ARRAY_CONTAINS(@chronicleIds, c.chronicleId)" in modern_call["query"]
    assert "c.isPrivate != true" in modern_call["query"]
    assert "ORDER BY c.createdAt DESC" in modern_call["query"]
    assert "OFFSET 0 LIMIT @window" in modern_call["query"]
    params = {item["name"]: item["value"] for item in modern_call["parameters"]}
    assert params["@window"] == 3
    assert params["@chronicleIds"] == ["c1", "c2"]
    assert params["@sinceIso"] == "2026-12-01T00:00:00.0000000+00:00"
    assert params["@sinceDate"] == "2026-12-01"
    assert modern_call["partition_key"] is None
    assert legacy_call["partition_key"] is None


async def test_cosmos_memory_query_pushdown_contributor_and_owner_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, client = _cosmos_store(monkeypatch)
    container = client.containers.setdefault("memories", FakeContainer())
    container.query_handler = lambda _query, _params: []
    contributor_query = MemoryCollectionQuery(
        household_id="h1",
        chronicle_id="c1",
        chronicle_ids=("c1",),
        contributor_filter="contrib-9",
        visibility=MemoryQueryVisibility(
            role=MemoryWellRole.FULL_CONTRIBUTOR,
            contributor_id="Contrib-1",
            user_id="user-1",
        ),
        include_deleted=True,
        since=None,
        offset=0,
        limit=5,
    )
    await store.query_memories_async(contributor_query)
    contributor_call = container.calls[-1]
    assert contributor_call["partition_key"] == "c1"
    assert "LOWER(c.contributorId) = @principalContributor" in contributor_call["query"]
    assert "c.contributorId = @principalUser" in contributor_call["query"]
    assert "c.contributorId = @contributorFilter" in contributor_call["query"]
    assert "isDeleted" not in contributor_call["query"]

    owner_query = MemoryCollectionQuery(
        household_id="h1",
        chronicle_id=None,
        chronicle_ids=(),
        contributor_filter=None,
        visibility=MemoryQueryVisibility(role=MemoryWellRole.OWNER),
        include_deleted=False,
        since=None,
        offset=5,
        limit=2,
    )
    container.calls.clear()
    await store.query_memories_async(owner_query)
    owner_queries = [call for call in container.calls if call["op"] == "query"]
    assert len(owner_queries) == 2
    owner_call = owner_queries[0]
    assert "ORDER BY c.createdAt DESC" in owner_call["query"]
    assert "OFFSET 0 LIMIT @window" in owner_call["query"]
    assert "c.isPrivate" not in owner_call["query"]
    assert "c.householdId = @householdId" in owner_call["query"]
    owner_params = {item["name"]: item["value"] for item in owner_call["parameters"]}
    assert owner_params["@window"] == 7


class CountingStore(InMemoryBffCosmosStore):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str]] = []

    async def list_async(self, entity: str, filters: Any) -> list[dict[str, Any]]:
        self.calls.append(("list", entity))
        return await super().list_async(entity, filters)

    async def list_projected_async(
        self, entity: str, filters: Any, fields: Any = None
    ) -> list[dict[str, Any]]:
        self.calls.append(("list_projected", entity))
        return await super().list_projected_async(entity, filters, fields)

    async def list_by_ids_async(
        self, entity: str, document_ids: Any, fields: Any = None
    ) -> list[dict[str, Any]]:
        self.calls.append(("list_by_ids", entity))
        return await super().list_by_ids_async(entity, document_ids, fields)

    async def find_async(
        self, entity: str, document_id: str, partition_key: str | None
    ) -> dict[str, Any] | None:
        self.calls.append(("find", entity))
        return await super().find_async(entity, document_id, partition_key)

    async def find_projected_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str | None,
        fields: Any = None,
    ) -> dict[str, Any] | None:
        self.calls.append(("find_projected", entity))
        return await super().find_projected_async(entity, document_id, partition_key, fields)

    async def query_memories_async(self, query: MemoryCollectionQuery) -> list[dict[str, Any]]:
        self.calls.append(("query_memories", "memories"))
        return await super().query_memories_async(query)


def principal(user_id: str = "owner-1") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(user_id, user_id, "aad")


async def seed_optimization_data(store: CountingStore, memory_count: int = 25) -> None:
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-owner",
            "householdId": "h1",
            "userId": "owner-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-other-owner",
            "householdId": "h1",
            "userId": "owner-2",
            "name": "Other",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-writer",
            "householdId": "h1",
            "userId": "writer-1",
            "name": "Writer",
            "role": "Full Contributor",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-observer",
            "householdId": "h1",
            "userId": "observer-1",
            "name": "Observer",
            "role": "Observer",
            "identityProvider": "aad",
        },
    )
    for index in range(3):
        await store.upsert_async(
            "chronicles",
            {"id": f"c{index + 1}", "householdId": "h1", "name": f"Child {index + 1}"},
        )
    for index in range(memory_count):
        await store.upsert_async(
            "memories",
            {
                "id": f"m{index:03d}",
                "householdId": "h1",
                "chronicleId": f"c{(index % 3) + 1}",
                "contributorId": "contrib-owner",
                "text": f"Memory {index}",
                "createdAt": f"2026-12-{(index % 28) + 1:02d}T00:00:{index:02d}Z",
            },
        )


async def test_cosmos_search_filters_and_count_are_pushed_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, client = _cosmos_store(monkeypatch)
    container = client.containers.setdefault("memories", FakeContainer())
    container.query_handler = lambda _query, _params: (
        [3] if "COUNT(1)" in _query else [{"id": "m1", "createdAt": "2026-01-02T00:00:00Z"}]
    )
    query = MemoryCollectionQuery(
        household_id="h1",
        chronicle_id="c1",
        chronicle_ids=("c1",),
        contributor_filter=None,
        visibility=MemoryQueryVisibility(role=MemoryWellRole.OBSERVER),
        include_deleted=False,
        since=None,
        offset=0,
        limit=5,
        search_text="Lake",
        tag_filter="Family",
        date_from=datetime(2026, 1, 1, tzinfo=UTC),
        date_to=datetime(2026, 1, 31, tzinfo=UTC),
    )
    results = await store.query_memories_async(query)
    assert results
    call = container.calls[-1]
    assert "CONTAINS(LOWER(c.text), @searchText)" in call["query"]
    assert "FROM t IN c.tags WHERE LOWER(t) = @tagFilter" in call["query"]
    assert "c.date >= @dateFrom" in call["query"]
    assert "c.date <= @dateTo" in call["query"]
    params = {item["name"]: item["value"] for item in call["parameters"]}
    assert params["@searchText"] == "lake"
    assert params["@tagFilter"] == "family"
    assert params["@dateFrom"] == "2026-01-01"
    assert await store.count_memories_async(query) == 3
    assert "SELECT VALUE COUNT(1) FROM c WHERE" in container.calls[-1]["query"]


async def test_bounded_query_count_for_household_and_chronicle_memory_lists() -> None:
    store = CountingStore()
    await seed_optimization_data(store, memory_count=5)
    service = BffCrudService(store, BffAuthorizationService(store))

    store.calls.clear()
    result = await service.collection_async(
        principal(), "memories", "GET", {"householdId": "h1"}, None
    )
    assert result.status_code == 200
    household_calls = list(store.calls)
    assert household_calls.count(("query_memories", "memories")) == 1
    assert household_calls.count(("list_projected", "chronicles")) == 1
    assert household_calls.count(("list_projected", "contributors")) == 1
    assert len(household_calls) <= 7

    store.calls.clear()
    chronicle_result = await service.collection_async(
        principal(), "memories", "GET", {"chronicleId": "c1", "limit": "10"}, None
    )
    assert chronicle_result.status_code == 200
    chronicle_calls = list(store.calls)
    assert chronicle_calls.count(("query_memories", "memories")) == 1
    assert ("list_projected", "chronicles") not in chronicle_calls
    assert len(chronicle_calls) <= 4


async def test_sparse_owner_pages_and_multi_chronicle_visibility_parity() -> None:
    store = InMemoryBffCosmosStore()
    for contributor_id, user_id, role in [
        ("owner-a", "owner-1", "Owner"),
        ("owner-b", "owner-2", "Owner"),
        ("writer", "writer-1", "Full Contributor"),
        ("observer", "observer-1", "Observer"),
    ]:
        await store.upsert_async(
            "contributors",
            {
                "id": contributor_id,
                "householdId": "h1",
                "userId": user_id,
                "name": user_id,
                "role": role,
                "identityProvider": "aad",
            },
        )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "One"})
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h1", "name": "Two"})
    documents = [
        ("hidden-private-owner", "c1", "owner-b", True, "2026-12-20T00:00:00Z"),
        ("hidden-deleted", "c1", "owner-a", False, "2026-12-19T00:00:00Z"),
        ("writer-private", "c1", "writer", True, "2026-12-18T00:00:00Z"),
        ("public-c2", "c2", "owner-a", False, "2026-12-17T00:00:00Z"),
        ("observer-hidden", "c2", "writer", True, "2026-12-16T00:00:00Z"),
    ]
    for memory_id, chronicle_id, contributor_id, private, created_at in documents:
        await store.upsert_async(
            "memories",
            {
                "id": memory_id,
                "householdId": "h1",
                "chronicleId": chronicle_id,
                "contributorId": contributor_id,
                "isPrivate": private,
                "isDeleted": memory_id == "hidden-deleted",
                "createdAt": created_at,
            },
        )
    await store.upsert_async(
        "memories",
        {
            "id": "legacy-direct",
            "householdId": "h1",
            "contributorId": "owner-a",
            "date": "2026-12-10",
        },
    )
    service = BffCrudService(store, BffAuthorizationService(store))

    owner_page = await service.collection_async(
        principal("owner-1"),
        "memories",
        "GET",
        {"householdId": "h1", "limit": "2"},
        None,
    )
    assert [doc["id"] for doc in json.loads(owner_page.body)] == [
        "writer-private",
        "public-c2",
    ]

    owner_second = await service.collection_async(
        principal("owner-1"),
        "memories",
        "GET",
        {"householdId": "h1", "limit": "2", "offset": "2"},
        None,
    )
    assert [doc["id"] for doc in json.loads(owner_second.body)] == [
        "observer-hidden",
        "legacy-direct",
    ]

    observer_page = await service.collection_async(
        principal("observer-1"),
        "memories",
        "GET",
        {"householdId": "h1"},
        None,
    )
    assert [doc["id"] for doc in json.loads(observer_page.body)] == [
        "public-c2",
        "legacy-direct",
    ]

    writer_page = await service.collection_async(
        principal("writer-1"),
        "memories",
        "GET",
        {"householdId": "h1"},
        None,
    )
    assert [doc["id"] for doc in json.loads(writer_page.body)] == [
        "writer-private",
        "observer-hidden",
    ]

    chronicle_page = await service.collection_async(
        principal("owner-1"),
        "memories",
        "GET",
        {"chronicleId": "c1"},
        None,
    )
    assert [doc["id"] for doc in json.loads(chronicle_page.body)] == ["writer-private"]


async def test_request_scoped_authorization_cache_is_not_shared_across_requests() -> None:
    store = CountingStore()
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-observer",
            "householdId": "h1",
            "userId": "observer-1",
            "name": "Observer",
            "role": "Observer",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "One"})
    service = BffCrudService(store, BffAuthorizationService(store))
    observer = principal("observer-1")

    denied = await service.collection_async(
        observer, "memories", "GET", {"householdId": "h1", "limit": "1"}, None
    )
    assert denied.status_code == 200
    store.calls.clear()
    again = await service.collection_async(
        observer, "memories", "GET", {"householdId": "h1", "limit": "1"}, None
    )
    assert again.status_code == 200
    assert ("list_projected", "contributors") in store.calls

    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-observer",
            "householdId": "h1",
            "userId": "observer-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    session = BffSessionService(
        BffAuthorizationService(store), BffInstanceOwnerService(store), store
    )
    result = await session.get_async(observer)
    assert json.loads(result.body)["memberships"][0]["role"] == "Owner"


async def test_cosmos_historical_date_filter_precedence_and_count_share_conditions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, client = _cosmos_store(monkeypatch)
    container = client.containers.setdefault("memories", FakeContainer())
    container.query_handler = lambda query, _params: [2] if "COUNT(1)" in query else []
    query = MemoryCollectionQuery(
        household_id="h1",
        chronicle_id="c1",
        chronicle_ids=("c1",),
        contributor_filter=None,
        visibility=MemoryQueryVisibility(role=MemoryWellRole.OWNER),
        include_deleted=False,
        since=None,
        offset=0,
        limit=None,
        date_from=datetime(2026, 1, 1, tzinfo=UTC),
        date_to=datetime(2026, 1, 31, tzinfo=UTC),
    )
    await store.query_memories_async(query)
    list_call = container.calls[-1]["query"]
    assert "REGEXMATCH(c.date, @calendarDatePattern)" in list_call
    assert "REGEXMATCH(c.createdAt, @calendarTimestampPattern)" in list_call
    assert "NOT (IS_DEFINED(c.date)" in list_call
    assert "IS_DEFINED(c.createdAt)" in list_call
    params = {item["name"]: item["value"] for item in container.calls[-1]["parameters"]}
    assert params["@dateFrom"] == "2026-01-01"
    assert params["@dateTo"] == "2026-01-31"
    assert params["@dateFromIso"].startswith("2026-01-01T00:00:00")
    assert params["@dateToIso"].startswith("2026-01-31T00:00:00")
    assert params["@calendarDatePattern"] == CALENDAR_DATE_PATTERN
    assert params["@calendarTimestampPattern"] == CALENDAR_TIMESTAMP_PATTERN
    for value, valid in (
        ("2024-02-29", True),
        ("2025-02-29", False),
        ("1900-02-29", False),
        ("2000-02-29", True),
        ("2026-04-31", False),
        ("2026-1-5", False),
        ("2026-01-31", True),
    ):
        assert (parse_calendar_date(value) is not None) is valid, value
    assert await store.count_memories_async(query) == 2
    count_call = container.calls[-1]["query"]
    assert "REGEXMATCH(c.date, @calendarDatePattern)" in count_call
    assert "c.date >= @dateFrom" in count_call
    assert "NOT (IS_DEFINED(c.date)" in count_call
    assert "c.createdAt >= @dateFromIso" in count_call
    assert "c.createdAt <= @dateToIso" in count_call


def test_calendar_timestamp_validation_accepts_all_valid_hours_and_rejects_invalid() -> None:
    assert "2[0-3]" in CALENDAR_TIMESTAMP_PATTERN
    for value, expected_hour in (
        ("2026-01-31", 0),
        ("2026-01-31T00:00:00Z", 0),
        ("2026-01-31 20:15:30", 20),
        ("2026-01-31T23:59:59.123Z", 23),
        ("2026-01-31T20:00:00.123456", 20),
        ("2024-02-29T22:30:00+02:00", 22),
        ("2026-01-31T21:00:00-01:30", 21),
    ):
        parsed = parse_calendar_timestamp(value)
        assert parsed is not None, value
        assert parsed.hour == expected_hour, value
    for invalid in (
        "2026-01-31T24:00:00Z",
        "2026-01-31T25:00:00Z",
        "2026-01-31T20:60:00Z",
        "2026-01-31T20:00:60Z",
        "2026-01-31T20:00:00+24:00",
        "2026-01-31T20:00:00+02:60",
        "2026-01-31T20:00:00.+00:00",
        "2025-02-29T20:00:00Z",
        "1900-02-29T20:00:00Z",
        "2026-04-31T20:00:00Z",
        "2026-1-5T20:00:00Z",
        "2026-01-31T20:00Z",
    ):
        assert parse_calendar_timestamp(invalid) is None, invalid
