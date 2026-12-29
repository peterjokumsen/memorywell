"""BFF service assembly for Azure Functions and local/in-memory hosts."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from memorywell_core.config import Settings
from memorywell_core.invites import InviteClaimRateLimiter
from memorywell_core.security import CorsPolicySettings

from .auth import BffAuthentication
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
    upload: Any
    media: Any
    legacy: BffLegacyMemoryService
    invite_claims: Any
    memory_writer: Any
    authentication: BffAuthentication
    integrations: Any
    contributor: Any
    mcp: Any


def _mcp_adapter(contributor: Any, config: Settings) -> Any:
    from .mcp import McpAdapter

    return McpAdapter(contributor, config)


def _contributor_service(
    store: Any,
    authorization: BffAuthorizationService,
    memory_writer: Any,
    upload: Any,
    media: Any,
    crud: Any,
    config: Settings,
) -> Any:
    from memorywell_core.integrations import configured_contributor_scopes

    from .contributor_api import ContributorApiService

    return ContributorApiService(
        store,
        authorization,
        memory_writer,
        upload,
        media,
        crud,
        allowed_scopes=configured_contributor_scopes(config),
    )


def _memory_repository(store: Any) -> Any:
    from memorywell_core.persistence.memory import MemoryRepository

    from .adapters import BffMemoryStore

    return MemoryRepository(BffMemoryStore(store))


def _memory_writer(store: Any, provided: Any | None) -> Any:
    if provided is not None:
        return provided

    from memorywell_core.domain import MemoryWriteService

    from .adapters import BffDocumentStore

    return MemoryWriteService(_memory_repository(store), BffDocumentStore(store))


def _media_storage(config: Settings, provided_media_store: Any | None) -> Any:
    from memorywell_core.media import MediaStorageService, create_media_blob_store

    return MediaStorageService(provided_media_store or create_media_blob_store(config))


def _upload_service(
    authorization: BffAuthorizationService,
    media_storage: Any,
    store: Any,
) -> Any:
    from .upload import BffUploadService

    return BffUploadService(authorization, media_storage, store)


def _media_service(store: Any, authorization: BffAuthorizationService, media_storage: Any) -> Any:
    from .media import BffMediaService

    return BffMediaService(store, authorization, media_storage)


def _invite_claims_service(store: Any, now: Any) -> Any:
    from memorywell_core.invites import InviteClaimService

    from .adapters import BffDocumentStore

    return InviteClaimService(
        BffDocumentStore(store),
        InviteClaimRateLimiter(),
        None,
        now or None,
    )


def create_bff_application(
    settings: Settings | Mapping[str, str | None] | None = None,
    *,
    store: Any | None = None,
    memory_writer: Any | None = None,
    media_store: Any | None = None,
    now: Any | None = None,
    authentication: Any | None = None,
) -> BffApplication:
    config = settings if isinstance(settings, Settings) else Settings(settings)
    if store is None:
        from .adapters import create_bff_store

        store = create_bff_store(config, config.get("BFF_USE_IN_MEMORY_STORE"))
    authorization = BffAuthorizationService(store)
    owners = BffInstanceOwnerService(store)
    memory_writer_service = LazyBffService(lambda: _memory_writer(store, memory_writer))
    crud = BffCrudService(store, authorization, memory_writer_service, owners)
    review = BffReviewService(store, authorization)
    session = BffSessionService(authorization, owners, store)
    media_storage = LazyBffService(lambda: _media_storage(config, media_store))
    upload = LazyBffService(lambda: _upload_service(authorization, media_storage, store))
    media = LazyBffService(lambda: _media_service(store, authorization, media_storage))
    contributor = LazyBffService(
        lambda: _contributor_service(
            store,
            authorization,
            memory_writer_service,
            upload,
            media,
            crud,
            config,
        )
    )
    mcp = LazyBffService(lambda: _mcp_adapter(contributor, config))
    legacy = BffLegacyMemoryService(crud)
    resolved_authentication: BffAuthentication = (
        authentication
        if isinstance(authentication, BffAuthentication)
        else BffAuthentication.from_settings(config)
    )
    from .integrations import BffIntegrationService

    integrations = BffIntegrationService(store, authorization, settings=config)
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
    invite_claims = LazyBffService(lambda: _invite_claims_service(store, now))
    handlers = BffHandlers(
        crud=crud,
        review=review,
        cors=cors,
        invite_claims=invite_claims,
        session=session,
        uploads=upload,
        media=media,
        legacy=legacy,
        store=store,
        authentication=resolved_authentication,
        integrations=integrations,
        contributor=contributor,
        mcp=mcp,
        settings=config,
    )
    return BffApplication(
        handlers=handlers,
        store=store,
        crud=crud,
        review=review,
        session=session,
        upload=upload,
        media=media,
        legacy=legacy,
        invite_claims=invite_claims,
        memory_writer=memory_writer_service,
        authentication=resolved_authentication,
        integrations=integrations,
        contributor=contributor,
        mcp=mcp,
    )
