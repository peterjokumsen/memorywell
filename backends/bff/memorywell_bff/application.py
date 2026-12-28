"""BFF service assembly for Azure Functions and local/in-memory hosts."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from memorywell_core.agents import (
    AiQuotaOptions,
    AiUsageTracker,
    AzureOpenAiChatCompletionClient,
    AzureOpenAiEmbeddingClient,
    CachingEmbeddingClient,
    PromptContextService,
    RagMemoryRetriever,
)
from memorywell_core.config import Settings
from memorywell_core.events import (
    CadencePromptService,
    ConfigurableEventPublisher,
    EventGridEventPublisher,
    NullEventPublisher,
)
from memorywell_core.invites import InviteClaimRateLimiter, InviteClaimService
from memorywell_core.media import MediaStorageService, create_media_blob_store
from memorywell_core.persistence import (
    GuardianProcessingService,
    InMemoryMemoryMirror,
    MemoryProcessingService,
    MemoryRepository,
    PostgresMemoryMirror,
)
from memorywell_core.security import CorsPolicySettings

from .adapters import BffDocumentStore, BffMemoryStore, create_bff_store
from .authorization import BffAuthorizationService
from .crud import BffCrudService
from .http import BffCorsPolicy, BffHandlers
from .instance_owner import BffInstanceOwnerService
from .legacy import BffLegacyMemoryService
from .media import BffMediaService
from .prompt import BffPromptService
from .prompt_chat import BffPromptChatService
from .review import BffReviewService
from .session import BffSessionService
from .upload import BffUploadService


@dataclass
class BffApplication:
    handlers: BffHandlers
    store: Any
    crud: BffCrudService
    review: BffReviewService
    session: BffSessionService
    prompt: BffPromptService
    prompt_chat: BffPromptChatService
    upload: BffUploadService
    media: BffMediaService
    legacy: BffLegacyMemoryService
    invite_claims: InviteClaimService
    event_publisher: Any
    memory_writer: Any


def _resolve_embedding_client(
    config: Settings,
    tracker: AiUsageTracker,
    embedding_client: Any | None,
) -> Any:
    if embedding_client is not None:
        return embedding_client
    embedding_inner = AzureOpenAiEmbeddingClient(config, usage_tracker=tracker)
    model_version = (
        config.get("AZURE_OPENAI_EMBEDDING_MODEL_VERSION")
        or config.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT")
        or "text-embedding-3-small"
    )
    return CachingEmbeddingClient(embedding_inner, model_version)


def create_bff_application(
    settings: Settings | Mapping[str, str | None] | None = None,
    *,
    store: Any | None = None,
    event_publisher: Any | None = None,
    chat_client: Any | None = None,
    embedding_client: Any | None = None,
    memory_writer: Any | None = None,
    media_store: Any | None = None,
    now: Any | None = None,
) -> BffApplication:
    config = settings if isinstance(settings, Settings) else Settings(settings)
    if store is None:
        in_memory_flag = config.get("BFF_USE_IN_MEMORY_STORE")
        store = create_bff_store(config, in_memory_flag)
    options = AiQuotaOptions.from_configuration(config)
    tracker = AiUsageTracker(options)
    resolved_chat = chat_client or AzureOpenAiChatCompletionClient(config, usage_tracker=tracker)
    resolved_embedding = _resolve_embedding_client(config, tracker, embedding_client)
    if event_publisher is None:
        event_grid = EventGridEventPublisher(config)
        event_publisher = ConfigurableEventPublisher(
            event_grid,
            NullEventPublisher(),
            ConfigurableEventPublisher.allow_unconfigured_fallback(config),
        )
    documents = BffDocumentStore(store)
    mirror = (
        PostgresMemoryMirror(config)
        if (config.get("POSTGRES_CONNECTION_STRING") or "").strip()
        else InMemoryMemoryMirror()
    )
    repository = MemoryRepository(BffMemoryStore(store), mirror)
    retriever = RagMemoryRetriever(repository, resolved_embedding)
    prompt_context = PromptContextService(retriever)
    guardian = GuardianProcessingService(repository, documents, resolved_chat, event_publisher)
    writer = memory_writer or MemoryProcessingService(
        repository,
        resolved_chat,
        resolved_embedding,
        guardian,
        event_publisher,
    )
    authorization = BffAuthorizationService(store)
    owners = BffInstanceOwnerService(store)
    crud = BffCrudService(store, authorization, writer, owners)
    review = BffReviewService(store, authorization)
    session = BffSessionService(authorization, owners, store)
    prompt = BffPromptService(prompt_context, resolved_chat, authorization)
    resolved_media_store = media_store or create_media_blob_store(config)
    media_storage = MediaStorageService(resolved_media_store)
    cadence_prompts = CadencePromptService(documents, retriever, resolved_chat)
    prompt_chat = BffPromptChatService(authorization, store, cadence_prompts, writer)
    upload = BffUploadService(event_publisher, authorization, media_storage, store)
    media = BffMediaService(store, authorization, media_storage)
    legacy = BffLegacyMemoryService(crud)
    environment = (
        config.get("AZURE_FUNCTIONS_ENVIRONMENT")
        or os.environ.get("AZURE_FUNCTIONS_ENVIRONMENT")
        or ""
    )
    cors = BffCorsPolicy(
        CorsPolicySettings.from_configuration(
            config, is_development=environment.strip().lower() == "development"
        )
    )
    invite_rate_limiter = InviteClaimRateLimiter()
    invite_claims = InviteClaimService(
        documents,
        event_publisher,
        invite_rate_limiter,
        None,
        now or None,
    )
    handlers = BffHandlers(
        crud=crud,
        review=review,
        cors=cors,
        invite_claims=invite_claims,
        session=session,
        prompts=prompt,
        prompt_chat=prompt_chat,
        uploads=upload,
        media=media,
        legacy=legacy,
        store=store,
    )
    return BffApplication(
        handlers=handlers,
        store=store,
        crud=crud,
        review=review,
        session=session,
        prompt=prompt,
        prompt_chat=prompt_chat,
        upload=upload,
        media=media,
        legacy=legacy,
        invite_claims=invite_claims,
        event_publisher=event_publisher,
        memory_writer=writer,
    )
