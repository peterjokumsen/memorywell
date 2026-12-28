import pytest

from memorywell_core.agents import ChatMessage, EmbeddingDimensions
from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    GuardianProcessingService,
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryDocument,
    MemoryRepository,
)
from memorywell_core.persistence.handlers import (
    AliasRequestedMessageHandler,
    AliasUpdatedMessageHandler,
    MemoryWriterHandler,
    OwnerReviewMessageHandler,
)


class FakeChat:
    async def complete_async(self, messages: list[ChatMessage], json: bool) -> str:
        if "score" in messages[0].content.lower():
            return '{"safety":0}'
        return '{"topic":"family"}'


class CountingEmbedding:
    def __init__(self):
        self.calls = 0

    async def generate_embedding_async(self, text: str) -> list[float]:
        self.calls += 1
        return [0.0] * EmbeddingDimensions.SIZE


def memory(memory_id: str = "m1") -> MemoryDocument:
    return MemoryDocument(
        id=memory_id,
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        alias_at_write_time="Granny",
        author_alias="Granny",
        text="Which alias?",
        body="Which alias?",
    )


async def seed_contributor(documents: InMemoryDocumentStore) -> None:
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
        },
    )


def create_guardian_harness():
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, FakeChat(), events)
    return repository, documents, events, guardian


async def test_memory_writer_generates_missing_embedding_once() -> None:
    store = InMemoryMemoryStore()
    mirror = InMemoryMemoryMirror()
    repository = MemoryRepository(store, mirror, attempts=1, retry_delay=0)
    await repository.save_async(memory())
    embedding = CountingEmbedding()
    handler = MemoryWriterHandler(repository, embedding)
    await handler.handle_async('{"memory_id":"m1","chronicle_id":"c1"}')
    await handler.handle_async('{"memory_id":"m1","chronicle_id":"c1"}')
    saved = await repository.get_async("m1", "c1")
    assert saved is not None
    assert embedding.calls == 1
    assert saved.embedding is not None
    assert len(saved.embedding) == EmbeddingDimensions.SIZE
    assert len(mirror.get_documents()) == 1


async def test_memory_writer_degrades_when_embedding_model_is_unavailable() -> None:
    import logging

    class UnavailableEmbedding:
        async def generate_embedding_async(self, text: str) -> list[float]:
            raise InvalidOperationError("Azure OpenAI embedding model not configured")

    class RecordingCadence:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, str]] = []

        async def schedule_followup_async(self, chronicle_id, contributor_id, text, **kwargs):
            self.calls.append((chronicle_id, contributor_id, text))
            return {"id": "followup-1"}

    class CaptureLogger(logging.Logger):
        def __init__(self) -> None:
            super().__init__("memory-writer-test")
            self.messages: list[str] = []

        def warning(self, msg, *args):
            self.messages.append(msg % args)

    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    await repository.save_async(memory())
    await repository.save_async(memory("m2"))
    cadence = RecordingCadence()
    logger = CaptureLogger()
    handler = MemoryWriterHandler(
        repository, UnavailableEmbedding(), cadence_prompts=cadence, logger=logger
    )
    await handler.handle_async('{"memory_id":"m1","chronicle_id":"c1"}')
    await MemoryWriterHandler(
        repository, UnavailableEmbedding(), cadence_prompts=cadence
    ).handle_async('{"memory_id":"m2","chronicle_id":"c1"}')
    saved = await repository.get_async("m1", "c1")
    assert saved is not None
    assert saved.embedding is None
    assert any("AI unavailable while embedding memory" in item for item in logger.messages)
    assert cadence.calls == [
        ("c1", "contrib-1", "Which alias?"),
        ("c1", "contrib-1", "Which alias?"),
    ]


async def test_owner_review_handler_persists_idempotent_flag() -> None:
    documents = InMemoryDocumentStore()
    handler = OwnerReviewMessageHandler(documents)
    body = (
        '{"event_id":"evt-1","memory_id":"m1","flag_id":"flag-1","chronicle_id":"c1",'
        '"household_id":"h1","contributor_id":"u1","reason":"safety","score":0.9,'
        '"status":"pending"}'
    )
    await handler.handle_async(body)
    await handler.handle_async(body)
    flags = await documents.list_async("flags")
    assert len(flags) == 1
    assert flags[0]["id"] == "flag-1"
    assert flags[0]["memoryId"] == "m1"
    assert flags[0]["score"] == 0.9


async def test_alias_requested_handler_validates_and_records_alias_idempotently() -> None:
    repository, documents, events, guardian = create_guardian_harness()
    await repository.save_async(memory())
    await seed_contributor(documents)
    handler = AliasRequestedMessageHandler(repository, guardian)
    body = (
        '{"memory_id":"m1","chronicle_id":"c1","contributor_id":"contrib-1",'
        '"requested_alias":"Nana"}'
    )
    await handler.handle_async(body)
    await handler.handle_async(body)
    history = await documents.list_async("aliasHistory")
    assert len(history) == 1
    assert history[0]["newAlias"] == "Nana"
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert any(item.event_type == "alias.updated" for item in events.events)


async def test_alias_updated_handler_updates_contributor_and_history_idempotently() -> None:
    documents = InMemoryDocumentStore()
    await seed_contributor(documents)
    handler = AliasUpdatedMessageHandler(documents)
    body = (
        '{"contributor_id":"contrib-1","chronicle_id":"c1","household_id":"h1",'
        '"previous_alias":"Granny","display_alias":"Nana","memory_id":"m1"}'
    )
    await handler.handle_async(body)
    await handler.handle_async(body)
    history = await documents.list_async("aliasHistory")
    assert len(history) == 1
    assert history[0]["previousAlias"] == "Granny"
    assert history[0]["newAlias"] == "Nana"
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"


async def test_unknown_memory_messages_are_ignored_and_empty_payloads_rejected() -> None:
    repository, documents, _events, guardian = create_guardian_harness()
    writer = MemoryWriterHandler(repository, CountingEmbedding())
    alias_requested = AliasRequestedMessageHandler(repository, guardian)
    await writer.handle_async('{"memory_id":"missing","chronicle_id":"c1"}')
    await alias_requested.handle_async('{"memory_id":"missing","chronicle_id":"c1"}')
    empty_writer = MemoryWriterHandler(repository, CountingEmbedding())
    with pytest.raises(InvalidOperationError):
        await empty_writer.handle_async("")
    await OwnerReviewMessageHandler(documents).handle_async('{"event_id":"evt-only"}')
    assert await documents.get_async("flags", "evt-only", None) is not None
    await AliasUpdatedMessageHandler(documents).handle_async(
        '{"contributor_id":"missing-contributor","chronicle_id":"c1",'
        '"previous_alias":"Granny","display_alias":"Nana"}'
    )
    history = await documents.list_async("aliasHistory")
    assert any(item["contributorId"] == "missing-contributor" for item in history)


async def test_message_handlers_reject_missing_required_identifiers() -> None:
    repository, documents, _events, guardian = create_guardian_harness()
    cases = [
        MemoryWriterHandler(repository, CountingEmbedding()).handle_async('{"chronicle_id":"c1"}'),
        AliasRequestedMessageHandler(repository, guardian).handle_async('{"chronicle_id":"c1"}'),
        AliasUpdatedMessageHandler(documents).handle_async('{"contributor_id":"u1"}'),
        OwnerReviewMessageHandler(documents).handle_async(" "),
    ]
    for coroutine in cases:
        with pytest.raises(InvalidOperationError):
            await coroutine
