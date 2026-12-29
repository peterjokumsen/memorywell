from datetime import UTC, datetime

from memorywell_core.agents import EmbeddingDimensions
from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    GuardianProcessingService,
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryChangeFeedProcessor,
    MemoryDocument,
    MemoryRepository,
)


class SwitchableEmbedding:
    def __init__(self) -> None:
        self.available = False
        self.calls = 0

    async def generate_embedding_async(self, text: str) -> list[float]:
        self.calls += 1
        if not self.available:
            raise InvalidOperationError("Azure OpenAI embedding model not configured")
        return [0.1] * EmbeddingDimensions.SIZE


class SwitchableChat:
    def __init__(self) -> None:
        self.available = False
        self.calls = 0

    async def complete_async(self, messages, json_object):
        self.calls += 1
        if not self.available:
            raise InvalidOperationError("Azure OpenAI not configured")
        return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'


def memory_document() -> MemoryDocument:
    return MemoryDocument(
        id="feed-safe",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="garden memory",
        body="garden memory",
    )


def harness():
    store = InMemoryMemoryStore()
    repository = MemoryRepository(store, InMemoryMemoryMirror(), attempts=2, retry_delay=0)
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    embedding = SwitchableEmbedding()
    chat = SwitchableChat()
    guardian = GuardianProcessingService(repository, documents, chat, events)
    processor = MemoryChangeFeedProcessor(embedding, guardian, repository=repository)
    return repository, events, embedding, chat, processor


async def test_repeated_change_feed_deliveries_are_bounded_and_suppress_duplicate_events() -> None:
    repository, events, embedding, _chat, processor = harness()
    memory = memory_document()
    await repository.save_async(memory)

    first = await processor.process_async([memory])
    stored = await repository.get_async("feed-safe", "c1")
    assert stored is not None
    assert first == 1
    assert stored.guardian_status == "quota-deferred"
    assert stored.change_feed_processed is False
    assert stored.change_feed_attempts == 1
    assert len([e for e in events.events if e.event_type == "memory.flagged"]) == 1

    second = await processor.process_async([stored])
    third = await processor.process_async([await repository.get_async("feed-safe", "c1")])
    assert second == 1
    assert third == 1
    exhausted = await repository.get_async("feed-safe", "c1")
    assert exhausted is not None
    assert exhausted.change_feed_attempts == processor.MAX_DEFERRED_ATTEMPTS
    attempts_at_cap = exhausted.change_feed_attempts
    updated_at_at_cap = exhausted.updated_at

    calls_at_cap = embedding.calls
    fourth = await processor.process_async([exhausted])
    assert fourth == 0
    final = await repository.get_async("feed-safe", "c1")
    assert final is not None
    assert final.change_feed_attempts == attempts_at_cap
    assert final.updated_at == updated_at_at_cap
    assert embedding.calls == calls_at_cap
    assert len([e for e in events.events if e.event_type == "memory.flagged"]) == 1


async def test_change_feed_recovers_exhausted_memory_without_new_delivery() -> None:
    repository, events, embedding, chat, processor = harness()
    memory = memory_document()
    await repository.save_async(memory)
    for _ in range(processor.MAX_DEFERRED_ATTEMPTS + 1):
        stored = await repository.get_async("feed-safe", "c1")
        assert stored is not None
        await processor.process_async([stored])
    exhausted = await repository.get_async("feed-safe", "c1")
    assert exhausted is not None
    assert exhausted.change_feed_attempts == processor.MAX_DEFERRED_ATTEMPTS
    assert exhausted.guardian_status == "quota-deferred"
    calls_at_cap = embedding.calls
    assert await processor.process_async([exhausted]) == 0
    assert embedding.calls == calls_at_cap

    embedding.available = True
    chat.available = True
    recovered = await processor.recover_exhausted_async()
    assert recovered == 1
    stored = await repository.get_async("feed-safe", "c1")
    assert stored is not None
    assert stored.change_feed_processed is True
    assert stored.guardian_status == "clean"
    assert stored.change_feed_attempts == 0
    assert stored.embedding is not None
    assert len(stored.embedding) == EmbeddingDimensions.SIZE
    assert len([e for e in events.events if e.event_type == "memory.flagged"]) == 1


async def test_duplicate_documents_in_one_change_feed_batch_are_processed_once() -> None:
    repository, events, _embedding, _chat, processor = harness()
    memory = memory_document()
    await repository.save_async(memory)

    processed = await processor.process_async([memory, memory.to_dict(), memory.to_dict()])
    stored = await repository.get_async("feed-safe", "c1")
    assert processed == 1
    assert stored is not None
    assert stored.change_feed_attempts == 1
    assert len([e for e in events.events if e.event_type == "memory.flagged"]) == 1


async def test_deferred_change_feed_preserves_concurrent_media_tags_and_privacy() -> None:
    repository, _events, _embedding, _chat, processor = harness()
    memory = memory_document()
    await repository.save_async(memory)
    stale = await repository.get_async("feed-safe", "c1")
    assert stale is not None
    await repository.update_fields_async(
        "feed-safe",
        "c1",
        {
            "photoUrl": "/api/media/feed-safe?kind=photo&variant=display",
            "photoMedia": {"container": "photos", "blobName": "feed-safe/photo.png"},
            "tags": ["safe"],
            "isPrivate": True,
        },
    )
    assert await processor.process_async([stale]) == 1
    stored = await repository.get_async("feed-safe", "c1")
    assert stored is not None
    assert stored.guardian_status == "quota-deferred"
    assert stored.change_feed_attempts == 1
    assert stored.photo_url == "/api/media/feed-safe?kind=photo&variant=display"
    assert stored.photo_media == {"container": "photos", "blobName": "feed-safe/photo.png"}
    assert stored.tags == ["safe"]
    assert stored.is_private is True


async def test_change_feed_guardian_quota_failure_persists_embedding_and_stays_bounded() -> None:
    repository, events, embedding, _chat, processor = harness()
    embedding.available = True
    memory = memory_document()
    await repository.save_async(memory)
    processed = await processor.process_async([memory])
    stored = await repository.get_async("feed-safe", "c1")
    assert processed == 1
    assert stored is not None
    assert stored.guardian_status == "quota-deferred"
    assert stored.change_feed_attempts == 1
    assert stored.embedding is not None
    assert len(stored.embedding) == EmbeddingDimensions.SIZE
    assert len([e for e in events.events if e.event_type == "memory.flagged"]) == 1
    second = await processor.process_async([stored])
    assert second == 1
    final = await repository.get_async("feed-safe", "c1")
    assert final is not None
    assert final.change_feed_attempts == 2
    assert len([e for e in events.events if e.event_type == "memory.flagged"]) == 1


async def test_recovery_batch_is_bounded_and_rotates_without_flagged_duplicates() -> None:
    repository, events, embedding, chat, processor = harness()
    for index in range(processor.MAX_RECOVERY_BATCH + 2):
        memory = memory_document()
        memory.id = f"exhausted-{index:02d}"
        memory.guardian_status = "quota-deferred"
        memory.change_feed_attempts = processor.MAX_DEFERRED_ATTEMPTS
        memory.created_at = datetime(2026, 1, 1, tzinfo=UTC)
        memory.updated_at = memory.created_at
        await repository.save_async(memory)
    recovered = await processor.recover_exhausted_async(limit=100)
    assert recovered == 0
    assert embedding.calls == processor.MAX_RECOVERY_BATCH
    assert chat.calls == 0
    assert not [e for e in events.events if e.event_type == "memory.flagged"]
    stored = [await repository.get_async(f"exhausted-{i:02d}", "c1") for i in range(7)]
    assert all(item is not None for item in stored)
    assert all(item.change_feed_attempts == processor.MAX_DEFERRED_ATTEMPTS for item in stored)
    updated = [
        item
        for item in stored
        if item is not None and item.updated_at is not None and item.updated_at > item.created_at
    ]
    await processor.recover_exhausted_async()
    stored_after = [await repository.get_async(f"exhausted-{i:02d}", "c1") for i in range(7)]
    rotated = [
        item
        for item in stored_after
        if item is not None and item.updated_at is not None and item.updated_at > item.created_at
    ]
    assert len(updated) == processor.MAX_RECOVERY_BATCH
    assert len(rotated) == 7


async def test_failed_recovery_keeps_exhausted_state_and_persists_embedding() -> None:
    repository, events, embedding, chat, processor = harness()
    memory = memory_document()
    memory.guardian_status = "quota-deferred"
    memory.change_feed_attempts = processor.MAX_DEFERRED_ATTEMPTS
    await repository.save_async(memory)
    embedding.available = True
    assert await processor.recover_exhausted_async() == 0
    stored = await repository.get_async("feed-safe", "c1")
    assert stored is not None
    assert stored.guardian_status == "quota-deferred"
    assert stored.change_feed_attempts == processor.MAX_DEFERRED_ATTEMPTS
    assert stored.embedding is not None
    assert len(stored.embedding) == EmbeddingDimensions.SIZE
    assert not [e for e in events.events if e.event_type == "memory.flagged"]
    chat.available = True
    assert await processor.recover_exhausted_async() == 1
    recovered = await repository.get_async("feed-safe", "c1")
    assert recovered is not None
    assert recovered.guardian_status == "clean"
    assert recovered.change_feed_attempts == 0
