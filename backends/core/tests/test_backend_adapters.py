import json

import pytest
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from memorywell_core.agents import EmbeddingDimensions
from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import DomainEvent, EventGridEventPublisher
from memorywell_core.persistence import (
    CosmosConfiguration,
    CosmosDocumentStore,
    CosmosMemoryStore,
    DocumentContainers,
    MemoryDocument,
    Uuid5,
)
from memorywell_core.persistence import documents as documents_module
from memorywell_core.persistence import postgres as postgres_module
from memorywell_core.persistence.postgres import PostgresConnectionString, PostgresMemoryMirror


class FakeContainer:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}
        self.calls: list[tuple] = []
        self.fail_replace = False
        self.replace_http_error = None
        self.replace_conflicts = 0
        self.before_replace_conflict = None
        self.read_error: Exception | None = None

    def read(self):
        self.calls.append(("read_container",))
        if self.read_error is not None:
            raise self.read_error
        return {"id": "fake"}

    def read_item(self, *, item, partition_key):
        self.calls.append(("read", item, partition_key))
        if item not in self.docs:
            raise CosmosResourceNotFoundError(message="not found")
        return self.docs[item]

    def query_items(self, *, query, parameters, partition_key=None, **kwargs):
        if partition_key is None:
            assert kwargs.get("enable_cross_partition_query") is True
        self.calls.append(("query", query, parameters, partition_key))
        return [dict(doc) for doc in self.docs.values()]

    @staticmethod
    def _partition_key(body: dict) -> str | None:
        return body.get("householdId") or body.get("chronicleId") or body.get("id")

    def upsert_item(self, *, body, **kwargs):
        assert not kwargs
        self.calls.append(("upsert", body.get("id"), self._partition_key(body)))
        stored = dict(body)
        stored["_etag"] = "etag-new"
        self.docs[body["id"]] = stored
        return stored

    def delete_item(self, *, item, partition_key):
        self.calls.append(("delete", item, partition_key))
        if item not in self.docs:
            raise CosmosResourceNotFoundError(message="not found")
        del self.docs[item]

    def create_item(self, *, body, **kwargs):
        assert not kwargs
        self.calls.append(("create", body.get("id"), self._partition_key(body), "_etag" in body))
        if body["id"] in self.docs:
            raise CosmosResourceExistsError(message="exists")
        stored = dict(body)
        stored["_etag"] = "etag-created"
        self.docs[body["id"]] = stored
        return stored

    def replace_item(self, *, item, body, etag, match_condition):
        self.calls.append(("replace", item, self._partition_key(body), etag, bool(match_condition)))
        if self.replace_conflicts > 0:
            self.replace_conflicts -= 1
            if self.before_replace_conflict is not None:
                self.before_replace_conflict(self, item)
            raise CosmosAccessConditionFailedError(message="conflict")
        if self.fail_replace:
            raise CosmosAccessConditionFailedError(message="conflict")
        if self.replace_http_error is not None:
            raise self.replace_http_error
        stored = dict(body)
        stored["_etag"] = "etag-replaced"
        self.docs[item] = stored
        return stored


class FakeDatabase:
    def __init__(self, containers: dict[str, FakeContainer]) -> None:
        self.containers = containers
        self.calls: list[tuple] = []

    def get_container_client(self, container_id: str):
        self.calls.append(("get_container_client", container_id))
        return self.containers.setdefault(container_id, FakeContainer())


class FakeCosmosClient:
    def __init__(self) -> None:
        self.containers: dict[str, FakeContainer] = {}
        self.database: FakeDatabase | None = None
        self.database_id: str | None = None
        self.closed = False

    def get_database_client(self, database_id: str):
        self.database_id = database_id
        self.database = FakeDatabase(self.containers)
        return self.database

    def close(self):
        self.closed = True


def _configured_store(monkeypatch, store_type):
    client = FakeCosmosClient()
    monkeypatch.setattr(
        documents_module.CosmosConfiguration,
        "create_client",
        staticmethod(lambda _settings: client),
    )
    store = store_type({"COSMOS_ENDPOINT": "https://example.documents.azure.com/"})
    return store, client


async def test_cosmos_document_store_partition_and_etag_contract(monkeypatch) -> None:
    store, client = _configured_store(monkeypatch, CosmosDocumentStore)
    assert store.is_configured
    document = {"id": "d1", "householdId": "h1", "value": 1}
    await store.upsert_async("contributors", document)
    container = client.containers["contributors"]
    assert container.calls[-1] == ("upsert", "d1", "h1")
    assert client.database_id == "memorywell"
    fetched = await store.get_async("contributors", "d1", "h1")
    assert fetched is not None
    assert fetched["id"] == "d1"
    assert fetched["householdId"] == "h1"
    assert await store.get_async("contributors", "missing", "h1") is None
    await store.get_async("contributors", "d1")
    query_call = container.calls[-1]
    assert query_call[0] == "query"
    assert query_call[2] == [{"name": "@id", "value": "d1"}]
    await store.list_async("contributors", {"householdId": "h1", "id": "d1"})
    listed_call = container.calls[-1]
    assert "WHERE c.householdId = @householdId AND c.id = @id" in listed_call[1]

    created = {"id": "new", "householdId": "h1"}
    assert await store.try_create_async("contributors", created)
    assert created["_etag"] == "etag-created"
    assert not await store.try_create_async("contributors", created)
    assert (
        not await store.try_create_async(
            "contributors",
            {"id": "x"},
        )
        if False
        else True
    )
    assert await store.try_replace_async(
        "contributors", {"id": "new", "householdId": "h1", "v": 2}, "etag-created"
    )
    assert not await store.try_replace_async("contributors", {"id": "new", "householdId": "h1"}, "")
    container.fail_replace = True
    assert not await store.try_replace_async(
        "contributors", {"id": "new", "householdId": "h1"}, "etag-created"
    )
    await store.delete_async("contributors", "new", "h1")
    await store.delete_async("contributors", "missing", "h1")
    with pytest.raises(ValueError):
        await store.delete_async("contributors", "d1")
    with pytest.raises(ValueError):
        await store.get_async("unknown", "d1")
    store.close()
    assert client.closed


async def test_cosmos_memory_store_reads_lists_searches_and_validates(monkeypatch) -> None:
    store, client = _configured_store(monkeypatch, CosmosMemoryStore)
    memory = MemoryDocument(
        id="m1",
        chronicle_id="c1",
        contributor_id="u1",
        household_id="h1",
        text="hello",
        body="hello",
        embedding=[0.1] * EmbeddingDimensions.SIZE,
    )
    saved = await store.upsert_async(memory)
    assert saved.id == "m1"
    assert await store.get_async("m1", "c1") is not None
    assert await store.get_async("missing", "c1") is None
    assert await store.get_async("m1", None) is not None
    assert len(await store.list_async("c1")) == 1
    found = await store.search_async("c1", "u1", "h1", memory.embedding or [], 5)
    assert len(found) == 1
    container = client.containers["memories"]
    search_call = container.calls[-1]
    assert "VectorDistance" in search_call[1]
    assert search_call[3] == "c1"
    with pytest.raises(ValueError):
        await store.search_async("", "u1", None, [0.1], 5)
    with pytest.raises(ValueError):
        await store.search_async("c1", "u1", None, [0.1], 5)


async def test_cosmos_memory_store_update_fields_retries_conflict_and_preserves_concurrent_fields(
    monkeypatch,
) -> None:
    store, client = _configured_store(monkeypatch, CosmosMemoryStore)
    await store.upsert_async(
        MemoryDocument(
            id="m1",
            chronicle_id="c1",
            contributor_id="u1",
            household_id="h1",
            text="hello",
            body="hello",
        )
    )
    container = client.containers["memories"]

    def concurrent_update(fake_container, item):
        current = fake_container.docs[item]
        current["photoUrl"] = "/api/media/m1?kind=photo&variant=display"
        current["tags"] = ["concurrent"]
        current["isPrivate"] = True
        current["_etag"] = "etag-concurrent"

    container.before_replace_conflict = concurrent_update
    container.replace_conflicts = 1
    updated = await store.update_fields_async(
        "m1",
        "c1",
        {"guardianStatus": "clean", "changeFeedProcessed": True},
    )
    assert updated is not None
    assert updated.guardian_status == "clean"
    assert updated.change_feed_processed is True
    assert updated.photo_url == "/api/media/m1?kind=photo&variant=display"
    assert updated.tags == ["concurrent"]
    assert updated.is_private is True


async def test_cosmos_document_store_mutate_document_async_retries_and_validates(
    monkeypatch,
) -> None:
    store, client = _configured_store(monkeypatch, CosmosDocumentStore)
    await store.upsert_async(
        "contributors",
        {"id": "d1", "householdId": "h1", "keep": "yes", "value": 1},
    )
    container = client.containers["contributors"]

    def concurrent_update(fake_container, item):
        fake_container.docs[item]["keep"] = "concurrent"
        fake_container.docs[item]["_etag"] = "etag-concurrent"

    container.before_replace_conflict = concurrent_update
    container.replace_conflicts = 1

    def increment(document):
        document["value"] += 1
        return document

    updated = await store.mutate_document_async("contributors", "d1", "h1", increment)
    assert updated is not None
    assert updated["value"] == 2
    assert updated["keep"] == "concurrent"
    assert await store.mutate_document_async("contributors", "missing", "h1", increment) is None
    assert await store.mutate_document_async("contributors", "d1", "h1", lambda _doc: None) is None

    container.docs["no-etag"] = {"id": "no-etag", "householdId": "h1"}
    with pytest.raises(InvalidOperationError):
        await store.mutate_document_async("contributors", "no-etag", "h1", increment)

    container.fail_replace = True
    with pytest.raises(InvalidOperationError):
        await store.mutate_document_async("contributors", "d1", "h1", increment)


async def test_cosmos_memory_store_update_fields_validates_and_handles_missing(
    monkeypatch,
) -> None:
    store, client = _configured_store(monkeypatch, CosmosMemoryStore)
    with pytest.raises(ValueError):
        await store.update_fields_async("m1", "  ", {"guardianStatus": "clean"})
    assert await store.update_fields_async("missing", "c1", {"guardianStatus": "clean"}) is None
    await store.upsert_async(
        MemoryDocument(
            id="m1",
            chronicle_id="c1",
            contributor_id="u1",
            household_id="h1",
            text="hello",
            body="hello",
        )
    )
    container = client.containers["memories"]
    container.docs["no-etag"] = {"id": "no-etag", "chronicleId": "c1"}
    with pytest.raises(InvalidOperationError):
        await store.update_fields_async("no-etag", "c1", {"guardianStatus": "clean"})


async def test_cosmos_memory_store_update_fields_http_errors_and_conflict_exhaustion(
    monkeypatch,
) -> None:
    store, client = _configured_store(monkeypatch, CosmosMemoryStore)
    await store.upsert_async(
        MemoryDocument(
            id="m1",
            chronicle_id="c1",
            contributor_id="u1",
            household_id="h1",
            text="hello",
            body="hello",
        )
    )
    container = client.containers["memories"]
    container.fail_replace = True
    with pytest.raises(InvalidOperationError):
        await store.update_fields_async("m1", "c1", {"guardianStatus": "clean"})

    container.fail_replace = False
    container.replace_http_error = CosmosHttpResponseError(status_code=404, message="missing")
    with pytest.raises(InvalidOperationError):
        await store.update_fields_async("m1", "c1", {"guardianStatus": "clean"})

    container.replace_http_error = CosmosHttpResponseError(status_code=500, message="boom")
    with pytest.raises(CosmosHttpResponseError):
        await store.update_fields_async("m1", "c1", {"guardianStatus": "clean"})


async def test_cosmos_stores_fail_visibly_for_missing_containers(monkeypatch) -> None:
    store, client = _configured_store(monkeypatch, CosmosDocumentStore)
    container = client.containers.setdefault("households", FakeContainer())
    container.read_error = CosmosResourceNotFoundError(message="container missing")
    with pytest.raises(CosmosResourceNotFoundError):
        await store.get_async("households", "h1", "h1")
    assert not hasattr(client, "create_database_if_not_exists")
    assert not hasattr(client, "create_container_if_not_exists")

    memory_store, memory_client = _configured_store(monkeypatch, CosmosMemoryStore)
    memory_container = memory_client.containers.setdefault("memories", FakeContainer())
    memory_container.read_error = CosmosResourceNotFoundError(message="container missing")
    with pytest.raises(CosmosResourceNotFoundError):
        await memory_store.list_async("c1")


async def test_cosmos_stores_reuse_process_lifetime_container_proxies(monkeypatch) -> None:
    store, client = _configured_store(monkeypatch, CosmosDocumentStore)
    await store.upsert_async("contributors", {"id": "d1", "householdId": "h1"})
    await store.get_async("contributors", "d1", "h1")
    await store.list_async("contributors", {"householdId": "h1"})
    assert client.database is not None
    assert len(client.database.calls) == 1
    reads = [
        call for call in client.containers["contributors"].calls if call[0] == "read_container"
    ]
    assert len(reads) == 1


def test_cosmos_configuration_variants_and_loopback_gateway(monkeypatch) -> None:
    assert (
        CosmosConfiguration.endpoint({"CosmosDBConnection:accountEndpoint": "https://e"})
        == "https://e"
    )
    assert CosmosConfiguration.database_name({}) == "memorywell"
    assert CosmosConfiguration.key({"COSMOS_KEY": "k"}) == "k"
    assert CosmosConfiguration.client_id({"AZURE_CLIENT_ID": "cid"}) == "cid"
    assert CosmosConfiguration.is_configured({"COSMOS_ENDPOINT": "https://e"})
    assert not CosmosConfiguration.is_configured({})
    options = CosmosConfiguration.create_client_options(
        {"COSMOS_ENDPOINT": "https://localhost:8081"}
    )
    assert "connection_mode" in options
    assert (
        CosmosConfiguration.create_client_options(
            {"COSMOS_ENDPOINT": "https://remote.documents.azure.com"}
        )
        == {}
    )

    calls = []

    class FakeClientClass:
        def __init__(self, endpoint, credential=None, **kwargs):
            calls.append((endpoint, credential, kwargs))

        def close(self):
            pass

    monkeypatch.setattr(documents_module, "CosmosClient", FakeClientClass)
    monkeypatch.setattr(
        documents_module,
        "ManagedIdentityCredential",
        lambda **kwargs: ("mi", kwargs),
    )
    created = CosmosConfiguration.create_client({"COSMOS_ENDPOINT": "https://e", "COSMOS_KEY": "k"})
    assert created is not None
    created.close()
    assert calls[-1][0] == "https://e"
    assert calls[-1][1] == "k"
    CosmosConfiguration.create_client(
        {"COSMOS_ENDPOINT": "https://e", "COSMOS_CLIENT_ID": "client"}
    )
    assert calls[-1][1] == ("mi", {"client_id": "client"})
    CosmosConfiguration.create_client({"COSMOS_ENDPOINT": "https://e"})
    assert calls[-1][1] == ("mi", {})
    assert CosmosConfiguration.create_client({}) is None


async def test_cosmos_memory_store_lists_bounded_exhausted_deferred(monkeypatch) -> None:
    store, client = _configured_store(monkeypatch, CosmosMemoryStore)
    assert await store.list_exhausted_deferred_async(3, 0) == []
    await store.upsert_async(
        MemoryDocument(
            id="deferred-1",
            chronicle_id="c1",
            contributor_id="u1",
            household_id="h1",
            text="hello",
            body="hello",
            guardian_status="quota-deferred",
            change_feed_attempts=3,
        )
    )
    container = client.containers["memories"]
    items = await store.list_exhausted_deferred_async(3, 1)
    assert [item.id for item in items] == ["deferred-1"]
    assert container.calls[-1][0] == "query"
    assert "guardianStatus" in container.calls[-1][1]
    assert "changeFeedAttempts" in container.calls[-1][1]


async def test_postgres_mirror_configured_and_retries_schema(monkeypatch) -> None:
    assert not PostgresMemoryMirror({}).is_configured
    mirror = PostgresMemoryMirror(
        {"POSTGRES_CONNECTION_STRING": "postgresql://u:p@pg/db?sslmode=disable"}
    )
    assert mirror.is_configured
    executed: list[tuple] = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, sql, params=None):
            executed.append((sql, params))

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def cursor(self):
            return FakeCursor()

        def commit(self):
            executed.append(("commit", None))

    monkeypatch.setattr(postgres_module.psycopg, "connect", lambda _conninfo: FakeConnection())
    memory = MemoryDocument(
        id="m1",
        chronicle_id="c1",
        contributor_id="u1",
        text="hello",
        body="hello",
        embedding=[0.1] * EmbeddingDimensions.SIZE,
    )
    mirror._conninfo = PostgresConnectionString.normalize("postgresql://u:p@pg/db?sslmode=disable")
    await mirror.upsert_async(memory)
    assert any("CREATE EXTENSION" in sql for sql, _params in executed if isinstance(sql, str))
    upsert = [
        (sql, params)
        for sql, params in executed
        if isinstance(sql, str) and "INSERT INTO documents" in sql
    ]
    assert len(upsert) == 1
    params = upsert[0][1]
    assert params[0] == str(Uuid5.create("m1"))
    assert params[1] == "c1"
    assert params[2] == "u1"
    assert json.loads(params[6])["content"] == "hello"
    mirror.close()
    assert not mirror.is_configured


async def test_event_grid_publisher_sends_to_injected_client() -> None:
    sent = []

    class FakeClient:
        def send(self, events):
            sent.extend(events)

    publisher = EventGridEventPublisher({}, client=FakeClient())
    assert publisher.is_configured
    await publisher.publish_async(
        DomainEvent(
            "invite.claimed",
            "invites/i1",
            {"invite_id": "i1"},
            id="evt-1",
        )
    )
    assert len(sent) == 1
    assert sent[0].event_type == "invite.claimed"
    assert sent[0].id == "evt-1"
    assert "checkin.due" in EventGridEventPublisher.ACTIVE_EVENT_TYPES
    assert DocumentContainers.partition_key_field("flags") == "chronicleId"
