import copy

import pytest
from azure.cosmos.exceptions import CosmosHttpResponseError, CosmosResourceExistsError

from memorywell_bff.adapters import BffDocumentStore, BffMemoryStore, create_bff_store
from memorywell_bff.store import (
    BffCosmosStoreDefaults,
    CosmosEntityStore,
    InMemoryBffCosmosStore,
)
from memorywell_core.persistence import MemoryDocument


async def test_bff_memory_store_upserts_gets_and_lists_active_memories() -> None:
    store = InMemoryBffCosmosStore()
    memory_store = BffMemoryStore(store)
    memory = MemoryDocument(
        id="m1",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        text="hello",
        body="hello",
    )
    saved = await memory_store.upsert_async(memory)
    assert saved.id == "m1"
    assert saved.text == "hello"
    found = await memory_store.get_async("m1", "c1")
    assert found is not None
    assert found.id == "m1"
    assert await memory_store.get_async("missing", "c1") is None
    deleted = MemoryDocument(
        id="m2",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        text="deleted",
        body="deleted",
        is_deleted=True,
    )
    await memory_store.upsert_async(deleted)
    listed = await memory_store.list_async("c1")
    assert [item.id for item in listed] == ["m1"]


async def test_bff_document_store_reads_lists_and_upserts_documents() -> None:
    store = InMemoryBffCosmosStore()
    documents = BffDocumentStore(store)
    await documents.upsert_async("contributors", {"id": "c1", "householdId": "h1", "role": "Owner"})
    assert (await documents.get_async("contributors", "c1"))["role"] == "Owner"
    assert len(await documents.list_async("contributors", {"householdId": "h1"})) == 1
    assert await documents.list_async("contributors", {"householdId": "h2"}) == []


def test_store_registration_selects_store_from_environment_flag() -> None:
    assert isinstance(create_bff_store({}, "1"), InMemoryBffCosmosStore)
    assert isinstance(create_bff_store({}, None), object)
    assert type(create_bff_store({}, "0")).__name__ == "CosmosEntityStore"


class _DefaultsStore(BffCosmosStoreDefaults):
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict] = {}

    async def find_async(self, entity, document_id, partition_key):
        return copy.deepcopy(self.items.get((entity, document_id)))

    async def upsert_async(self, entity, document):
        self.items[(entity, document["id"])] = copy.deepcopy(document)


class _FakeContainer:
    def __init__(self) -> None:
        self.error = None
        self.docs: dict[str, dict] = {}

    def read(self):
        return {"id": "container"}

    def create_item(self, *, body):
        if self.error is not None:
            raise self.error
        if body["id"] in self.docs:
            raise CosmosResourceExistsError(message="exists")
        stored = {**body, "_etag": "etag-created"}
        self.docs[body["id"]] = stored
        return stored


class _FakeDatabase:
    def __init__(self, container: _FakeContainer) -> None:
        self.container = container

    def get_container_client(self, container_id):
        return self.container


class _FakeClient:
    def __init__(self, container: _FakeContainer) -> None:
        self.container = container

    def get_database_client(self, database_id):
        return _FakeDatabase(self.container)


async def test_store_create_if_absent_defaults_and_in_memory_duplicates() -> None:
    defaults = _DefaultsStore()
    document = {"id": "p1", "chronicleId": "c1"}
    assert await defaults.create_if_absent_async("prompts", document)
    assert not await defaults.create_if_absent_async("prompts", document)

    memory_store = InMemoryBffCosmosStore()
    assert await memory_store.create_if_absent_async("prompts", document)
    assert not await memory_store.create_if_absent_async("prompts", document)


async def test_cosmos_entity_store_create_if_absent_handles_success_and_conflicts() -> None:
    container = _FakeContainer()
    cosmos = CosmosEntityStore({})
    cosmos._client = _FakeClient(container)
    document = {"id": "d1", "householdId": "h1", "_etag": "old"}
    assert await cosmos.create_if_absent_async("contributors", document)
    assert document["_etag"] == "etag-created"
    assert not await cosmos.create_if_absent_async(
        "contributors", {"id": "d1", "householdId": "h1"}
    )
    container.error = CosmosResourceExistsError(message="race")
    assert not await cosmos.create_if_absent_async(
        "contributors", {"id": "d2", "householdId": "h1"}
    )
    container.error = CosmosHttpResponseError(status_code=409, message="conflict")
    assert not await cosmos.create_if_absent_async(
        "contributors", {"id": "d3", "householdId": "h1"}
    )
    container.error = CosmosHttpResponseError(status_code=500, message="boom")
    with pytest.raises(CosmosHttpResponseError):
        await cosmos.create_if_absent_async("contributors", {"id": "d4", "householdId": "h1"})
