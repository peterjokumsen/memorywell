"""Worker host service assembly over shared Core services."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from memorywell_core.config import Settings
from memorywell_core.persistence import ConsumerEventLedger
from memorywell_core.services import CoreServices, create_core_services

from .functions import (
    CosmosChangeFeedFunction,
    QueueAliasRequestedFunction,
    QueueAliasUpdatedFunction,
    QueueCadenceFunction,
    QueueGuardianReviewFunction,
    QueueMemoryDigestFunction,
    QueueMemoryWriterFunction,
    QueueOwnerReviewFunction,
    QueueTranscriptionFunction,
    TimerCadenceFunction,
)


@dataclass
class WorkerApplication:
    core: CoreServices
    ledger: ConsumerEventLedger
    cosmos_changefeed: CosmosChangeFeedFunction
    timer_cadence: TimerCadenceFunction
    queue_cadence: QueueCadenceFunction
    queue_transcription: QueueTranscriptionFunction
    queue_memory_writer: QueueMemoryWriterFunction
    queue_memory_digest: QueueMemoryDigestFunction
    queue_guardian_review: QueueGuardianReviewFunction
    queue_owner_review: QueueOwnerReviewFunction
    queue_alias_requested: QueueAliasRequestedFunction
    queue_alias_updated: QueueAliasUpdatedFunction


def create_worker_application(
    settings: Settings | Mapping[str, str | None] | None = None,
    *,
    core: CoreServices | None = None,
    logger: Any = None,
) -> WorkerApplication:
    config = settings if isinstance(settings, Settings) else Settings(settings)
    services = core or create_core_services(config)
    ledger = ConsumerEventLedger(services.documents, logger=logger)
    return WorkerApplication(
        core=services,
        ledger=ledger,
        cosmos_changefeed=CosmosChangeFeedFunction(services.change_feed, logger),
        timer_cadence=TimerCadenceFunction(
            services.cadence_events, logger, change_feed=services.change_feed
        ),
        queue_cadence=QueueCadenceFunction(services.cadence_prompts, ledger, logger),
        queue_transcription=QueueTranscriptionFunction(services.transcription, ledger, logger),
        queue_memory_writer=QueueMemoryWriterFunction(services.writer_handler, ledger, logger),
        queue_memory_digest=QueueMemoryDigestFunction(services.digest_handler, ledger, logger),
        queue_guardian_review=QueueGuardianReviewFunction(
            services.guardian_handler, ledger, logger
        ),
        queue_owner_review=QueueOwnerReviewFunction(services.owner_review_handler, ledger, logger),
        queue_alias_requested=QueueAliasRequestedFunction(
            services.alias_requested_handler, ledger, logger
        ),
        queue_alias_updated=QueueAliasUpdatedFunction(
            services.alias_updated_handler, ledger, logger
        ),
    )
