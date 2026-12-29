import pytest

from memorywell_core.domain import (
    MemoryWriteRequest,
    MemoryWriteService,
    validate_alias,
)
from memorywell_core.persistence import (
    InMemoryDocumentStore,
    InMemoryMemoryStore,
    MemoryDocument,
    MemoryRepository,
    Uuid5,
)


def create_harness() -> tuple[MemoryWriteService, MemoryRepository, InMemoryDocumentStore]:
    store = InMemoryMemoryStore()
    documents = InMemoryDocumentStore()
    repository = MemoryRepository(store, attempts=1, retry_delay=0)
    service = MemoryWriteService(repository, documents)
    return service, repository, documents


async def test_deterministic_write_persists_memory_without_ai_or_network() -> None:
    service, repository, documents = create_harness()
    saved = await service.process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "A garden memory", household_id="h1")
    )
    assert saved.id.strip()
    assert saved.topic == "uncategorized"
    assert saved.milestone is None
    assert saved.text == "A garden memory"
    assert saved.body == "A garden memory"
    assert saved.alias_at_write_time == "Nana"
    assert saved.author_alias == "Nana"
    assert saved.author_name == "Nana"
    assert saved.source == "manual"
    assert saved.date == saved.created_at.date().isoformat()
    assert saved.tags == []
    assert not hasattr(saved, "embedding")
    stored = await repository.get_async(saved.id, "c1")
    assert stored is not None
    assert stored.id == saved.id
    assert await documents.list_async("flags") == []


async def test_write_preserves_fields_and_retry_with_same_id_keeps_existing_data() -> None:
    service, repository, _documents = create_harness()
    request = MemoryWriteRequest(
        "c1",
        "u1",
        "Nana",
        "A memory from long ago",
        household_id="h1",
        id="memory-retry-1",
        date="1995-04-18",
        topic="family",
        milestone="first",
        tags=("family", "summer"),
        is_private=True,
        source="web",
    )
    first = await service.process_async(request)
    await repository.update_fields_async(
        first.id,
        "c1",
        {
            "text": "Edited text",
            "body": "Edited text",
            "tags": ["edited"],
            "photoUrl": "/api/media/memory-retry-1?kind=photo&variant=display",
        },
    )
    second = await service.process_async(request)
    assert first.id == second.id
    assert second.text == "Edited text"
    assert second.tags == ["edited"]
    assert second.photo_url is not None
    assert second.date == "1995-04-18"
    assert second.topic == "family"
    assert second.milestone == "first"
    assert second.milestone_chapter == "first"
    assert second.is_private is True
    assert second.source == "web"
    assert len(await repository.list_async("c1")) == 1


async def test_writes_without_explicit_id_distinguish_identical_content() -> None:
    service, repository, _documents = create_harness()
    request = MemoryWriteRequest(
        "c1",
        "u1",
        "Nana",
        "Same words said twice",
        household_id="h1",
    )
    first = await service.process_async(request)
    second = await service.process_async(request)
    assert first.id != second.id
    assert len(await repository.list_async("c1")) == 2


async def test_repository_retries_transient_failures_and_upserts_idempotently() -> None:
    class FlakyStore(InMemoryMemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.failures = 1

        async def create_async(self, memory: MemoryDocument) -> MemoryDocument:
            if self.failures > 0:
                self.failures -= 1
                raise RuntimeError("transient persistence failure")
            return await super().create_async(memory)

    store = FlakyStore()
    repository = MemoryRepository(store, attempts=2, retry_delay=0)
    memory = MemoryDocument(
        id="m1", chronicle_id="c1", contributor_id="u1", text="text", body="text"
    )
    await repository.save_async(memory)
    await repository.save_async(memory)
    assert len(await store.list_async("c1")) == 1


async def test_valid_alias_request_updates_contributor_and_records_history_once() -> None:
    service, _repository, documents = create_harness()
    await documents.upsert_async(
        "contributors",
        {"id": "contrib-1", "householdId": "h1", "displayAlias": {"c1": "Granny"}},
    )
    request = MemoryWriteRequest(
        "c1",
        "contrib-1",
        "Granny",
        "Call me Nana",
        household_id="h1",
        alias_change_requested=True,
        requested_alias="Nana",
    )
    saved = await service.process_async(request)
    await service.process_async(MemoryWriteRequest(**{**request.__dict__, "id": saved.id}))
    history = await documents.list_async("aliasHistory")
    assert len(history) == 1
    assert history[0]["previousAlias"] == "Granny"
    assert history[0]["newAlias"] == "Nana"
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert history[0]["id"] == str(Uuid5.create("alias-history|contrib-1|c1|Nana"))


async def test_invalid_alias_request_creates_alias_flag_without_history() -> None:
    service, _repository, documents = create_harness()
    await documents.upsert_async(
        "contributors",
        {"id": "contrib-1", "householdId": "h1", "displayAlias": {"c1": "Granny"}},
    )
    await documents.upsert_async(
        "contributors",
        {"id": "contrib-2", "householdId": "h1", "displayAlias": {"c1": "Mum"}},
    )
    await service.process_async(
        MemoryWriteRequest(
            "c1",
            "contrib-1",
            "Granny",
            "Call me Mum",
            household_id="h1",
            alias_change_requested=True,
            requested_alias="Mum",
        )
    )
    flags = await documents.list_async("flags")
    assert len(flags) == 1
    assert flags[0]["type"] == "alias"
    assert flags[0]["requestedAlias"] == "Mum"
    assert await documents.list_async("aliasHistory") == []


@pytest.mark.parametrize(
    ("requested", "existing", "own", "expected"),
    [
        ("", set(), None, (False, "empty")),
        ("Mum", {"Mum"}, "Granny", (False, "not-unique")),
        ("Mum", {"Mum"}, "Mum", (True, "ok")),
        ("x" * 41, set(), None, (False, "too-long")),
        ("Nana", {"Mum"}, "Granny", (True, "ok")),
    ],
)
def test_validate_alias_invariants(
    requested: str, existing: set[str], own: str | None, expected: tuple[bool, str]
) -> None:
    assert validate_alias(requested, existing, own) == expected


async def test_alias_update_merges_into_latest_contributor_without_clobbering_edits() -> None:
    class InterleavingDocumentStore(InMemoryDocumentStore):
        def __init__(self) -> None:
            super().__init__()
            self.interleave_contributor_edit = False

        async def list_async(self, container_name, filters=None):
            result = await super().list_async(container_name, filters)
            if self.interleave_contributor_edit and container_name == "contributors":
                self.interleave_contributor_edit = False
                current = await super().get_async("contributors", "contrib-1", "h1")
                assert current is not None
                current["persona"] = "edited-concurrently"
                await super().upsert_async("contributors", current)
            return result

    documents = InterleavingDocumentStore()
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
            "persona": "warm-family",
        },
    )
    service = MemoryWriteService(
        MemoryRepository(InMemoryMemoryStore(), attempts=2, retry_delay=0), documents
    )
    documents.interleave_contributor_edit = True
    await service.process_async(
        MemoryWriteRequest(
            "c1",
            "contrib-1",
            "Granny",
            "Call me Nana",
            household_id="h1",
            alias_change_requested=True,
            requested_alias="Nana",
        )
    )
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert contributor["persona"] == "edited-concurrently"


async def test_in_memory_document_store_mutate_handles_missing_and_rejections() -> None:
    store = InMemoryDocumentStore()
    assert (
        await store.mutate_document_async("aliasHistory", "missing", None, lambda doc: doc) is None
    )
    await store.upsert_async("aliasHistory", {"id": "h1", "chronicleId": "c1"})
    assert await store.mutate_document_async("aliasHistory", "h1", "c1", lambda _doc: None) is None
    updated = await store.mutate_document_async(
        "aliasHistory", "h1", "c1", lambda doc: {**doc, "status": "updated"}
    )
    assert updated is not None and updated["status"] == "updated"


async def test_mutate_document_fallback_preserves_unrelated_fields_and_handles_missing() -> None:
    class SimpleStore:
        def __init__(self) -> None:
            self.document = {"id": "d1", "householdId": "h1", "value": {"a": 1}, "keep": "yes"}

        async def get_async(self, container_name, document_id, partition_key=None):
            return dict(self.document) if document_id == "d1" else None

        async def upsert_async(self, container_name, document):
            self.document = dict(document)

    from memorywell_core.persistence import mutate_document_async

    store = SimpleStore()

    def update(document):
        document["value"]["b"] = 2
        return document

    updated = await mutate_document_async(store, "contributors", "d1", "h1", update)
    assert updated is not None
    assert updated["keep"] == "yes"
    assert updated["value"] == {"a": 1, "b": 2}
    assert await mutate_document_async(store, "contributors", "missing", "h1", update) is None
    assert await mutate_document_async(store, "contributors", "d1", "h1", lambda _doc: None) is None


async def test_concurrent_identical_create_only_preserves_first_document() -> None:
    import asyncio

    service, repository, _documents = create_harness()
    request = MemoryWriteRequest(
        "c1",
        "u1",
        "Nana",
        "Concurrent duplicate",
        household_id="h1",
        id="memory-concurrent-1",
        tags=("first",),
    )
    first, second = await asyncio.gather(
        service.process_async(request), service.process_async(request)
    )
    assert first.id == second.id
    stored = await repository.get_async("memory-concurrent-1", "c1")
    assert stored is not None
    assert stored.tags == ["first"]
    assert len(await repository.list_async("c1")) == 1


async def test_memory_document_rejects_invalid_media_mapping_and_tags() -> None:
    with pytest.raises(ValueError):
        MemoryDocument.from_dict({"photoMedia": "invalid"})
    with pytest.raises(ValueError):
        MemoryDocument.from_dict({"tags": "invalid"})


def test_memory_document_ignores_legacy_ai_fields_without_writing_them() -> None:
    memory = MemoryDocument.from_dict(
        {
            "id": "m1",
            "chronicleId": "c1",
            "text": "Legacy",
            "embedding": [0.1, 0.2],
            "guardianStatus": "clean",
            "promptId": "p1",
        }
    )
    payload = memory.to_dict()
    for field in ("embedding", "guardianStatus", "promptId", "changeFeedProcessed"):
        assert field not in payload
    assert payload["source"] == "manual"
