"""Typed default wiring for Core services and adapters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..agents.clients import (
    AzureOpenAiChatCompletionClient,
    AzureOpenAiEmbeddingClient,
)
from ..agents.prompt_context import PromptContextService
from ..agents.rag import RagMemoryRetriever
from ..agents.transcription import AzureOpenAiTranscriptionClient
from ..agents.usage import (
    AiQuotaOptions,
    AiUsageTracker,
    CachingEmbeddingClient,
    TranscriptionResultCache,
)
from ..config import Settings
from ..events.cadence import CadenceEventService, CadencePromptService
from ..events.domain import (
    ConfigurableEventPublisher,
    EventGridEventPublisher,
    NullEventPublisher,
)
from ..invites import InviteClaimRateLimiter, InviteClaimService
from ..media import IMediaBlobStore, MediaStorageService, create_media_blob_store
from ..media_transcription import TranscriptionProcessingService
from ..persistence.documents import (
    CosmosConfiguration,
    CosmosDocumentStore,
    InMemoryDocumentStore,
)
from ..persistence.handlers import (
    AliasRequestedMessageHandler,
    AliasUpdatedMessageHandler,
    GuardianMessageHandler,
    MemoryDigestHandler,
    MemoryWriterHandler,
    OwnerReviewMessageHandler,
)
from ..persistence.memory import (
    CosmosMemoryStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryRepository,
)
from ..persistence.postgres import PostgresMemoryMirror
from ..persistence.processing import (
    DigestService,
    GuardianProcessingService,
    MemoryChangeFeedProcessor,
    MemoryProcessingService,
)


@dataclass
class CoreServices:
    settings: Settings
    quota_options: AiQuotaOptions
    usage_tracker: AiUsageTracker
    chat_client: Any
    embedding_client: Any
    transcription_cache: TranscriptionResultCache
    media_store: IMediaBlobStore
    media_storage: MediaStorageService
    transcription_client: Any
    transcription: TranscriptionProcessingService
    event_publisher: Any
    documents: Any
    memory_store: Any
    mirror: Any
    repository: MemoryRepository
    retriever: RagMemoryRetriever
    prompt_context: PromptContextService
    guardian: GuardianProcessingService
    processor: MemoryProcessingService
    digest: DigestService
    change_feed: MemoryChangeFeedProcessor
    guardian_handler: GuardianMessageHandler
    digest_handler: MemoryDigestHandler
    writer_handler: MemoryWriterHandler
    owner_review_handler: OwnerReviewMessageHandler
    alias_requested_handler: AliasRequestedMessageHandler
    alias_updated_handler: AliasUpdatedMessageHandler
    cadence_events: CadenceEventService
    cadence_prompts: CadencePromptService
    invite_rate_limiter: InviteClaimRateLimiter
    invite_claims: InviteClaimService


def create_core_services(
    settings: Settings | Mapping[str, str | None] | None = None,
) -> CoreServices:
    config = settings if isinstance(settings, Settings) else Settings(settings)
    options = AiQuotaOptions.from_configuration(config)
    tracker = AiUsageTracker(options)
    chat_client = AzureOpenAiChatCompletionClient(config, usage_tracker=tracker)
    embedding_inner = AzureOpenAiEmbeddingClient(config, usage_tracker=tracker)
    model_version = (
        config.get("AZURE_OPENAI_EMBEDDING_MODEL_VERSION")
        or config.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT")
        or "text-embedding-3-small"
    )
    embedding_client = CachingEmbeddingClient(embedding_inner, model_version)
    transcription_cache = TranscriptionResultCache()
    media_store = create_media_blob_store(config)
    media_storage = MediaStorageService(media_store)
    transcription_client = AzureOpenAiTranscriptionClient(config, usage_tracker=tracker)
    event_grid = EventGridEventPublisher(config)
    event_publisher = ConfigurableEventPublisher(
        event_grid,
        NullEventPublisher(),
        ConfigurableEventPublisher.allow_unconfigured_fallback(config),
    )
    documents = (
        CosmosDocumentStore(config)
        if CosmosConfiguration.is_configured(config)
        else InMemoryDocumentStore()
    )
    memory_store = (
        CosmosMemoryStore(config)
        if CosmosConfiguration.is_configured(config)
        else InMemoryMemoryStore()
    )
    mirror = (
        PostgresMemoryMirror(config)
        if (config.get("POSTGRES_CONNECTION_STRING") or "").strip()
        else InMemoryMemoryMirror()
    )
    repository = MemoryRepository(memory_store, mirror)
    retriever = RagMemoryRetriever(repository, embedding_client)
    prompt_context = PromptContextService(retriever)
    guardian = GuardianProcessingService(repository, documents, chat_client, event_publisher)
    processor = MemoryProcessingService(
        repository, chat_client, embedding_client, guardian, event_publisher
    )
    digest = DigestService(repository, documents)
    change_feed = MemoryChangeFeedProcessor(embedding_client, guardian)
    transcription = TranscriptionProcessingService(
        documents, media_store, transcription_client, transcription_cache
    )
    cadence_events = CadenceEventService(documents, event_publisher)
    cadence_prompts = CadencePromptService(documents, retriever, chat_client)
    return CoreServices(
        settings=config,
        quota_options=options,
        usage_tracker=tracker,
        chat_client=chat_client,
        embedding_client=embedding_client,
        transcription_cache=transcription_cache,
        media_store=media_store,
        media_storage=media_storage,
        transcription_client=transcription_client,
        transcription=transcription,
        event_publisher=event_publisher,
        documents=documents,
        memory_store=memory_store,
        mirror=mirror,
        repository=repository,
        retriever=retriever,
        prompt_context=prompt_context,
        guardian=guardian,
        processor=processor,
        digest=digest,
        change_feed=change_feed,
        guardian_handler=GuardianMessageHandler(repository, guardian),
        digest_handler=MemoryDigestHandler(repository, digest),
        writer_handler=MemoryWriterHandler(
            repository, embedding_client, cadence_prompts=cadence_prompts
        ),
        owner_review_handler=OwnerReviewMessageHandler(documents),
        alias_requested_handler=AliasRequestedMessageHandler(repository, guardian),
        alias_updated_handler=AliasUpdatedMessageHandler(documents),
        cadence_events=cadence_events,
        cadence_prompts=cadence_prompts,
        invite_rate_limiter=InviteClaimRateLimiter(),
        invite_claims=InviteClaimService(documents, event_publisher, InviteClaimRateLimiter()),
    )
