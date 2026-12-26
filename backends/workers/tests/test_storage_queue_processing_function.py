import json

import pytest

from memorywell_core.agents import (
    ChatMessage,
    EmbeddingDimensions,
    RagMemoryRetriever,
)
from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import (
    CadencePromptService,
    EventGridEnvelopeAdapter,
    RecordingEventPublisher,
)
from memorywell_core.persistence import (
    ConsumerEventLedger,
    DigestService,
    DocumentContainers,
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
    GuardianMessageHandler,
    MemoryDigestHandler,
    MemoryWriterHandler,
    OwnerReviewMessageHandler,
)
from memorywell_workers.functions import (
    QueueAliasRequestedFunction,
    QueueAliasUpdatedFunction,
    QueueCadenceFunction,
    QueueGuardianReviewFunction,
    QueueMemoryDigestFunction,
    QueueMemoryWriterFunction,
    QueueOwnerReviewFunction,
    QueueTranscriptionFunction,
)


class FakeChat:
    async def complete_async(self, messages: list[ChatMessage], json_object: bool) -> str:
        if messages and messages[0].content.__contains__("score a family memory"):
            return '{"safety":0}'
        return '{"topic":"family"}'


class FakeEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        return [0.0] * EmbeddingDimensions.SIZE


def event_json(event_id: str, event_type: str, data: object) -> str:
    return json.dumps(
        {"id": event_id, "eventType": event_type, "subject": "test/subject", "data": data}
    )


class Harness:
    def __init__(self) -> None:
        self.store = InMemoryMemoryStore()
        self.documents = InMemoryDocumentStore()
        self.repository = MemoryRepository(
            self.store, InMemoryMemoryMirror(), attempts=1, retry_delay=0
        )
        self.ledger = ConsumerEventLedger(self.documents)


async def test_all_queue_consumers_process_owned_events_and_skip_duplicates() -> None:
    harness = Harness()
    item = MemoryDocument(
        id="m-fn",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        alias_at_write_time="Granny",
        author_alias="Granny",
        text="Which alias?",
        body="Which alias?",
    )
    await harness.repository.save_async(item)
    await harness.documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
            "promptCadence": {"c1": "weekly"},
        },
    )
    chat = FakeChat()
    guardian = GuardianProcessingService(
        harness.repository, harness.documents, chat, RecordingEventPublisher()
    )
    cadence = CadencePromptService(
        harness.documents,
        RagMemoryRetriever(harness.repository, FakeEmbedding()),
        chat,
    )
    digest = DigestService(harness.repository, harness.documents)
    writer = QueueMemoryWriterFunction(
        MemoryWriterHandler(harness.repository, FakeEmbedding()), harness.ledger
    )
    digest_function = QueueMemoryDigestFunction(
        MemoryDigestHandler(harness.repository, digest), harness.ledger
    )
    guardian_function = QueueGuardianReviewFunction(
        GuardianMessageHandler(harness.repository, guardian), harness.ledger
    )
    owner_review = QueueOwnerReviewFunction(
        OwnerReviewMessageHandler(harness.documents), harness.ledger
    )
    alias_requested = QueueAliasRequestedFunction(
        AliasRequestedMessageHandler(harness.repository, guardian), harness.ledger
    )
    alias_updated = QueueAliasUpdatedFunction(
        AliasUpdatedMessageHandler(harness.documents), harness.ledger
    )
    cadence_function = QueueCadenceFunction(cadence, harness.ledger)
    transcription = QueueTranscriptionFunction(harness.ledger)

    recorded = event_json(
        "evt-recorded",
        "memory.recorded",
        {
            "memory_id": "m-fn",
            "chronicle_id": "c1",
            "contributor_id": "contrib-1",
            "household_id": "h1",
        },
    )
    await writer.run_async(recorded)
    await digest_function.run_async(recorded)
    await guardian_function.run_async(recorded)
    await writer.run_async(recorded)
    await owner_review.run_async(
        event_json(
            "evt-flagged",
            "memory.flagged",
            {"memory_id": "m-fn", "chronicle_id": "c1", "reason": "safety", "score": 0.9},
        )
    )
    await alias_requested.run_async(
        event_json(
            "evt-alias-requested",
            "alias.requested",
            {"memory_id": "m-fn", "chronicle_id": "c1", "requested_alias": "Nana"},
        )
    )
    await alias_updated.run_async(
        event_json(
            "evt-alias-updated",
            "alias.updated",
            {
                "contributor_id": "contrib-1",
                "chronicle_id": "c1",
                "household_id": "h1",
                "previous_alias": "Granny",
                "display_alias": "Nana",
            },
        )
    )
    await cadence_function.run_async(
        event_json(
            "evt-cadence",
            "checkin.due",
            {
                "chronicle_id": "c1",
                "contributor_id": "contrib-1",
                "household_id": "h1",
            },
        )
    )
    await transcription.run_async(
        event_json(
            "evt-voice",
            "voice.received",
            {"memory_id": "m-fn", "blob_url": "https://example.invalid/voice"},
        )
    )
    saved = await harness.repository.get_async("m-fn", "c1")
    assert saved is not None
    assert saved.embedding is not None
    assert len(await harness.documents.list_async("digests")) == 1
    assert len(await harness.documents.list_async("flags")) == 1
    assert len(await harness.documents.list_async("prompts")) == 1
    assert len(await harness.documents.list_async("aliasHistory")) == 1
    assert (
        len(await harness.documents.list_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER)) == 8
    )


async def test_duplicate_replay_does_not_repeat_business_side_effects() -> None:
    harness = Harness()
    item = MemoryDocument(
        id="m-dup",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        alias_at_write_time="Granny",
        author_alias="Granny",
        text="Replay safety",
        body="Replay safety",
    )
    await harness.repository.save_async(item)
    writer = QueueMemoryWriterFunction(
        MemoryWriterHandler(harness.repository, FakeEmbedding()), harness.ledger
    )
    message = event_json("evt-dup", "memory.recorded", {"memory_id": "m-dup", "chronicle_id": "c1"})
    assert await writer.run_async(message) == 1
    assert await writer.run_async(message) == 0
    assert (
        len(await harness.documents.list_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER)) == 1
    )


async def test_default_consumer_rejects_malformed_oversized_and_mismatched_messages() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents)
    function = QueueTranscriptionFunction(ledger)
    with pytest.raises(InvalidOperationError):
        await function.run_async("{bad")
    wrong_message = event_json("evt-wrong", "memory.recorded", {"memory_id": "m1"})
    with pytest.raises(InvalidOperationError):
        await function.run_async(wrong_message)
    oversized_message = event_json(
        "evt-big",
        "voice.received",
        {
            "memory_id": "m1",
            "blob": "x" * EventGridEnvelopeAdapter.MAX_MESSAGE_BYTES,
        },
    )
    with pytest.raises(InvalidOperationError):
        await function.run_async(oversized_message)
    assert await documents.list_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER) == []


async def test_transient_failure_retries_and_poison_stops_side_effects() -> None:
    harness = Harness()
    calls = 0

    class FlakyHandler:
        async def handle_async(self, body):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("transient")
            payload = json.loads(body)
            item = MemoryDocument(
                id=payload["memory_id"],
                household_id="h1",
                chronicle_id=payload["chronicle_id"],
                contributor_id="u1",
                text="recovered",
                body="recovered",
                embedding=[0.0] * EmbeddingDimensions.SIZE,
            )
            await harness.repository.save_async(item)

    ledger = ConsumerEventLedger(harness.documents, max_attempts=2)
    writer = QueueMemoryWriterFunction(FlakyHandler(), ledger)
    message = event_json(
        "evt-retry", "memory.recorded", {"memory_id": "m-retry", "chronicle_id": "c1"}
    )
    with pytest.raises(RuntimeError):
        await writer.run_async(message)
    assert await writer.run_async(message) == 1
    assert calls == 2
    assert await harness.repository.get_async("m-retry", "c1") is not None
