"""Domain event types and publishers."""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from azure.eventgrid import EventGridEvent, EventGridPublisherClient
from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

from ..config import Settings
from ..errors import InvalidOperationError
from ..time_util import utc_now


@dataclass
class DomainEvent:
    event_type: str
    subject: str
    data: Mapping[str, Any] = field(default_factory=dict)
    id: str | None = None
    time: datetime | None = None

    def resolve_id(self) -> str:
        return self.id if self.id is not None else str(uuid.uuid4())

    def resolve_time(self) -> datetime:
        return self.time if self.time is not None else utc_now()


class IEventPublisher(Protocol):
    async def publish_async(self, domain_event: DomainEvent) -> None: ...


class NullEventPublisher:
    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger

    async def publish_async(self, domain_event: DomainEvent) -> None:
        await asyncio.sleep(0)
        if self._logger is not None:
            self._logger.warning(
                "Event Grid publisher is not configured; dropping domain event type=%s subject=%s",
                domain_event.event_type,
                domain_event.subject,
            )


class RecordingEventPublisher:
    def __init__(self) -> None:
        self._gate = threading.Lock()
        self._events: list[DomainEvent] = []

    @property
    def events(self) -> list[DomainEvent]:
        with self._gate:
            return list(self._events)

    async def publish_async(self, domain_event: DomainEvent) -> None:
        await asyncio.sleep(0)
        with self._gate:
            self._events.append(domain_event)


class EventGridEventPublisher:
    DATA_VERSION = "1.0"
    ACTIVE_EVENT_TYPES = frozenset(
        {
            "checkin.due",
            "voice.received",
            "memory.recorded",
            "memory.flagged",
            "alias.requested",
            "alias.updated",
            "invite.claimed",
        }
    )

    def __init__(
        self,
        settings: Settings | Mapping[str, str | None] | None,
        client: EventGridPublisherClient | None = None,
    ) -> None:
        if client is not None:
            self._client = client
            return
        endpoint = self.endpoint(settings)
        self._client = (
            EventGridPublisherClient(endpoint, self.create_credential(settings))
            if endpoint is not None and endpoint.strip()
            else None
        )

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    @staticmethod
    def endpoint(settings: Settings | Mapping[str, str | None] | None) -> str | None:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        return config.first_non_empty(
            "EVENT_GRID_DOMAIN_ENDPOINT",
            "EventGridDomainEndpoint",
            "EventGrid:domainEndpoint",
        )

    @staticmethod
    def create_credential(
        settings: Settings | Mapping[str, str | None] | None,
    ) -> Any:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        client_id = config.first_non_empty(
            "EVENT_GRID_CLIENT_ID",
            "EventGrid:clientId",
            "AZURE_CLIENT_ID",
        )
        return (
            ManagedIdentityCredential(client_id=client_id)
            if client_id is not None and client_id.strip()
            else DefaultAzureCredential()
        )

    @staticmethod
    def topic_name(event_type: str) -> str:
        return event_type.replace(".", "-")

    @staticmethod
    def to_event_grid_event(domain_event: DomainEvent) -> EventGridEvent:
        if domain_event.event_type not in EventGridEventPublisher.ACTIVE_EVENT_TYPES:
            raise InvalidOperationError(
                f"Event type '{domain_event.event_type}' has no provisioned "
                "Event Grid domain topic."
            )
        data = dict(domain_event.data)
        return EventGridEvent(
            subject=domain_event.subject,
            event_type=domain_event.event_type,
            data=data,
            data_version=EventGridEventPublisher.DATA_VERSION,
            id=domain_event.resolve_id(),
            topic=EventGridEventPublisher.topic_name(domain_event.event_type),
            event_time=domain_event.resolve_time(),
        )

    async def publish_async(self, domain_event: DomainEvent) -> None:
        if self._client is None:
            raise InvalidOperationError("Event Grid publisher is not configured.")
        event = self.to_event_grid_event(domain_event)
        await asyncio.to_thread(self._client.send, [event])


class ConfigurableEventPublisher:
    def __init__(
        self,
        event_grid: EventGridEventPublisher,
        fallback: NullEventPublisher,
        allow_unconfigured_fallback: bool = True,
    ) -> None:
        self._event_grid = event_grid
        self._fallback = fallback
        self._allow_unconfigured_fallback = allow_unconfigured_fallback

    @property
    def fail_closed(self) -> bool:
        return not self._allow_unconfigured_fallback

    async def publish_async(self, domain_event: DomainEvent) -> None:
        if self._event_grid.is_configured:
            await self._event_grid.publish_async(domain_event)
            return
        if self._allow_unconfigured_fallback:
            await self._fallback.publish_async(domain_event)
            return
        raise InvalidOperationError(
            "Event Grid publisher is not configured; refusing to drop domain "
            "events in this environment."
        )

    @staticmethod
    def allow_unconfigured_fallback(
        settings: Settings | Mapping[str, str | None] | None,
    ) -> bool:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        environment = (
            config.first_non_empty(
                "DEPLOYMENT_ENVIRONMENT",
                "DOTNET_ENVIRONMENT",
                "ASPNETCORE_ENVIRONMENT",
            )
            or "dev"
        )
        return environment.strip().lower() == "dev"
