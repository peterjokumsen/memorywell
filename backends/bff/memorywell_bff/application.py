"""BFF service assembly for Azure Functions and local/in-memory hosts.

Session/dashboard CRUD services are assembled eagerly (lightweight). AI,
event, media and invite-claim services import and initialize lazily on first
use so worker warm-up and cold-start paths do not pay for unused features.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from memorywell_core.config import Settings
from memorywell_core.invites import InviteClaimRateLimiter
from memorywell_core.security import CorsPolicySettings

from .authorization import BffAuthorizationService
from .crud import BffCrudService
from .http import BffCorsPolicy, BffHandlers
from .instance_owner import BffInstanceOwnerService
from .legacy import BffLegacyMemoryService
from .review import BffReviewService
from .session import BffSessionService

T = TypeVar("T")


class LazyBffService(Generic[T]):
    """Thread-safe, process-lifetime lazy service proxy."""

    def __init__(self, factory: Callable[[], T]) -> None:
        self._factory = factory
        self._instance: T | None = None
        self._lock = threading.Lock()

    def resolve(self) -> T:
        instance = self._instance
        if instance is not None:
            return instance
        with self._lock:
            if self._instance is None:
                self._instance = self._factory()
            return self._instance

    @property
    def is_resolved(self) -> bool:
        return self._instance is not None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.resolve(), name)


@dataclass
class BffApplication:
    handlers: BffHandlers
    store: Any
    crud: BffCrudService
    review: BffReviewService
    session: BffSessionService
    prompt: Any
    prompt_chat: Any
    upload: Any
    media: Any
    legacy: BffLegacyMemoryService
    invite_claims: Any
    event_publisher: Any
    memory_writer: Any


def _event_publisher(config: Settings, provided: Any | None) -> Any:
    if provided is not None:
        return provided
    from memorywell_core.events import (
        ConfigurableEventPublisher,
        EventGridEventPublisher,
        NullEventPublisher,
    )

    return ConfigurableEventPublisher(
        EventGridEventPublisher(config),
        NullEventPublisher(),
        ConfigurableEventPublisher.allow_unconfigured_fallback(config),
    )


def _ai_runtime(
    config: Settings,
    store: Any,
    provided: Mapping[str, Any],
    event_publisher: Any,
) -> dict[str, Any]:
    from memorywell_core.agents import (
        AiQuotaOptions,
        AiUsageTracker,
        AzureOpenAiChatCompletionClient,
        AzureOpenAiEmbeddingClient,
        CachingEmbeddingClient,
        PromptContextService,
        RagMemoryRetriever,
    )
    from memorywell_core.persistence.processing import (
        GuardianProcessingService,
        MemoryProcessingService,
    )

    from .adapters import BffDocumentStore

    tracker = AiUsageTracker(AiQuotaOptions.from_configuration(config))
    chat = provided.get("chat_client") or AzureOpenAiChatCompletionClient(
        config, usage_tracker=tracker
    )
    embedding = provided.get("embedding_client")
    if embedding is None:
        model_version = (
            config.get("AZURE_OPENAI_EMBEDDING_MODEL_VERSION")
            or config.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT")
            or "text-embedding-3-small"
        )
        embedding = CachingEmbeddingClient(
            AzureOpenAiEmbeddingClient(config, usage_tracker=tracker),
            model_version,
        )
    repository = _memory_repository(config, store)
    documents = BffDocumentStore(store)
    retriever = RagMemoryRetriever(repository, embedding)
    prompt_context = PromptContextService(retriever)
    guardian = GuardianProcessingService(repository, documents, chat, event_publisher)
    writer = provided.get("memory_writer") or MemoryProcessingService(
        repository,
        chat,
        embedding,
        guardian,
        event_publisher,
    )
    cadence_prompts = _cadence_prompts(documents, retriever, chat)
    return {
        "chat_client": chat,
        "embedding_client": embedding,
        "prompt_context": prompt_context,
        "memory_writer": writer,
        "cadence_prompts": cadence_prompts,
    }


def _memory_repository(config: Settings, store: Any) -> Any:
    from memorywell_core.persistence.memory import (
        InMemoryMemoryMirror,
        MemoryRepository,
    )

    from .adapters import BffMemoryStore

    if (config.get("POSTGRES_CONNECTION_STRING") or "").strip():
        from memorywell_core.persistence.postgres import PostgresMemoryMirror

        mirror: Any = PostgresMemoryMirror(config)
    else:
        mirror = InMemoryMemoryMirror()
    return MemoryRepository(BffMemoryStore(store), mirror)


def _cadence_prompts(documents: Any, retriever: Any, chat: Any) -> Any:
    from memorywell_core.events import CadencePromptService

    return CadencePromptService(documents, retriever, chat)


def _media_storage(config: Settings, provided_media_store: Any | None) -> Any:
    from memorywell_core.media import MediaStorageService, create_media_blob_store

    return MediaStorageService(provided_media_store or create_media_blob_store(config))


def _prompt_service(
    authorization: BffAuthorizationService, runtime: Callable[[], dict[str, Any]]
) -> Any:
    from .prompt import BffPromptService

    data = runtime()
    return BffPromptService(data["prompt_context"], data["chat_client"], authorization)


def _prompt_chat_service(
    authorization: BffAuthorizationService,
    store: Any,
    runtime: Callable[[], dict[str, Any]],
) -> Any:
    from .prompt_chat import BffPromptChatService

    data = runtime()
    return BffPromptChatService(
        authorization, store, data["cadence_prompts"], data["memory_writer"]
    )


def _upload_service(
    event_publisher: Any,
    authorization: BffAuthorizationService,
    media_storage: Any,
    store: Any,
) -> Any:
    from .upload import BffUploadService

    return BffUploadService(event_publisher, authorization, media_storage, store)


def _media_service(store: Any, authorization: BffAuthorizationService, media_storage: Any) -> Any:
    from .media import BffMediaService

    return BffMediaService(store, authorization, media_storage)


def _invite_claims_service(
    store: Any,
    event_publisher: Any,
    now: Any,
) -> Any:
    from memorywell_core.invites import InviteClaimService

    from .adapters import BffDocumentStore

    return InviteClaimService(
        BffDocumentStore(store),
        event_publisher,
        InviteClaimRateLimiter(),
        None,
        now or None,
    )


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
        from .adapters import create_bff_store

        store = create_bff_store(config, config.get("BFF_USE_IN_MEMORY_STORE"))
    provided = {
        "chat_client": chat_client,
        "embedding_client": embedding_client,
        "memory_writer": memory_writer,
    }
    authorization = BffAuthorizationService(store)
    owners = BffInstanceOwnerService(store)
    event_publisher_service = LazyBffService(lambda: _event_publisher(config, event_publisher))
    ai_runtime = LazyBffService(
        lambda: _ai_runtime(config, store, provided, event_publisher_service)
    )
    memory_writer_service = LazyBffService(
        lambda: provided["memory_writer"] or ai_runtime.resolve()["memory_writer"]
    )
    crud = BffCrudService(store, authorization, memory_writer_service, owners)
    review = BffReviewService(store, authorization)
    session = BffSessionService(authorization, owners, store)
    prompt = LazyBffService(lambda: _prompt_service(authorization, ai_runtime.resolve))
    prompt_chat = LazyBffService(
        lambda: _prompt_chat_service(authorization, store, ai_runtime.resolve)
    )
    media_storage = LazyBffService(lambda: _media_storage(config, media_store))
    upload = LazyBffService(
        lambda: _upload_service(event_publisher_service, authorization, media_storage, store)
    )
    media = LazyBffService(lambda: _media_service(store, authorization, media_storage))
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
    invite_claims = LazyBffService(
        lambda: _invite_claims_service(store, event_publisher_service, now)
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
        event_publisher=event_publisher_service,
        memory_writer=memory_writer_service,
    )
