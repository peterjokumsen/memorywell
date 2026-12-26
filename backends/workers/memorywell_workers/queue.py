"""Shared Storage Queue envelope adaptation and durable consumer execution."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from memorywell_core.events import EventGridEnvelope, EventGridEnvelopeAdapter
from memorywell_core.persistence import ConsumerEventLedger

Handler = Callable[[EventGridEnvelope], Awaitable[None]]


class StorageQueueConsumer:
    @staticmethod
    async def process_async(
        message_body: str,
        expected_event_type: str,
        consumer: str,
        ledger: ConsumerEventLedger,
        logger: logging.Logger | None,
        handle: Handler,
    ) -> int:
        envelopes = EventGridEnvelopeAdapter.adapt_message(message_body, expected_event_type)
        processed = 0
        for envelope in envelopes:
            business_key = EventGridEnvelopeAdapter.business_key(consumer, envelope)
            executed = await ledger.execute_once_async(
                consumer,
                envelope.id,
                business_key,
                lambda envelope=envelope: handle(envelope),
            )
            if executed:
                processed += 1
            if logger is not None:
                logger.info(
                    "Queue consumer %s %s event %s",
                    consumer,
                    "processed" if executed else "skipped duplicate",
                    envelope.id,
                )
        return processed
