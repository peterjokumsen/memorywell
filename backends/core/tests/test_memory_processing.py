from datetime import UTC, datetime

import pytest

from memorywell_core.agents import (
    ChatMessage,
    EmbeddingDimensions,
    PromptContext,
    PromptContextService,
    RagMemoryRetriever,
)
from memorywell_core.errors import AiQuotaExceededError, InvalidOperationError
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    DigestService,
    GuardianProcessingService,
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryChangeFeedProcessor,
    MemoryDocument,
    MemoryProcessingService,
    MemoryRepository,
    MemoryWriteRequest,
    PostgresConnectionString,
    Uuid5,
)
from memorywell_core.persistence.handlers import (
    GuardianMessageHandler,
    MemoryDigestHandler,
)


class FakeChat:
    def __init__(self, respond=None):
        self.respond = respond or self.default_chat

    @staticmethod
    def default_chat(system: str, user: str) -> str:
        if "score a family memory" in system.lower():
            if "unsafe" in user.lower():
                return (
                    '{"safety":0.9,"sensitivity":0.1,"quality":1,"duplicate":0,'
                    '"reasons":["safety"]}'
                )
            return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'
        return (
            '{"topic":"family","milestone":"first","date":"2026-01-01",'
            '"aliasChangeRequested":false,"requestedAlias":null}'
        )

    async def complete_async(self, messages: list[ChatMessage], json_object: bool) -> str:
        system = messages[0].content if messages else ""
        user = messages[1].content if len(messages) > 1 else ""
        return self.respond(system, user)


class FakeEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        embedding = [0.0] * EmbeddingDimensions.SIZE
        if "garden" in text.lower():
            embedding[0] = 1.0
        elif "bedtime" in text.lower():
            embedding[1] = 1.0
        else:
            embedding[2] = 1.0
        return embedding


class WrongEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        return [0.1, 0.2]


class ThrowingChat:
    async def complete_async(self, messages, json_object):
        raise AiQuotaExceededError("hh-test", "guardian", "household-cost")


class ThrowingEmbedding:
    async def generate_embedding_async(self, text: str):
        raise AiQuotaExceededError("hh-test", "embedding", "household-cost")


class UnavailableChat:
    async def complete_async(self, messages, json_object):
        raise InvalidOperationError("Azure OpenAI not configured")


class UnavailableEmbedding:
    async def generate_embedding_async(self, text: str):
        raise InvalidOperationError("Azure OpenAI embedding model not configured")


class FlakyMirror:
    def __init__(self, failures: int) -> None:
        self._inner = InMemoryMemoryMirror()
        self._failures = failures
        self.attempts = 0

    async def upsert_async(self, memory: MemoryDocument) -> None:
        self.attempts += 1
        if self.attempts <= self._failures:
            raise RuntimeError("transient mirror failure")
        await self._inner.upsert_async(memory)

    def get_documents(self) -> list[MemoryDocument]:
        return self._inner.get_documents()


class FlakyEventPublisher:
    def __init__(self, failures: int) -> None:
        self._failures = failures
        self._attempts = 0
        self.events = []

    async def publish_async(self, event) -> None:
        self._attempts += 1
        if self._attempts <= self._failures:
            raise RuntimeError("transient publish failure")
        self.events.append(event)


def create_harness(respond=None):
    store = InMemoryMemoryStore()
    mirror = InMemoryMemoryMirror()
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    chat = FakeChat(respond)
    embedding = FakeEmbedding()
    repository = MemoryRepository(store, mirror, attempts=1, retry_delay=0)
    guardian = GuardianProcessingService(repository, documents, chat, events)
    processor = MemoryProcessingService(repository, chat, embedding, guardian, events)
    digest = DigestService(repository, documents)
    change_feed = MemoryChangeFeedProcessor(embedding, guardian)
    return {
        "store": store,
        "mirror": mirror,
        "documents": documents,
        "events": events,
        "repository": repository,
        "guardian": guardian,
        "processor": processor,
        "digest": digest,
        "change_feed": change_feed,
        "guardian_handler": GuardianMessageHandler(repository, guardian),
        "digest_handler": MemoryDigestHandler(repository, digest),
    }


async def test_processing_persists_memory_and_embedding_to_store_and_mirror() -> None:
    harness = create_harness()
    saved = await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "A garden memory", household_id="h1")
    )
    assert saved.id.strip()
    assert saved.topic == "family"
    assert saved.milestone == "first"
    assert saved.text == "A garden memory"
    assert saved.body == "A garden memory"
    assert saved.alias_at_write_time == "Nana"
    assert saved.author_alias == "Nana"
    assert saved.embedding is not None
    assert len(saved.embedding) == EmbeddingDimensions.SIZE
    assert saved.embedding[0] == 1.0
    stored = await harness["repository"].get_async(saved.id, "c1")
    assert stored is not None
    assert stored.id == saved.id
    assert len(harness["mirror"].get_documents()) == 1
    recorded = [item for item in harness["events"].events if item.event_type == "memory.recorded"]
    assert len(recorded) == 1
    assert recorded[0].id == str(Uuid5.create(f"memory.recorded|{saved.id}"))


async def test_repeated_processing_upserts_same_memory_and_event_identity() -> None:
    harness = create_harness()
    request = MemoryWriteRequest("c1", "u1", "Nana", "same memory")
    first = await harness["processor"].process_async(request)
    second = await harness["processor"].process_async(request)
    assert first.id == second.id
    assert len(await harness["repository"].list_async("c1")) == 1
    recorded = [item for item in harness["events"].events if item.event_type == "memory.recorded"]
    assert len(recorded) == 2
    assert all(item.id == str(Uuid5.create(f"memory.recorded|{first.id}")) for item in recorded)


async def test_publish_failure_after_persistence_is_retry_safe() -> None:
    store = InMemoryMemoryStore()
    mirror = InMemoryMemoryMirror()
    chat = FakeChat()
    embedding = FakeEmbedding()
    repository = MemoryRepository(store, mirror, attempts=1, retry_delay=0)
    events = FlakyEventPublisher(failures=1)
    processor = MemoryProcessingService(repository, chat, embedding, guardian=None, events=events)
    request = MemoryWriteRequest("c1", "u1", "Nana", "retryable memory")
    with pytest.raises(RuntimeError):
        await processor.process_async(request)
    after_failure = await repository.list_async("c1")
    assert len(after_failure) == 1
    retried = await processor.process_async(request)
    assert retried.id == after_failure[0].id
    assert len(await repository.list_async("c1")) == 1
    assert len(events.events) == 1


async def test_processing_preserves_explicit_historical_date_over_ai_suggestion() -> None:
    harness = create_harness()
    saved = await harness["processor"].process_async(
        MemoryWriteRequest(
            "c1",
            "u1",
            "Nana",
            "A memory from long ago",
            date="1995-04-18",
        )
    )
    assert saved.date == "1995-04-18"


async def test_processing_preserves_ai_extracted_historical_date_when_request_omits_it() -> None:
    def respond(system: str, user: str) -> str:
        if "score a family memory" in system.lower():
            return FakeChat.default_chat(system, user)
        return (
            '{"topic":"family","milestone":null,"date":"1988-07-04",'
            '"aliasChangeRequested":false,"requestedAlias":null}'
        )

    harness = create_harness(respond)
    saved = await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "We watched the town fireworks")
    )
    assert saved.date == "1988-07-04"


async def test_processing_service_uses_extracted_alias_request_when_present() -> None:
    def respond(system: str, user: str) -> str:
        if "score a family memory" in system.lower():
            return FakeChat.default_chat(system, user)
        return (
            '{"topic":"family","milestone":null,"date":null,'
            '"aliasChangeRequested":true,"requestedAlias":"Nana"}'
        )

    harness = create_harness(respond)
    saved = await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Granny", "Please call me Nana")
    )
    assert saved.alias_change_requested
    assert saved.requested_alias == "Nana"
    assert any(item.event_type == "alias.requested" for item in harness["events"].events)


async def test_repository_retries_transient_failures_and_upserts_idempotently() -> None:
    store = InMemoryMemoryStore()
    mirror = FlakyMirror(failures=1)
    repository = MemoryRepository(store, mirror, attempts=2, retry_delay=0)
    memory = MemoryDocument(
        id="m1",
        chronicle_id="c1",
        contributor_id="u1",
        text="text",
        body="text",
    )
    await repository.save_async(memory)
    await repository.save_async(memory)
    assert mirror.attempts == 3
    assert len(mirror.get_documents()) == 1
    assert len(await store.list_async("c1")) == 1


async def test_guardian_flag_persistence_is_idempotent() -> None:
    harness = create_harness()
    saved = await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "This is unsafe content", household_id="h1")
    )
    assert saved.guardian_status == "flagged"
    assert saved.guardian_flag_id is not None
    await harness["guardian"].process_async(saved)
    flags = await harness["documents"].list_async("flags")
    assert len(flags) == 1
    assert flags[0]["status"] == "pending"
    assert flags[0]["type"] == "memory"
    assert flags[0]["id"] == saved.guardian_flag_id
    flagged_events = [
        item for item in harness["events"].events if item.event_type == "memory.flagged"
    ]
    assert flagged_events
    assert all(item.data["flag_id"] == saved.guardian_flag_id for item in flagged_events)


async def test_valid_alias_request_updates_contributor_and_records_history_idempotently() -> None:
    harness = create_harness()
    await harness["documents"].upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
        },
    )
    saved = await harness["processor"].process_async(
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
    assert saved.guardian_status == "clean"
    await harness["processor"].process_async(
        MemoryWriteRequest(
            "c1",
            "contrib-1",
            "Granny",
            "Call me Nana",
            household_id="h1",
            id=saved.id,
            alias_change_requested=True,
            requested_alias="Nana",
        )
    )
    history = await harness["documents"].list_async("aliasHistory")
    assert len(history) == 1
    assert history[0]["previousAlias"] == "Granny"
    assert history[0]["newAlias"] == "Nana"
    contributor = await harness["documents"].get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
    alias_events = [item for item in harness["events"].events if item.event_type == "alias.updated"]
    assert alias_events
    assert all(
        item.id == str(Uuid5.create("alias.updated|contrib-1|c1|Nana")) for item in alias_events
    )


async def test_invalid_alias_request_creates_alias_flag_without_history() -> None:
    harness = create_harness()
    await harness["documents"].upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
        },
    )
    await harness["documents"].upsert_async(
        "contributors",
        {
            "id": "contrib-2",
            "householdId": "h1",
            "displayAlias": {"c1": "Mum"},
        },
    )
    saved = await harness["processor"].process_async(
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
    flags = await harness["documents"].list_async("flags")
    assert len(flags) == 1
    assert flags[0]["type"] == "alias"
    assert flags[0]["requestedAlias"] == "Mum"
    assert await harness["documents"].list_async("aliasHistory") == []
    assert saved.guardian_status == "alias-pending"
    assert any(item.event_type == "alias.requested" for item in harness["events"].events)
    assert not any(item.event_type == "alias.updated" for item in harness["events"].events)


async def test_rag_retrieves_relevant_memories_and_prompt_context_uses_them() -> None:
    harness = create_harness()
    await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "garden sunset")
    )
    await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "bedtime story")
    )
    embedding = FakeEmbedding()
    from memorywell_core.agents.rag import Rag

    retrieved = await Rag.retrieve_scoped_by_text_async(
        harness["repository"],
        embedding,
        __import__("memorywell_core.agents.rag", fromlist=["RagScope"]).RagScope("c1", "u1"),
        "garden",
    )
    context = await PromptContextService(
        RagMemoryRetriever(harness["repository"], embedding)
    ).enrich_async(PromptContext("c1", "u1", "Nana"))
    assert retrieved[0] == "garden sunset"
    assert context.memories is not None
    assert "garden sunset" in context.memories


async def test_digest_persists_idempotently_and_message_handler_generates_it() -> None:
    harness = create_harness()
    saved = await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "garden sunset")
    )
    await harness["processor"].process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "bedtime story")
    )
    timestamp = datetime.now(UTC)
    first = await harness["digest"].generate_async("c1", "h1", timestamp)
    await harness["digest"].generate_async("c1", "h1", timestamp)
    await harness["digest_handler"].handle_async(
        f'{{"memory_id":"{saved.id}","chronicle_id":"c1","household_id":"h1"}}'
    )
    digests = await harness["documents"].list_async("digests")
    assert len(digests) == 1
    assert digests[0]["memoryCount"] == 2
    assert len(digests[0]["highlights"]) == 2
    assert first["id"] == digests[0]["id"]


async def test_change_feed_processes_once_and_skips_already_processed_documents() -> None:
    harness = create_harness()
    memory = MemoryDocument(
        id="feed-1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="garden memory",
        body="garden memory",
    )
    await harness["repository"].save_async(memory)
    first = await harness["change_feed"].process_async([memory])
    stored = await harness["repository"].get_async("feed-1", "c1")
    assert stored is not None
    second = await harness["change_feed"].process_async([stored])
    assert first == 1
    assert second == 0
    assert stored.embedding is not None
    assert len(stored.embedding) == EmbeddingDimensions.SIZE
    assert stored.change_feed_processed
    assert stored.guardian_status == "clean"


async def test_change_feed_skips_malformed_and_unidentified_documents() -> None:
    harness = create_harness()
    processed = await harness["change_feed"].process_async([{"id": ""}, {"id": {"bad": "object"}}])
    assert processed == 0


async def test_change_feed_defers_quota_blocked_document_and_continues_batch() -> None:
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(
        repository,
        documents,
        FakeChat(
            lambda _s, _u: ('{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}')
        ),
        events,
    )

    class QuotaForTextEmbedding:
        async def generate_embedding_async(self, text: str):
            if "quota" in text:
                raise AiQuotaExceededError("hh-test", "embedding", "household-cost")
            return [0.1] * EmbeddingDimensions.SIZE

    processor = MemoryChangeFeedProcessor(QuotaForTextEmbedding(), guardian)
    blocked = MemoryDocument(
        id="feed-quota",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="quota memory",
        body="quota memory",
    )
    healthy = MemoryDocument(
        id="feed-healthy",
        household_id="h2",
        chronicle_id="c2",
        contributor_id="u2",
        alias_at_write_time="Papa",
        author_alias="Papa",
        text="garden memory",
        body="garden memory",
    )
    await repository.save_async(blocked)
    await repository.save_async(healthy)
    processed = await processor.process_async([blocked, healthy])
    assert processed == 2
    deferred = await repository.get_async("feed-quota", "c1")
    assert deferred is not None
    assert deferred.guardian_status == "quota-deferred"
    assert not deferred.change_feed_processed
    assert deferred.embedding is None
    stored_healthy = await repository.get_async("feed-healthy", "c2")
    assert stored_healthy is not None
    assert stored_healthy.guardian_status == "clean"
    assert stored_healthy.change_feed_processed
    assert stored_healthy.embedding is not None
    flagged = [item for item in events.events if item.event_type == "memory.flagged"]
    assert len(flagged) == 1
    assert flagged[0].data["reason"] == "ai-quota-deferred"


async def test_guardian_message_handler_processes_known_memory_and_rejects_invalid() -> None:
    harness = create_harness()
    memory = MemoryDocument(
        id="msg-1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="garden memory",
        body="garden memory",
        embedding=[0.1] * EmbeddingDimensions.SIZE,
    )
    await harness["repository"].save_async(memory)
    await harness["guardian_handler"].handle_async('{"memory_id":"msg-1","chronicle_id":"c1"}')
    stored = await harness["repository"].get_async("msg-1", "c1")
    assert stored is not None
    assert stored.guardian_status == "clean"
    with pytest.raises(InvalidOperationError):
        await harness["guardian_handler"].handle_async('{"chronicle_id":"c1"}')
    import json

    with pytest.raises(json.JSONDecodeError):
        await harness["guardian_handler"].handle_async("not-json")


async def test_guardian_message_handler_defers_quota_blocked_memory() -> None:
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, ThrowingChat(), events)
    memory = MemoryDocument(
        id="msg-quota",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="memory",
        body="memory",
        embedding=[0.1] * EmbeddingDimensions.SIZE,
    )
    await repository.save_async(memory)
    handler = GuardianMessageHandler(repository, guardian)
    await handler.handle_async('{"memory_id":"msg-quota","chronicle_id":"c1"}')
    stored = await repository.get_async("msg-quota", "c1")
    assert stored is not None
    assert stored.guardian_status == "quota-deferred"
    assert not stored.change_feed_processed
    assert len([item for item in events.events if item.event_type == "memory.flagged"]) == 1


async def test_memory_processing_preserves_capture_and_flags_safety_when_quota_exceeded() -> None:
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, ThrowingChat(), events)
    processor = MemoryProcessingService(
        repository, ThrowingChat(), ThrowingEmbedding(), guardian, events
    )
    saved = await processor.process_async(
        MemoryWriteRequest(
            "c1", "u1", "Nana", "A memory that must not be lost", household_id="family-1"
        )
    )
    assert saved.text == "A memory that must not be lost"
    assert saved.embedding is None
    assert saved.guardian_status == "quota-deferred"
    assert not saved.change_feed_processed
    persisted = await repository.get_async(saved.id, "c1")
    assert persisted is not None
    assert any(item.event_type == "memory.recorded" for item in events.events)
    flagged = [item for item in events.events if item.event_type == "memory.flagged"]
    assert len(flagged) == 1
    assert flagged[0].data["reason"] == "ai-quota-deferred"
    assert saved.topic == "uncategorized"


async def test_memory_processing_degrades_when_ai_models_are_unavailable() -> None:
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, UnavailableChat(), events)
    processor = MemoryProcessingService(
        repository, UnavailableChat(), UnavailableEmbedding(), guardian, events
    )
    saved = await processor.process_async(
        MemoryWriteRequest("c1", "u1", "Nana", "A memory kept without AI", household_id="family-1")
    )
    assert saved.text == "A memory kept without AI"
    assert saved.topic == "uncategorized"
    assert saved.date == saved.created_at.date().isoformat()
    assert saved.embedding is None
    assert saved.guardian_status == "quota-deferred"
    assert not saved.change_feed_processed
    persisted = await repository.get_async(saved.id, "c1")
    assert persisted is not None and persisted.text == "A memory kept without AI"
    event_types = [item.event_type for item in events.events]
    assert "memory.recorded" in event_types
    assert "memory.flagged" in event_types


async def test_memory_processing_persists_tags_and_memory_round_trip_preserves_media() -> None:
    harness = create_harness()
    saved = await harness["processor"].process_async(
        MemoryWriteRequest(
            "c1",
            "u1",
            "Nana",
            "Tagged memory",
            household_id="family-1",
            tags=("family", "trip"),
        )
    )
    assert saved.tags == ["family", "trip"]
    photo_media = {"container": "photos", "blobName": "m1/hash.png"}
    audio_media = {"container": "voice-notes", "blobName": "m1/hash.wav"}
    saved.photo_url = "/api/media/m1?kind=photo&variant=display"
    saved.photo_media = photo_media
    saved.audio_url = "/api/media/m1?kind=voice"
    saved.audio_media = audio_media
    saved.has_audio = True
    round_tripped = MemoryDocument.from_dict(saved.to_dict())
    assert round_tripped.tags == ["family", "trip"]
    assert round_tripped.photo_url == saved.photo_url
    assert round_tripped.photo_media == photo_media
    assert round_tripped.audio_url == saved.audio_url
    assert round_tripped.audio_media == audio_media
    assert round_tripped.has_audio is True


async def test_change_feed_defers_when_ai_models_are_unavailable() -> None:
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, UnavailableChat(), events)
    processor = MemoryChangeFeedProcessor(UnavailableEmbedding(), guardian)
    memory = MemoryDocument(
        id="feed-unavailable",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="garden memory",
        body="garden memory",
    )
    await repository.save_async(memory)
    processed = await processor.process_async([memory])
    assert processed == 1
    stored = await repository.get_async("feed-unavailable", "c1")
    assert stored is not None
    assert stored.embedding is None
    assert stored.guardian_status == "quota-deferred"
    assert not stored.change_feed_processed


async def test_prompt_context_degrades_when_embedding_is_unavailable() -> None:
    class UnavailableRetriever:
        async def retrieve_async(self, *args, **kwargs):
            raise InvalidOperationError("embedding model not configured")

    context = await PromptContextService(UnavailableRetriever()).enrich_async(
        PromptContext("c1", "u1", "Nana")
    )
    assert context.memories == ()


async def test_embedding_dimension_is_validated() -> None:
    from memorywell_core.agents import Curator

    wrong_embedding = WrongEmbedding()
    with pytest.raises(InvalidOperationError):
        await Curator.generate_embedding_async("text", wrong_embedding)


async def test_curator_rejects_invalid_json_as_unavailable_model() -> None:
    from memorywell_core.agents import Curator

    with pytest.raises(InvalidOperationError, match="invalid JSON"):
        Curator.parse_extraction("not-json")


async def test_guardian_message_handler_defers_when_guardian_raises_unavailable() -> None:
    import logging

    class RaisingGuardian:
        async def process_async(self, memory):
            raise InvalidOperationError("guardian unavailable")

        async def defer_for_quota_async(self, memory):
            memory.guardian_status = "quota-deferred"
            return memory

    class CaptureLogger(logging.Logger):
        def __init__(self) -> None:
            super().__init__("guardian-handler-test")
            self.messages: list[str] = []

        def warning(self, msg, *args):
            self.messages.append(msg % args)

    for index, logger in enumerate((CaptureLogger(), None)):
        repository = MemoryRepository(
            InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
        )
        memory = MemoryDocument(
            id=f"msg-unavailable-{index}",
            household_id="h1",
            chronicle_id="c1",
            contributor_id="u1",
            alias_at_write_time="Nana",
            author_alias="Nana",
            text="memory",
            body="memory",
            embedding=[0.1] * EmbeddingDimensions.SIZE,
        )
        await repository.save_async(memory)
        handler = GuardianMessageHandler(repository, RaisingGuardian(), logger)
        await handler.handle_async(f'{{"memory_id":"msg-unavailable-{index}","chronicle_id":"c1"}}')
        if logger is not None:
            assert any("AI unavailable for guardian message" in item for item in logger.messages)


def test_postgres_uri_connection_string_is_converted_for_libpq() -> None:
    from psycopg.conninfo import conninfo_to_dict

    normalized = PostgresConnectionString.normalize(
        "postgresql://user:p%40ss@pg.example.com:5432/memorywell?sslmode=verify-full"
    )
    parsed = conninfo_to_dict(normalized)
    assert parsed["host"] == "pg.example.com"
    assert str(parsed["port"]) == "5432"
    assert parsed["dbname"] == "memorywell"
    assert parsed["user"] == "user"
    assert parsed["password"] == "p@ss"
    assert parsed["sslmode"] == "verify-full"
    assert (
        conninfo_to_dict(
            PostgresConnectionString.normalize("postgresql://user:pass@pg.example.com/db")
        )["sslmode"]
        == "require"
    )
    assert (
        conninfo_to_dict(
            PostgresConnectionString.normalize(
                "postgresql://user:pass@pg.example.com/db?sslmode=disable"
            )
        )["sslmode"]
        == "disable"
    )
    assert (
        PostgresConnectionString.normalize("Host=localhost;Database=memorywell")
        == "Host=localhost;Database=memorywell"
    )


def test_uuid5_matches_rfc4122_known_vector() -> None:
    import uuid

    assert Uuid5.create("memory-1") == uuid.UUID("3795b8da-2477-5df6-aef3-4d9aaee568b3")
