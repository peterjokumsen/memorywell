"""Queue, timer and Cosmos change-feed worker function handlers."""

from __future__ import annotations

import logging
from typing import Any

from memorywell_core.events import EventGridEnvelope
from memorywell_core.json_util import read_string
from memorywell_core.persistence import ConsumerEventLedger

from .queue import StorageQueueConsumer

_MEMORY_RECORDED_EVENT = "memory.recorded"


class QueueCadenceFunction:
    QUEUE_NAME = "cadence"
    EXPECTED_EVENT_TYPE = "checkin.due"
    CONSUMER_NAME = "cadence"

    def __init__(
        self, cadence: Any, ledger: ConsumerEventLedger, logger: logging.Logger | None = None
    ) -> None:
        self._cadence = cadence
        self._ledger = ledger
        self._logger = logger

    async def run_async(self, message: str) -> int:
        async def handle(envelope: EventGridEnvelope) -> None:
            await self._cadence.handle_async(envelope.data)

        return await StorageQueueConsumer.process_async(
            message,
            self.EXPECTED_EVENT_TYPE,
            self.CONSUMER_NAME,
            self._ledger,
            self._logger,
            handle,
        )


class QueueTranscriptionFunction:
    QUEUE_NAME = "transcription"
    EXPECTED_EVENT_TYPE = "voice.received"
    CONSUMER_NAME = "transcription"

    def __init__(
        self,
        transcription_service: Any,
        ledger: ConsumerEventLedger,
        logger: logging.Logger | None = None,
    ) -> None:
        self._transcription = transcription_service
        self._ledger = ledger
        self._logger = logger

    async def run_async(self, message: str) -> int:
        async def handle(envelope: EventGridEnvelope) -> None:
            record = await self._transcription.process_async(envelope.data)
            if self._logger is not None:
                self._logger.info(
                    "transcription event processed: event_id=%s memory_id=%s status=%s",
                    envelope.id,
                    read_string(record, "memoryId") if isinstance(record, dict) else None,
                    read_string(record, "status") if isinstance(record, dict) else None,
                )

        return await StorageQueueConsumer.process_async(
            message,
            self.EXPECTED_EVENT_TYPE,
            self.CONSUMER_NAME,
            self._ledger,
            self._logger,
            handle,
        )


class _PayloadQueueFunction:
    QUEUE_NAME = ""
    EXPECTED_EVENT_TYPE = ""
    CONSUMER_NAME = ""

    def __init__(
        self, handler: Any, ledger: ConsumerEventLedger, logger: logging.Logger | None = None
    ) -> None:
        self._handler = handler
        self._ledger = ledger
        self._logger = logger

    async def run_async(self, message: str) -> int:
        async def handle(envelope: EventGridEnvelope) -> None:
            await self._handler.handle_async(envelope.flattened_payload_json)

        return await StorageQueueConsumer.process_async(
            message,
            self.EXPECTED_EVENT_TYPE,
            self.CONSUMER_NAME,
            self._ledger,
            self._logger,
            handle,
        )


class QueueMemoryWriterFunction(_PayloadQueueFunction):
    QUEUE_NAME = "memory-writer"
    EXPECTED_EVENT_TYPE = _MEMORY_RECORDED_EVENT
    CONSUMER_NAME = "memory-writer"


class QueueMemoryDigestFunction(_PayloadQueueFunction):
    QUEUE_NAME = "memory-digest"
    EXPECTED_EVENT_TYPE = _MEMORY_RECORDED_EVENT
    CONSUMER_NAME = "memory-digest"


class QueueGuardianReviewFunction(_PayloadQueueFunction):
    QUEUE_NAME = "guardian-review"
    EXPECTED_EVENT_TYPE = _MEMORY_RECORDED_EVENT
    CONSUMER_NAME = "guardian-review"


class QueueOwnerReviewFunction(_PayloadQueueFunction):
    QUEUE_NAME = "owner-review"
    EXPECTED_EVENT_TYPE = "memory.flagged"
    CONSUMER_NAME = "owner-review"


class QueueAliasRequestedFunction(_PayloadQueueFunction):
    QUEUE_NAME = "alias-requested"
    EXPECTED_EVENT_TYPE = "alias.requested"
    CONSUMER_NAME = "alias-requested"


class QueueAliasUpdatedFunction(_PayloadQueueFunction):
    QUEUE_NAME = "alias-updated"
    EXPECTED_EVENT_TYPE = "alias.updated"
    CONSUMER_NAME = "alias-updated"


class TimerCadenceFunction:
    FILE_NAME = "timer_cadence"

    def __init__(
        self,
        cadence_events: Any,
        logger: logging.Logger | None = None,
        change_feed: Any | None = None,
    ) -> None:
        self._cadence_events = cadence_events
        self._logger = logger
        self._change_feed = change_feed

    async def run_async(self, is_past_due: bool = False, now: Any = None) -> list[Any]:
        emitted = await self._cadence_events.emit_due_async(now)
        if self._logger is not None:
            self._logger.info(
                "cadence sweep tick: past_due=%s emitted=%d",
                is_past_due,
                len(emitted),
            )
        if self._change_feed is not None:
            recovered = await self._change_feed.recover_exhausted_async()
            if self._logger is not None:
                self._logger.info("deferred memory recovery recovered=%d", recovered)
        return emitted


class CosmosChangeFeedFunction:
    FILE_NAME = "cosmos_changefeed"

    def __init__(self, processor: Any, logger: logging.Logger | None = None) -> None:
        self._processor = processor
        self._logger = logger

    async def run_async(self, documents: list[dict[str, Any]]) -> int:
        if not documents:
            return 0
        processed = await self._processor.process_async(documents)
        if self._logger is not None:
            self._logger.info(
                "change feed processed %d of %d memory documents",
                processed,
                len(documents),
            )
        return processed
