from memorywell_bff.adapters import BffDocumentStore, BffMemoryStore, create_bff_store
from memorywell_bff.store import InMemoryBffCosmosStore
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
