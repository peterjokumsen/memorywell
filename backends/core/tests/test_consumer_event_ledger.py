import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from memorywell_core.persistence import (
    ConsumerEventLedger,
    ConsumerEventPoisonException,
    DocumentContainers,
    EventLeaseHeldException,
    InMemoryDocumentStore,
)


class ManualTimeProvider:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, duration: timedelta) -> None:
        self.now += duration


START = datetime(2026, 12, 23, 8, tzinfo=UTC)


async def test_processed_event_is_skipped_on_duplicate_delivery() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents, ManualTimeProvider(START))
    calls = 0

    async def handler() -> None:
        nonlocal calls
        calls += 1

    first = await ledger.execute_once_async("memory-writer", "evt-1", "memory:m1", handler)
    duplicate = await ledger.execute_once_async("memory-writer", "evt-1", "memory:m1", handler)
    assert first
    assert not duplicate
    assert calls == 1
    stored = await documents.get_async(
        DocumentContainers.CONSUMER_EVENTS_CONTAINER,
        ConsumerEventLedger.document_id("memory-writer", "evt-1"),
        "memory-writer",
    )
    assert stored is not None
    assert stored["status"] == "processed"
    assert stored["businessKey"] == "memory:m1"
    assert stored["attempts"] == 1


async def test_same_event_id_is_independent_per_consumer() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents, ManualTimeProvider(START))
    calls = 0

    async def handler() -> None:
        nonlocal calls
        calls += 1

    await ledger.execute_once_async("memory-writer", "evt-1", "memory:m1", handler)
    await ledger.execute_once_async("guardian-review", "evt-1", "memory:m1", handler)
    assert calls == 2
    assert len(await documents.list_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER)) == 2


async def test_failed_handler_releases_claim_and_retries_with_bounded_attempts() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents, ManualTimeProvider(START), max_attempts=2)
    calls = 0

    async def failing() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("transient")

    with pytest.raises(RuntimeError):
        await ledger.execute_once_async("memory-writer", "evt-fail", "memory:m1", failing)
    pending = await documents.get_async(
        DocumentContainers.CONSUMER_EVENTS_CONTAINER,
        ConsumerEventLedger.document_id("memory-writer", "evt-fail"),
        "memory-writer",
    )
    assert pending is not None
    assert pending["status"] == "pending"
    assert pending["lastErrorType"] == "RuntimeError"
    with pytest.raises(RuntimeError):
        await ledger.execute_once_async("memory-writer", "evt-fail", "memory:m1", failing)
    with pytest.raises(ConsumerEventPoisonException):
        await ledger.execute_once_async("memory-writer", "evt-fail", "memory:m1", failing)
    with pytest.raises(ConsumerEventPoisonException):
        await ledger.execute_once_async("memory-writer", "evt-fail", "memory:m1", failing)
    assert calls == 2
    poisoned = await documents.get_async(
        DocumentContainers.CONSUMER_EVENTS_CONTAINER,
        ConsumerEventLedger.document_id("memory-writer", "evt-fail"),
        "memory-writer",
    )
    assert poisoned is not None
    assert poisoned["status"] == "poisoned"
    assert poisoned["attempts"] == 3


async def test_retry_after_failure_eventually_succeeds() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents, ManualTimeProvider(START))
    calls = 0

    async def handler() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("first")

    with pytest.raises(RuntimeError):
        await ledger.execute_once_async("memory-writer", "evt-retry", "memory:m1", handler)

    async def success() -> None:
        nonlocal calls
        calls += 1

    committed = await ledger.execute_once_async("memory-writer", "evt-retry", "memory:m1", success)
    assert committed
    assert calls == 2


async def test_stale_processing_lease_is_reclaimed_after_expiry() -> None:
    documents = InMemoryDocumentStore()
    time = ManualTimeProvider(START)
    ledger = ConsumerEventLedger(documents, time, timedelta(minutes=1))
    document_id = ConsumerEventLedger.document_id("memory-writer", "evt-stale")
    stale = {
        "id": document_id,
        "consumer": "memory-writer",
        "eventId": "evt-stale",
        "status": "processing",
        "attempts": 1,
        "leaseUntil": (START - timedelta(minutes=1)).isoformat(),
    }
    assert await documents.try_create_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER, stale)
    calls = 0

    async def handler() -> None:
        nonlocal calls
        calls += 1

    executed = await ledger.execute_once_async("memory-writer", "evt-stale", "memory:m1", handler)
    assert executed
    assert calls == 1
    stored = await documents.get_async(
        DocumentContainers.CONSUMER_EVENTS_CONTAINER, document_id, "memory-writer"
    )
    assert stored is not None
    assert stored["status"] == "processed"
    assert stored["attempts"] == 2


async def test_concurrent_delivery_is_rejected_while_lease_is_held() -> None:
    documents = InMemoryDocumentStore()
    ledger = ConsumerEventLedger(documents, ManualTimeProvider(START))
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def first_handler() -> None:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()

    first = asyncio.create_task(
        ledger.execute_once_async("memory-writer", "evt-race", "memory:m1", first_handler)
    )
    await asyncio.wait_for(started.wait(), timeout=5)

    async def second_handler() -> None:
        nonlocal calls
        calls += 1

    with pytest.raises(EventLeaseHeldException):
        await ledger.execute_once_async("memory-writer", "evt-race", "memory:m1", second_handler)
    release.set()
    assert await first
    assert calls == 1


class BasicDocumentStore:
    def __init__(self, inner: InMemoryDocumentStore) -> None:
        self._inner = inner

    @property
    def is_configured(self) -> bool:
        return True

    async def get_async(self, container_name, document_id, partition_key=None):
        return await self._inner.get_async(container_name, document_id, partition_key)

    async def list_async(self, container_name, filters=None):
        return await self._inner.list_async(container_name, filters)

    async def upsert_async(self, container_name, document):
        await self._inner.upsert_async(container_name, document)

    async def delete_async(self, container_name, document_id, partition_key=None):
        await self._inner.delete_async(container_name, document_id, partition_key)


async def test_basic_document_store_fallback_supports_claim_retry_duplicate_and_active_lease() -> (
    None
):
    inner = InMemoryDocumentStore()
    store = BasicDocumentStore(inner)
    time = ManualTimeProvider(START)
    ledger = ConsumerEventLedger(store, time, max_attempts=2)
    calls = 0

    async def fail_first() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("first")

    with pytest.raises(RuntimeError):
        await ledger.execute_once_async("memory-writer", "evt-basic", "memory:m1", fail_first)

    async def success() -> None:
        nonlocal calls
        calls += 1

    assert await ledger.execute_once_async("memory-writer", "evt-basic", "memory:m1", success)
    assert not await ledger.execute_once_async("memory-writer", "evt-basic", "memory:m1", success)
    leased = {
        "id": ConsumerEventLedger.document_id("memory-writer", "evt-leased"),
        "consumer": "memory-writer",
        "eventId": "evt-leased",
        "status": "processing",
        "attempts": 1,
        "leaseUntil": (START + timedelta(minutes=5)).isoformat(),
    }
    await inner.try_create_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER, leased)
    with pytest.raises(EventLeaseHeldException):
        await ledger.execute_once_async("memory-writer", "evt-leased", "memory:m2", success)
    assert calls == 2
