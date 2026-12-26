"""Durable at-least-once consumer claim ledger for Storage Queue consumers."""

from __future__ import annotations

import copy
import logging
import threading
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from ..errors import InvalidOperationError
from ..time_util import iso, parse_iso, utc_now
from .documents import DocumentContainers, IConditionalDocumentStore
from .uuid5 import Uuid5

_Process = Callable[[], Awaitable[None]]


class EventLeaseHeldException(InvalidOperationError):
    def __init__(self, consumer: str, event_id: str) -> None:
        super().__init__(f"Event {event_id} is already being processed by consumer {consumer}.")
        self.consumer = consumer
        self.event_id = event_id


class ConsumerEventPoisonException(InvalidOperationError):
    def __init__(self, consumer: str, event_id: str, attempts: int) -> None:
        super().__init__(
            f"Event {event_id} exceeded {attempts} processing attempts for consumer {consumer}."
        )
        self.consumer = consumer
        self.event_id = event_id
        self.attempts = attempts


class ConsumerEventLedger:
    DEFAULT_MAX_ATTEMPTS = 5
    DEFAULT_LEASE_DURATION = timedelta(minutes=10)
    RETENTION_DAYS = 30

    def __init__(
        self,
        documents: Any,
        time_provider: Callable[[], datetime] | None = None,
        lease_duration: timedelta | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        logger: logging.Logger | None = None,
    ) -> None:
        self._documents = documents
        self._time_provider = time_provider or utc_now
        self._lease_duration = lease_duration or self.DEFAULT_LEASE_DURATION
        self._max_attempts = max_attempts
        self._logger = logger
        self._fallback_gate = threading.Lock()

    @staticmethod
    def document_id(consumer: str, event_id: str) -> str:
        return str(Uuid5.create(f"consumer-event|{consumer}|{event_id}"))

    async def execute_once_async(
        self,
        consumer: str,
        event_id: str,
        business_key: str | None,
        handler: _Process,
    ) -> bool:
        if not consumer or not consumer.strip() or not event_id or not event_id.strip():
            raise InvalidOperationError("Consumer and event id are required for durable claims.")
        if isinstance(self._documents, IConditionalDocumentStore):
            return await self._execute_conditional(
                self._documents, consumer, event_id, business_key, handler
            )
        return await self._execute_fallback(consumer, event_id, business_key, handler)

    async def _execute_conditional(
        self,
        store: Any,
        consumer: str,
        event_id: str,
        business_key: str | None,
        handler: _Process,
    ) -> bool:
        document_id = self.document_id(consumer, event_id)
        existing = await store.get_async(
            DocumentContainers.CONSUMER_EVENTS_CONTAINER, document_id, consumer
        )
        if existing is not None:
            return await self._continue_existing(
                store, existing, consumer, event_id, business_key, handler
            )
        created = self._new_record(
            document_id, consumer, event_id, business_key, self._time_provider()
        )
        created_flag = await store.try_create_async(
            DocumentContainers.CONSUMER_EVENTS_CONTAINER, created
        )
        if created_flag:
            return await self._run_claimed(store, created, consumer, event_id, handler)
        existing = await store.get_async(
            DocumentContainers.CONSUMER_EVENTS_CONTAINER, document_id, consumer
        )
        if existing is None:
            raise EventLeaseHeldException(consumer, event_id)
        return await self._continue_existing(
            store, existing, consumer, event_id, business_key, handler
        )

    async def _continue_existing(
        self,
        store: Any,
        existing: dict[str, Any],
        consumer: str,
        event_id: str,
        business_key: str | None,
        handler: _Process,
    ) -> bool:
        observed = existing
        while True:
            status = observed.get("status")
            if status == "processed":
                return False
            if status == "poisoned":
                raise ConsumerEventPoisonException(consumer, event_id, self._attempts(observed))
            now = self._time_provider()
            lease_until = parse_iso(
                observed.get("leaseUntil") if isinstance(observed.get("leaseUntil"), str) else None
            )
            if lease_until is not None and lease_until > now:
                raise EventLeaseHeldException(consumer, event_id)
            attempts = self._attempts(observed) + 1
            if attempts > self._max_attempts:
                await self._mark_poisoned(store, observed, attempts, now)
                raise ConsumerEventPoisonException(consumer, event_id, attempts)
            claim = self._build_claim(observed, business_key, attempts, now)
            if await self._try_replace(store, observed, claim):
                return await self._run_claimed(store, claim, consumer, event_id, handler)
            observed = await self._reload(store, observed, consumer, event_id)

    async def _reload(
        self,
        store: Any,
        observed: dict[str, Any],
        consumer: str,
        event_id: str,
    ) -> dict[str, Any]:
        document_id = observed.get("id") or self.document_id(consumer, event_id)
        reloaded = await store.get_async(
            DocumentContainers.CONSUMER_EVENTS_CONTAINER, document_id, consumer
        )
        if reloaded is None:
            raise EventLeaseHeldException(consumer, event_id)
        return reloaded

    def _build_claim(
        self,
        observed: dict[str, Any],
        business_key: str | None,
        attempts: int,
        now: datetime,
    ) -> dict[str, Any]:
        claim = copy.deepcopy(observed)
        claim["status"] = "processing"
        claim["attempts"] = attempts
        claim["leaseUntil"] = iso(now + self._lease_duration)
        claim["updatedAt"] = iso(now)
        if business_key and business_key.strip():
            claim["businessKey"] = business_key
        return claim

    async def _mark_poisoned(
        self,
        store: Any,
        observed: dict[str, Any],
        attempts: int,
        now: datetime,
    ) -> None:
        poisoned = copy.deepcopy(observed)
        poisoned["status"] = "poisoned"
        poisoned["attempts"] = attempts
        poisoned["leaseUntil"] = None
        poisoned["updatedAt"] = iso(now)
        etag = observed.get("_etag") if isinstance(observed.get("_etag"), str) else ""
        await store.try_replace_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER, poisoned, etag)

    async def _run_claimed(
        self,
        store: Any,
        record: dict[str, Any],
        consumer: str,
        event_id: str,
        handler: _Process,
    ) -> bool:
        try:
            await handler()
        except Exception as error:
            await self._mark_pending(store, record, error)
            raise
        now = self._time_provider()
        processed = copy.deepcopy(record)
        processed["status"] = "processed"
        processed["leaseUntil"] = None
        processed["completedAt"] = iso(now)
        processed["updatedAt"] = iso(now)
        if await self._try_replace(store, record, processed):
            return True
        latest = await store.get_async(
            DocumentContainers.CONSUMER_EVENTS_CONTAINER,
            record.get("id") or "",
            record.get("consumer") if isinstance(record.get("consumer"), str) else None,
        )
        if latest is not None and latest.get("status") == "processed":
            return False
        raise EventLeaseHeldException(consumer, event_id)

    async def _mark_pending(
        self,
        store: Any,
        record: dict[str, Any],
        error: Exception,
    ) -> None:
        pending = copy.deepcopy(record)
        pending["status"] = "pending"
        pending["leaseUntil"] = None
        pending["lastErrorType"] = type(error).__name__
        pending["updatedAt"] = iso(self._time_provider())
        try:
            await self._try_replace(store, record, pending)
        except Exception as update_error:
            if self._logger is not None:
                self._logger.warning(
                    "Could not release consumer claim for %s event %s: %s",
                    record.get("consumer"),
                    record.get("eventId"),
                    update_error,
                )

    @staticmethod
    async def _try_replace(
        store: Any,
        observed: dict[str, Any],
        replacement: dict[str, Any],
    ) -> bool:
        etag = observed.get("_etag") if isinstance(observed.get("_etag"), str) else ""
        if not etag:
            return False
        return bool(
            await store.try_replace_async(
                DocumentContainers.CONSUMER_EVENTS_CONTAINER, replacement, etag
            )
        )

    def _new_record(
        self,
        document_id: str,
        consumer: str,
        event_id: str,
        business_key: str | None,
        now: datetime,
    ) -> dict[str, Any]:
        return {
            "id": document_id,
            "consumer": consumer,
            "eventId": event_id,
            "businessKey": business_key,
            "status": "processing",
            "attempts": 1,
            "leaseUntil": iso(now + self._lease_duration),
            "createdAt": iso(now),
            "updatedAt": iso(now),
            "retentionUntil": iso(now + timedelta(days=self.RETENTION_DAYS)),
        }

    async def _execute_fallback(
        self,
        consumer: str,
        event_id: str,
        business_key: str | None,
        handler: _Process,
    ) -> bool:
        document_id = self.document_id(consumer, event_id)
        now = self._time_provider()
        existing = await self._documents.get_async(
            DocumentContainers.CONSUMER_EVENTS_CONTAINER, document_id, consumer
        )
        if existing is not None and existing.get("status") == "processed":
            return False
        if existing is not None:
            lease_until = parse_iso(
                existing.get("leaseUntil") if isinstance(existing.get("leaseUntil"), str) else None
            )
            if lease_until is not None and lease_until > now:
                raise EventLeaseHeldException(consumer, event_id)
        attempts = (self._attempts(existing) if existing is not None else 0) + 1
        if attempts > self._max_attempts:
            raise ConsumerEventPoisonException(consumer, event_id, attempts)
        record = self._new_record(document_id, consumer, event_id, business_key, now)
        record["attempts"] = attempts
        await self._documents.upsert_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER, record)
        try:
            await handler()
        except Exception as error:
            await self._release_fallback(record, error)
            raise
        record["status"] = "processed"
        record["leaseUntil"] = None
        completed = iso(self._time_provider())
        record["completedAt"] = completed
        record["updatedAt"] = completed
        await self._documents.upsert_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER, record)
        return True

    async def _release_fallback(self, record: dict[str, Any], error: Exception) -> None:
        record["status"] = "pending"
        record["leaseUntil"] = None
        record["lastErrorType"] = type(error).__name__
        record["updatedAt"] = iso(self._time_provider())
        await self._documents.upsert_async(DocumentContainers.CONSUMER_EVENTS_CONTAINER, record)

    @staticmethod
    def _attempts(record: Mapping[str, Any] | None) -> int:
        if not isinstance(record, Mapping):
            return 0
        value = record.get("attempts")
        return value if isinstance(value, int) and not isinstance(value, bool) else 0
