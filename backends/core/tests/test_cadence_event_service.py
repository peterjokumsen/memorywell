from datetime import UTC, datetime

from memorywell_core.events import CadenceEventService, RecordingEventPublisher
from memorywell_core.persistence import InMemoryDocumentStore


async def test_emits_checkin_due_only_for_due_contributors_and_suppresses_disallowed() -> None:
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-weekly",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "weekly", "c2": "none"},
        },
    )
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-recent",
            "householdId": "h1",
            "displayAlias": {"c1": "Grandpa"},
            "promptCadence": {"c1": "weekly"},
        },
    )
    await documents.upsert_async(
        "prompts",
        {
            "id": "prompt-recent",
            "chronicleId": "c1",
            "contributorId": "contrib-recent",
            "createdAt": now.replace(day=19).isoformat(),
        },
    )
    service = CadenceEventService(documents, events)
    emitted = await service.emit_due_async(now)
    assert len(emitted) == 1
    assert len(events.events) == 1
    event = events.events[0]
    assert event.event_type == "checkin.due"
    assert event.subject == "chronicles/c1/contributors/contrib-weekly"
    assert event.data["chronicle_id"] == "c1"
    assert event.data["contributor_id"] == "contrib-weekly"
    assert event.data["alias"] == "Nana"
    assert event.data["cadence"] == "weekly"
    assert event.id == "checkin-due-c1-contrib-weekly-20261221"


async def test_emits_nothing_when_no_contributors_are_due() -> None:
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "promptCadence": {"c1": "special-occasions"},
        },
    )
    emitted = await CadenceEventService(documents, events).emit_due_async()
    assert emitted == []
    assert events.events == []


async def test_weekly_cadence_uses_latest_delivery_or_response_activity() -> None:
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "weekly"},
        },
    )
    await documents.upsert_async(
        "prompts",
        {
            "id": "prompt-1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "createdAt": "2026-12-10T08:00:00+00:00",
            "respondedAt": "2026-12-20T08:00:00+00:00",
            "status": "responded",
        },
    )
    emitted = await CadenceEventService(documents, events).emit_due_async(now)
    assert emitted == []
    later = now.replace(day=27)
    assert len(await CadenceEventService(documents, events).emit_due_async(later)) == 1


async def test_cadence_alias_variants_and_invalid_rows_are_safe() -> None:
    documents = InMemoryDocumentStore()
    events = RecordingEventPublisher()
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"other": "", "*": "Wild"},
            "promptCadence": {"c1": "weekly"},
        },
    )
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-2",
            "householdId": "h1",
            "displayAlias": "Plain",
            "promptCadence": {"c1": "weekly"},
        },
    )
    await documents.upsert_async("contributors", {"householdId": "h1"})
    await documents.upsert_async("contributors", {"id": "bad", "promptCadence": "weekly"})
    await documents.upsert_async(
        "prompts",
        {
            "id": "bad-prompt",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "createdAt": "invalid",
        },
    )
    emitted = await CadenceEventService(documents, events).emit_due_async(now)
    aliases = {event.data["contributor_id"]: event.data["alias"] for event in emitted}
    assert aliases["contrib-1"] == "Wild"
    assert aliases["contrib-2"] == "Plain"
