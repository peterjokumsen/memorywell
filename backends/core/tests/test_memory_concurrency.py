import pytest

from memorywell_core.agents import EmbeddingDimensions
from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    GuardianProcessingService,
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryDocument,
    MemoryRepository,
    mutate_document_async,
)
from memorywell_core.persistence.handlers import MemoryWriterHandler


class CleanChat:
    async def complete_async(self, messages, json_object):
        return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'


class UnavailableChat:
    async def complete_async(self, messages, json_object):
        raise InvalidOperationError("Azure OpenAI not configured")


def repository_harness() -> tuple[
    MemoryRepository, InMemoryMemoryStore, InMemoryDocumentStore, RecordingEventPublisher
]:
    store = InMemoryMemoryStore()
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    repository = MemoryRepository(store, InMemoryMemoryMirror(), attempts=2, retry_delay=0)
    return repository, store, documents, events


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


async def test_stale_worker_update_preserves_concurrent_media_tags_privacy_and_edits() -> None:
    repository, _store, documents, events = repository_harness()
    guardian = GuardianProcessingService(repository, documents, CleanChat(), events)
    await repository.save_async(memory_document())
    stale_snapshot = await repository.get_async("m1", "c1")
    assert stale_snapshot is not None

    # Concurrent BFF upload/profile/privacy edits occur after the worker snapshot was read.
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

    saved = await guardian.process_async(stale_snapshot)
    assert saved.guardian_status == "clean"
    assert saved.change_feed_processed
    stored = await repository.get_async("m1", "c1")
    assert stored is not None
    assert stored.guardian_status == "clean"
    assert stored.change_feed_processed
    assert stored.photo_url == "/api/media/m1?kind=photo&variant=display"
    assert stored.photo_media == {"container": "photos", "blobName": "m1/photo.png"}
    assert stored.audio_url == "/api/media/m1?kind=voice"
    assert stored.audio_media == {"container": "voice-notes", "blobName": "m1/audio.wav"}
    assert stored.has_audio is True
    assert stored.tags == ["family", "trip"]
    assert stored.is_private is True
    assert stored.text == "edited by contributor"
    assert stored.author_alias == "Nana Edited"


async def test_media_and_profile_updates_after_worker_preserve_processing_metadata() -> None:
    repository, _store, documents, events = repository_harness()
    guardian = GuardianProcessingService(repository, documents, CleanChat(), events)
    await repository.save_async(memory_document())

    await guardian.process_async(await repository.get_async("m1", "c1"))
    await repository.update_fields_async(
        "m1",
        "c1",
        {
            "photoUrl": "/api/media/m1?kind=photo&variant=display",
            "photoMedia": {"container": "photos", "blobName": "m1/photo.png"},
            "tags": ["later"],
            "isPrivate": True,
        },
    )
    stored = await repository.get_async("m1", "c1")
    assert stored is not None
    assert stored.photo_url == "/api/media/m1?kind=photo&variant=display"
    assert stored.photo_media == {"container": "photos", "blobName": "m1/photo.png"}
    assert stored.tags == ["later"]
    assert stored.is_private is True
    assert stored.guardian_status == "clean"
    assert stored.change_feed_processed is True
    assert stored.updated_at is not None


async def test_stale_deferral_preserves_concurrent_media_tags_and_privacy() -> None:
    repository, _store, documents, events = repository_harness()
    guardian = GuardianProcessingService(repository, documents, UnavailableChat(), events)
    await repository.save_async(memory_document())
    stale_snapshot = await repository.get_async("m1", "c1")
    assert stale_snapshot is not None
    await repository.update_fields_async(
        "m1",
        "c1",
        {
            "photoUrl": "/api/media/m1?kind=photo&variant=display",
            "audioUrl": "/api/media/m1?kind=voice",
            "hasAudio": True,
            "tags": ["deferred"],
            "isPrivate": True,
        },
    )
    deferred = await guardian.defer_for_quota_async(stale_snapshot)
    assert deferred.guardian_status == "quota-deferred"
    stored = await repository.get_async("m1", "c1")
    assert stored is not None
    assert stored.guardian_status == "quota-deferred"
    assert stored.change_feed_processed is False
    assert stored.photo_url == "/api/media/m1?kind=photo&variant=display"
    assert stored.audio_url == "/api/media/m1?kind=voice"
    assert stored.has_audio is True
    assert stored.tags == ["deferred"]
    assert stored.is_private is True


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
            current["promptCadence"] = {"c1": "weekly"}
            await super().upsert_async("contributors", current)
        return result


async def test_alias_update_merges_into_latest_contributor_without_clobbering_edits() -> None:
    store = InMemoryMemoryStore()
    documents = InterleavingDocumentStore()
    events = RecordingEventPublisher()
    repository = MemoryRepository(store, InMemoryMemoryMirror(), attempts=2, retry_delay=0)
    guardian = GuardianProcessingService(repository, documents, CleanChat(), events)
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
            "persona": "warm-family",
            "promptCadence": {"c1": "monthly"},
        },
    )
    memory = MemoryDocument(
        id="alias-memory",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        alias_at_write_time="Granny",
        author_alias="Granny",
        text="Call me Nana",
        body="Call me Nana",
        alias_change_requested=True,
        requested_alias="Nana",
    )
    await repository.save_async(memory)
    documents.interleave_contributor_edit = True
    saved = await guardian.process_async(memory)
    assert saved.guardian_status == "clean"
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert contributor["persona"] == "edited-concurrently"
    assert contributor["promptCadence"] == {"c1": "weekly"}


class CleanEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        return [0.1] * EmbeddingDimensions.SIZE


async def test_memory_writer_embedding_update_preserves_concurrent_media_tags_and_privacy() -> None:
    repository, _store, _documents, _events = repository_harness()
    await repository.save_async(memory_document())
    await repository.update_fields_async(
        "m1",
        "c1",
        {
            "photoUrl": "/api/media/m1?kind=photo&variant=display",
            "photoMedia": {"container": "photos", "blobName": "m1/photo.png"},
            "tags": ["writer"],
            "isPrivate": True,
        },
    )
    stale_snapshot = await repository.get_async("m1", "c1")
    assert stale_snapshot is not None
    await repository.update_fields_async("m1", "c1", {"audioUrl": "/api/media/m1?kind=voice"})
    handler = MemoryWriterHandler(repository, CleanEmbedding())
    await handler.handle_async('{"memory_id":"m1","chronicle_id":"c1"}')
    stored = await repository.get_async("m1", "c1")
    assert stored is not None
    assert stored.embedding is not None
    assert stored.photo_url == "/api/media/m1?kind=photo&variant=display"
    assert stored.photo_media == {"container": "photos", "blobName": "m1/photo.png"}
    assert stored.audio_url == "/api/media/m1?kind=voice"
    assert stored.tags == ["writer"]
    assert stored.is_private is True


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
    repository = MemoryRepository(store, InMemoryMemoryMirror(), attempts=2, retry_delay=0)
    await repository.save_async(memory_document())
    updated = await repository.update_fields_async("m1", "c1", {"guardianStatus": "clean"})
    assert updated is not None and updated.guardian_status == "clean"
    assert (
        await repository.update_fields_async("missing", "c1", {"guardianStatus": "clean"}) is None
    )
    assert await repository.update_fields_async("m1", "wrong", {"guardianStatus": "clean"}) is None

    exhausted = MemoryRepository(
        FlakyUpdateStore(failures=2), InMemoryMemoryMirror(), attempts=2, retry_delay=0
    )
    await exhausted.save_async(memory_document())
    with pytest.raises(RuntimeError):
        await exhausted.update_fields_async("m1", "c1", {"guardianStatus": "clean"})


async def test_in_memory_document_store_mutate_handles_missing_and_rejections() -> None:
    store = InMemoryDocumentStore()
    assert await store.mutate_document_async("prompts", "missing", None, lambda doc: doc) is None
    await store.upsert_async("prompts", {"id": "p0", "chronicleId": "c1"})
    await store.upsert_async("prompts", {"id": "p1", "chronicleId": "c1"})
    assert await store.mutate_document_async("prompts", "p1", "c1", lambda _doc: None) is None
    assert await store.mutate_document_async("prompts", "absent", "c1", lambda doc: doc) is None
    updated = await store.mutate_document_async(
        "prompts", "p1", "c1", lambda doc: {**doc, "status": "delivered"}
    )
    assert updated is not None and updated["status"] == "delivered"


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


async def test_stale_guardian_cannot_resurrect_hard_deleted_memory() -> None:
    class DeletableMemoryStore(InMemoryMemoryStore):
        async def delete_async(self, memory_id: str) -> None:
            async with self._gate:
                self._items.pop(memory_id, None)

    store = DeletableMemoryStore()
    repository = MemoryRepository(store, InMemoryMemoryMirror(), attempts=2, retry_delay=0)
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, CleanChat(), events)
    await repository.save_async(memory_document())
    stale = await repository.get_async("m1", "c1")
    assert stale is not None
    await store.delete_async("m1")
    returned = await guardian.process_async(stale)
    assert returned.id == "m1"
    assert await repository.get_async("m1", "c1") is None


async def test_stale_quota_deferral_cannot_resurrect_hard_deleted_memory() -> None:
    class DeletableMemoryStore(InMemoryMemoryStore):
        async def delete_async(self, memory_id: str) -> None:
            async with self._gate:
                self._items.pop(memory_id, None)

    store = DeletableMemoryStore()
    repository = MemoryRepository(store, InMemoryMemoryMirror(), attempts=2, retry_delay=0)
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, UnavailableChat(), events)
    await repository.save_async(memory_document())
    stale = await repository.get_async("m1", "c1")
    assert stale is not None
    await store.delete_async("m1")
    returned = await guardian.defer_for_quota_async(stale)
    assert returned.id == "m1"
    assert await repository.get_async("m1", "c1") is None
    assert not [event for event in events.events if event.event_type == "memory.flagged"]


async def test_guardian_process_returns_original_when_conditional_update_misses() -> None:
    class MissingRepository(MemoryRepository):
        async def update_fields_async(self, memory_id, chronicle_id, updates):
            return None

    repository = MissingRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    guardian = GuardianProcessingService(
        repository,
        InMemoryDocumentStore(),
        CleanChat(),
        RecordingEventPublisher(),
    )
    stale = memory_document()
    result = await guardian.process_async(stale)
    assert result is stale
    assert await repository.get_async("m1", "c1") is None
