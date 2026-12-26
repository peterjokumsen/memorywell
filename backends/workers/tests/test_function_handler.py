import json
import logging

import pytest

from memorywell_core.agents import ChatMessage, EmbeddingDimensions
from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    ConsumerEventLedger,
    DocumentContainers,
    GuardianProcessingService,
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryChangeFeedProcessor,
    MemoryDocument,
    MemoryRepository,
)
from memorywell_core.persistence.handlers import (
    GuardianMessageHandler,
)
from memorywell_workers.functions import (
    CosmosChangeFeedFunction,
    QueueGuardianReviewFunction,
    QueueTranscriptionFunction,
)


class FakeChat:
    async def complete_async(self, messages: list[ChatMessage], json_object: bool) -> str:
        if messages and messages[0].content == (
            "You score a family memory submission for safety, sensitivity, "
            "quality, and duplicate-likelihood. Return JSON with keys: safety "
            "(0-1), sensitivity (0-1), quality (0-1), duplicate (0-1), "
            "reasons (list of short strings)."
        ):
            return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'
        return (
            '{"topic":"family","milestone":null,"date":null,'
            '"aliasChangeRequested":false,"requestedAlias":null}'
        )


class FakeEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        return [0.0] * EmbeddingDimensions.SIZE


def harness():
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    guardian = GuardianProcessingService(
        repository, documents, FakeChat(), RecordingEventPublisher()
    )
    processor = MemoryChangeFeedProcessor(FakeEmbedding(), guardian)
    return repository, documents, guardian, processor


def memory(memory_id: str) -> MemoryDocument:
    return MemoryDocument(
        id=memory_id,
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="garden memory",
        body="garden memory",
    )


async def test_cosmos_change_feed_function_processes_documents() -> None:
    repository, _documents, _guardian, processor = harness()
    item = memory("feed-fn")
    await repository.save_async(item)
    function = CosmosChangeFeedFunction(processor)
    await function.run_async([])
    before = await repository.get_async("feed-fn", "c1")
    assert before is not None
    assert before.embedding is None
    await function.run_async([item.to_dict()])
    stored = await repository.get_async("feed-fn", "c1")
    assert stored is not None
    assert stored.embedding is not None
    assert len(stored.embedding) == EmbeddingDimensions.SIZE
    assert stored.change_feed_processed


async def test_queue_transcription_logs_metadata_and_rejects_malformed_payloads() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents)
    records: list[str] = []

    class CollectingHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    logger = logging.getLogger("worker-transcription-test")
    logger.handlers = [CollectingHandler()]
    logger.setLevel(logging.INFO)
    function = QueueTranscriptionFunction(ledger, logger)
    valid = json.dumps(
        {
            "id": "evt-1",
            "eventType": "voice.received",
            "subject": "uploads/m1",
            "data": {"memory_id": "m-transcribe", "blob_url": "https://example.invalid/audio"},
        }
    )
    await function.run_async(valid)
    with pytest.raises(InvalidOperationError, match="Malformed"):
        await function.run_async("{bad")
    assert any("m-transcribe" in message for message in records)
    assert len(await documents.list_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER)) == 1


async def test_queue_guardian_review_processes_queued_message() -> None:
    repository, documents, guardian, _processor = harness()
    item = memory("queue-guardian")
    item.embedding = [0.1] * EmbeddingDimensions.SIZE
    await repository.save_async(item)
    ledger = ConsumerEventLedger(documents)
    function = QueueGuardianReviewFunction(GuardianMessageHandler(repository, guardian), ledger)
    message = json.dumps(
        {
            "id": "evt-g",
            "eventType": "memory.recorded",
            "subject": "memories/queue-guardian",
            "data": {"memory_id": "queue-guardian", "chronicle_id": "c1"},
        }
    )
    await function.run_async(message)
    stored = await repository.get_async("queue-guardian", "c1")
    assert stored is not None
    assert stored.guardian_status == "clean"
    assert len(await documents.list_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER)) == 1
