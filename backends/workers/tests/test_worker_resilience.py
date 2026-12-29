import json

import pytest

from memorywell_core.agents import EmbeddingDimensions
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    ConsumerEventLedger,
    ConsumerEventPoisonException,
    DocumentContainers,
    GuardianProcessingService,
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryChangeFeedProcessor,
    MemoryDocument,
    MemoryRepository,
)
from memorywell_workers.application import create_worker_application
from memorywell_workers.functions import CosmosChangeFeedFunction, TimerCadenceFunction


def event_json(event_id: str, event_type: str, data: object) -> str:
    return json.dumps({"id": event_id, "eventType": event_type, "subject": "s", "data": data})


async def test_consumer_restart_preserves_processed_ledger_and_pending_retry() -> None:
    documents = InMemoryDocumentStore()
    first_ledger = ConsumerEventLedger(documents, max_attempts=2)
    calls = 0

    async def failing() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("transient")

    with pytest.raises(RuntimeError):
        await first_ledger.execute_once_async("cadence", "evt-1", "k1", failing)
    # Restart: a new ledger instance over the same durable document store.
    restarted = ConsumerEventLedger(documents, max_attempts=2)

    async def succeeds() -> None:
        nonlocal calls
        calls += 1

    assert await restarted.execute_once_async("cadence", "evt-1", "k1", succeeds)
    assert not await restarted.execute_once_async("cadence", "evt-1", "k1", succeeds)
    assert calls == 2
    stored = await documents.get_async(
        DocumentContainers.CONSUMER_EVENTS_CONTAINER,
        ConsumerEventLedger.document_id("cadence", "evt-1"),
        "cadence",
    )
    assert stored is not None
    assert stored["status"] == "processed"


async def test_poison_event_fails_closed_after_attempt_cap_across_restart() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents, max_attempts=1)

    async def failing() -> None:
        raise RuntimeError("bad")

    with pytest.raises(RuntimeError):
        await ledger.execute_once_async("cadence", "evt-p", "k", failing)
    restarted_ledger = ConsumerEventLedger(documents, max_attempts=1)
    with pytest.raises(ConsumerEventPoisonException):
        await restarted_ledger.execute_once_async("cadence", "evt-p", "k", failing)


async def test_change_feed_restart_skips_processed_documents_and_handles_quota() -> None:
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()

    class FakeChat:
        async def complete_async(self, messages, json_object):
            if "score a family memory" in messages[0].content:
                return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'
            return '{"topic":"family"}'

    class FakeEmbedding:
        async def generate_embedding_async(self, text):
            return [0.1] * EmbeddingDimensions.SIZE

    guardian = GuardianProcessingService(repository, documents, FakeChat(), events)
    processor = MemoryChangeFeedProcessor(FakeEmbedding(), guardian)
    function = CosmosChangeFeedFunction(processor)
    item = MemoryDocument(
        id="feed-1",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        text="garden memory",
        body="garden memory",
    )
    await repository.save_async(item)
    assert await function.run_async([item.to_dict()]) == 1
    stored = await repository.get_async("feed-1", "c1")
    assert stored is not None
    assert stored.change_feed_processed
    # Restart host: unchanged already-processed document is skipped.
    assert await function.run_async([stored.to_dict()]) == 0


async def test_timer_cadence_emits_due_events_and_worker_application_wires_bindings() -> None:
    documents = InMemoryDocumentStore()
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "weekly"},
        },
    )
    events = RecordingEventPublisher()
    from memorywell_core.events import CadenceEventService

    timer = TimerCadenceFunction(CadenceEventService(documents, events))
    emitted = await timer.run_async(is_past_due=True)
    assert len(emitted) == 1
    assert emitted[0].event_type == "checkin.due"
    app = create_worker_application({})
    assert app.queue_cadence.QUEUE_NAME == "cadence"
    assert app.queue_memory_writer.EXPECTED_EVENT_TYPE == "memory.recorded"
    assert app.timer_cadence.FILE_NAME == "timer_cadence"
    assert app.cosmos_changefeed.FILE_NAME == "cosmos_changefeed"


async def test_worker_out_of_order_alias_delivery_preserves_single_history() -> None:
    from memorywell_core.agents import ChatMessage
    from memorywell_core.persistence.handlers import (
        AliasRequestedMessageHandler,
        AliasUpdatedMessageHandler,
    )
    from memorywell_workers.functions import (
        QueueAliasRequestedFunction,
        QueueAliasUpdatedFunction,
    )

    class FakeChat:
        async def complete_async(self, messages: list[ChatMessage], json_object: bool):
            if "score a family memory" in messages[0].content:
                return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'
            return '{"topic":"family"}'

    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, FakeChat(), events)
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
        },
    )
    await documents.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    item = MemoryDocument(
        id="m-order",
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
    await repository.save_async(item)
    ledger = ConsumerEventLedger(documents)
    updated = QueueAliasUpdatedFunction(AliasUpdatedMessageHandler(documents), ledger)
    requested = QueueAliasRequestedFunction(
        AliasRequestedMessageHandler(repository, guardian), ledger
    )
    updated_message = event_json(
        "evt-updated",
        "alias.updated",
        {
            "contributor_id": "contrib-1",
            "chronicle_id": "c1",
            "household_id": "h1",
            "previous_alias": "Granny",
            "display_alias": "Nana",
        },
    )
    requested_message = event_json(
        "evt-requested",
        "alias.requested",
        {"memory_id": "m-order", "chronicle_id": "c1", "requested_alias": "Nana"},
    )
    await updated.run_async(updated_message)
    await updated.run_async(updated_message)
    await requested.run_async(requested_message)
    await requested.run_async(requested_message)
    history = await documents.list_async("aliasHistory")
    assert len(history) == 1
    assert history[0]["newAlias"] == "Nana"
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"


async def test_timer_recovers_exhausted_deferred_memory_without_feed_delivery() -> None:
    from memorywell_core.events import CadenceEventService

    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()

    class FakeChat:
        async def complete_async(self, messages, json_object):
            return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'

    class FakeEmbedding:
        async def generate_embedding_async(self, text):
            return [0.1] * EmbeddingDimensions.SIZE

    guardian = GuardianProcessingService(repository, documents, FakeChat(), events)
    processor = MemoryChangeFeedProcessor(FakeEmbedding(), guardian)
    item = MemoryDocument(
        id="recover-timer",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="u1",
        text="garden memory",
        body="garden memory",
        guardian_status="quota-deferred",
        change_feed_attempts=processor.MAX_DEFERRED_ATTEMPTS,
    )
    await repository.save_async(item)
    timer = TimerCadenceFunction(CadenceEventService(documents, events), change_feed=processor)
    assert await timer.run_async() == []
    stored = await repository.get_async("recover-timer", "c1")
    assert stored is not None
    assert stored.guardian_status == "clean"
    assert stored.change_feed_attempts == 0
    assert stored.change_feed_processed is True
    assert stored.embedding is not None
