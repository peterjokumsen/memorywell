from memorywell_core.agents import ChatMessage
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    GuardianProcessingService,
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryDocument,
    MemoryRepository,
)
from memorywell_core.persistence.handlers import (
    AliasRequestedMessageHandler,
    AliasUpdatedMessageHandler,
    GuardianMessageHandler,
    OwnerReviewMessageHandler,
)


class CountingChat:
    def __init__(self):
        self.calls = 0

    async def complete_async(self, messages: list[ChatMessage], json: bool) -> str:
        self.calls += 1
        return '{"safety":0.9,"sensitivity":0.1,"quality":1,"duplicate":0,"reasons":["safety"]}'


def create_harness():
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = InMemoryDocumentStore()
    chat = CountingChat()
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, chat, events)
    return repository, documents, chat, events, guardian


async def save_memory(harness, id="m1", requested_alias=None, alias_change_requested=False):
    repository, documents, _chat, _events, _guardian = harness
    memory = MemoryDocument(
        id=id,
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        alias_at_write_time="Granny",
        author_alias="Granny",
        text="A family memory",
        body="A family memory",
        alias_change_requested=alias_change_requested,
        requested_alias=requested_alias,
    )
    return await repository.save_async(memory)


async def seed_contributor(documents: InMemoryDocumentStore) -> None:
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Granny"},
        },
    )


async def test_duplicate_guardian_message_delivery_does_not_repeat_ai_or_flags() -> None:
    harness = create_harness()
    repository, documents, chat, events, guardian = harness
    await save_memory(harness)
    handler = GuardianMessageHandler(repository, guardian)
    body = '{"memory_id":"m1","chronicle_id":"c1"}'
    await handler.handle_async(body)
    await handler.handle_async(body)
    assert chat.calls == 1
    assert len(await documents.list_async("flags")) == 1
    assert len([item for item in events.events if item.event_type == "memory.flagged"]) == 1


async def test_duplicate_alias_requested_delivery_does_not_repeat_ai_or_history() -> None:
    harness = create_harness()
    repository, documents, chat, events, guardian = harness
    await seed_contributor(documents)
    await save_memory(harness, requested_alias="Nana", alias_change_requested=True)
    handler = AliasRequestedMessageHandler(repository, guardian)
    body = '{"memory_id":"m1","chronicle_id":"c1","requested_alias":"Nana"}'
    await handler.handle_async(body)
    await handler.handle_async(body)
    await handler.handle_async('{"memory_id":"m1","chronicle_id":"c1"}')
    assert chat.calls == 1
    assert len(await documents.list_async("aliasHistory")) == 1
    assert len([item for item in events.events if item.event_type == "alias.requested"]) == 1
    assert len([item for item in events.events if item.event_type == "alias.updated"]) == 1
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"


async def test_duplicate_review_and_alias_updated_survive_worker_restart() -> None:
    harness = create_harness()
    repository, documents, chat, _events, _guardian = harness
    await seed_contributor(documents)
    review_body = '{"memory_id":"m1","chronicle_id":"c1","reason":"safety","score":0.9}'
    await OwnerReviewMessageHandler(documents).handle_async(review_body)
    await OwnerReviewMessageHandler(documents).handle_async(review_body)
    alias_body = (
        '{"contributor_id":"contrib-1","chronicle_id":"c1","household_id":"h1",'
        '"previous_alias":"Granny","display_alias":"Nana"}'
    )
    await AliasUpdatedMessageHandler(documents).handle_async(alias_body)
    await AliasUpdatedMessageHandler(documents).handle_async(alias_body)
    assert len(await documents.list_async("flags")) == 1
    assert len(await documents.list_async("aliasHistory")) == 1
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert chat.calls == 0


async def test_out_of_order_alias_updated_then_requested_preserves_alias_and_single_history() -> (
    None
):
    harness = create_harness()
    repository, documents, chat, _events, guardian = harness
    await seed_contributor(documents)
    await save_memory(harness, requested_alias="Nana", alias_change_requested=True)
    alias_updated = (
        '{"contributor_id":"contrib-1","chronicle_id":"c1","household_id":"h1",'
        '"previous_alias":"Granny","display_alias":"Nana"}'
    )
    await AliasUpdatedMessageHandler(documents).handle_async(alias_updated)
    await AliasRequestedMessageHandler(repository, guardian).handle_async(
        '{"memory_id":"m1","chronicle_id":"c1","requested_alias":"Nana"}'
    )
    assert chat.calls == 1
    history = await documents.list_async("aliasHistory")
    assert len(history) == 1
    assert history[0]["newAlias"] == "Nana"
    contributor = await documents.get_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
