import json
from datetime import UTC, datetime

import pytest
from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import (
    ConfigurableEventPublisher,
    DomainEvent,
    EventGridEventPublisher,
    NullEventPublisher,
    RecordingEventPublisher,
)


def test_serializes_domain_event_into_event_grid_envelope() -> None:
    event_time = datetime(2026, 12, 21, 10, tzinfo=UTC)
    domain_event = DomainEvent(
        "memory.recorded",
        "memories/m1",
        {"memory_id": "m1", "topic": "family", "score": 0.5},
        id="evt-1",
        time=event_time,
    )
    grid_event = EventGridEventPublisher.to_event_grid_event(domain_event)
    assert grid_event.id == "evt-1"
    assert grid_event.event_type == "memory.recorded"
    assert grid_event.topic == "memory-recorded"
    assert EventGridEventPublisher.topic_name("memory.recorded") == "memory-recorded"
    assert grid_event.subject == "memories/m1"
    assert grid_event.data_version == "1.0"
    assert grid_event.event_time == event_time
    data = grid_event.data
    if isinstance(data, bytes | bytearray):
        data = json.loads(data.decode())
    assert data["memory_id"] == "m1"
    assert data["topic"] == "family"
    assert data["score"] == 0.5


def test_reads_publisher_endpoint_and_uses_managed_identity() -> None:
    configured = {
        "EVENT_GRID_DOMAIN_ENDPOINT": (
            "https://evg-example.westeurope-1.eventgrid.azure.net/api/events"
        ),
        "AZURE_CLIENT_ID": "00000000-0000-0000-0000-000000000001",
    }
    publisher = EventGridEventPublisher(configured)
    unconfigured = EventGridEventPublisher({})
    assert publisher.is_configured
    assert EventGridEventPublisher.endpoint(configured) == configured["EVENT_GRID_DOMAIN_ENDPOINT"]
    assert not unconfigured.is_configured
    assert isinstance(
        EventGridEventPublisher.create_credential(configured),
        ManagedIdentityCredential,
    )
    assert isinstance(EventGridEventPublisher.create_credential({}), DefaultAzureCredential)


async def test_unconfigured_publisher_fails_explicitly_while_dev_fallback_works() -> None:
    event_grid = EventGridEventPublisher({})
    fallback = ConfigurableEventPublisher(event_grid, NullEventPublisher())
    domain_event = DomainEvent("checkin.due", "chronicles/c1/contributors/u1", {})
    with pytest.raises(InvalidOperationError):
        await event_grid.publish_async(domain_event)
    await fallback.publish_async(domain_event)


async def test_production_publisher_fails_closed_when_event_grid_missing() -> None:
    event_grid = EventGridEventPublisher({})
    fail_closed = ConfigurableEventPublisher(
        event_grid, NullEventPublisher(), allow_unconfigured_fallback=False
    )
    domain_event = DomainEvent("memory.recorded", "memories/m1", {})
    with pytest.raises(InvalidOperationError, match="refusing to drop domain events"):
        await fail_closed.publish_async(domain_event)
    assert fail_closed.fail_closed


def test_unconfigured_fallback_is_only_allowed_in_development() -> None:
    assert ConfigurableEventPublisher.allow_unconfigured_fallback({"DEPLOYMENT_ENVIRONMENT": "dev"})
    assert ConfigurableEventPublisher.allow_unconfigured_fallback({})
    assert not ConfigurableEventPublisher.allow_unconfigured_fallback(
        {"DEPLOYMENT_ENVIRONMENT": "prod"}
    )


def test_rejects_event_types_without_provisioned_domain_topic() -> None:
    event = DomainEvent("unknown.event", "subject", {})
    with pytest.raises(InvalidOperationError):
        EventGridEventPublisher.to_event_grid_event(event)
    assert "invite.claimed" in EventGridEventPublisher.ACTIVE_EVENT_TYPES
    publisher = RecordingEventPublisher()

    async def run():
        await publisher.publish_async(DomainEvent("checkin.due", "s", {}))
        await publisher.publish_async(DomainEvent("memory.recorded", "s", {}))

    import asyncio

    asyncio.run(run())
    assert [item.event_type for item in publisher.events] == [
        "checkin.due",
        "memory.recorded",
    ]
