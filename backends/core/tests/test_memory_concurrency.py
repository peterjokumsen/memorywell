import pytest

from memorywell_core.persistence import (
    InMemoryMemoryStore,
    MemoryDocument,
    MemoryRepository,
    mutate_document_async,
)


def repository_harness() -> tuple[MemoryRepository, InMemoryMemoryStore]:
    store = InMemoryMemoryStore()
    repository = MemoryRepository(store, attempts=2, retry_delay=0)
    return repository, store


def memory_document() -> MemoryDocument:
    return MemoryDocument(
        id="m1",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="original text",
        body="original text",
    )


async def test_repository_update_fields_preserves_concurrent_media_tags_privacy() -> None:
    repository, _store = repository_harness()
    await repository.save_async(memory_document())
    await repository.update_fields_async(
        "m1",
        "c1",
        {
            "photoUrl": "/api/media/m1?kind=photo&variant=display",
            "photoMedia": {"container": "photos", "blobName": "m1/photo.png"},
            "audioUrl": "/api/media/m1?kind=voice",
            "audioMedia": {"container": "voice-notes", "blobName": "m1/audio.wav"},
            "hasAudio": True,
            "tags": ["family", "trip"],
            "isPrivate": True,
            "text": "edited by contributor",
            "body": "edited by contributor",
            "authorAlias": "Nana Edited",
        },
    )
    stored = await repository.get_async("m1", "c1")
    assert stored is not None
    assert stored.photo_url == "/api/media/m1?kind=photo&variant=display"
    assert stored.photo_media == {"container": "photos", "blobName": "m1/photo.png"}
    assert stored.audio_url == "/api/media/m1?kind=voice"
    assert stored.audio_media == {"container": "voice-notes", "blobName": "m1/audio.wav"}
    assert stored.has_audio is True
    assert stored.tags == ["family", "trip"]
    assert stored.is_private is True
    assert stored.text == "edited by contributor"
    assert stored.author_alias == "Nana Edited"


async def test_memory_document_rejects_invalid_media_mapping_and_tags() -> None:
    with pytest.raises(ValueError):
        MemoryDocument.from_dict({"photoMedia": "invalid"})
    with pytest.raises(ValueError):
        MemoryDocument.from_dict({"tags": "invalid"})


async def test_repository_update_fields_retries_and_reports_missing_memories() -> None:
    class FlakyUpdateStore(InMemoryMemoryStore):
        def __init__(self, failures: int) -> None:
            super().__init__()
            self.failures = failures

        async def update_fields_async(self, memory_id, chronicle_id, updates):
            if self.failures > 0:
                self.failures -= 1
                raise RuntimeError("transient update failure")
            return await super().update_fields_async(memory_id, chronicle_id, updates)

    store = FlakyUpdateStore(failures=1)
    repository = MemoryRepository(store, attempts=2, retry_delay=0)
    await repository.save_async(memory_document())
    updated = await repository.update_fields_async("m1", "c1", {"topic": "updated"})
    assert updated is not None and updated.topic == "updated"
    assert await repository.update_fields_async("missing", "c1", {"topic": "updated"}) is None
    assert await repository.update_fields_async("m1", "wrong", {"topic": "updated"}) is None
    exhausted = MemoryRepository(FlakyUpdateStore(failures=2), attempts=2, retry_delay=0)
    await exhausted.save_async(memory_document())
    with pytest.raises(RuntimeError):
        await exhausted.update_fields_async("m1", "c1", {"topic": "updated"})


async def test_mutate_document_fallback_preserves_unrelated_fields() -> None:
    class SimpleStore:
        def __init__(self) -> None:
            self.document = {"id": "d1", "householdId": "h1", "value": {"a": 1}, "keep": "yes"}

        async def get_async(self, container_name, document_id, partition_key=None):
            return dict(self.document) if document_id == "d1" else None

        async def upsert_async(self, container_name, document):
            self.document = dict(document)

    store = SimpleStore()

    def update(document):
        document["value"]["b"] = 2
        return document

    updated = await mutate_document_async(store, "contributors", "d1", "h1", update)
    assert updated is not None
    assert updated["keep"] == "yes"
    assert updated["value"] == {"a": 1, "b": 2}


async def test_mutate_document_fallback_handles_missing_and_rejected_updates() -> None:
    class SimpleStore:
        def __init__(self) -> None:
            self.document = {"id": "d1", "householdId": "h1", "value": 1}

        async def get_async(self, container_name, document_id, partition_key=None):
            return dict(self.document) if document_id == "d1" else None

        async def upsert_async(self, container_name, document):
            self.document = dict(document)

    store = SimpleStore()
    assert (
        await mutate_document_async(store, "contributors", "missing", "h1", lambda doc: doc) is None
    )
    assert await mutate_document_async(store, "contributors", "d1", "h1", lambda _doc: None) is None
