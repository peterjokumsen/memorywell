from datetime import UTC, datetime

from memorywell_core.agents import (
    ChatMessage,
    EmbeddingDimensions,
    RagMemoryRetriever,
)
from memorywell_core.errors import AiQuotaExceededError
from memorywell_core.events import CadencePromptService
from memorywell_core.persistence import (
    InMemoryDocumentStore,
    InMemoryMemoryMirror,
    InMemoryMemoryStore,
    MemoryDocument,
    MemoryRepository,
)


class FakeChat:
    async def complete_async(self, messages: list[ChatMessage], json: bool) -> str:
        return "How are you?"


class UnconfiguredChat:
    async def complete_async(self, messages: list[ChatMessage], json: bool) -> str:
        from memorywell_core.errors import InvalidOperationError

        raise InvalidOperationError("Azure OpenAI not configured")


class FakeEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        vector = [0.0] * EmbeddingDimensions.SIZE
        if "garden" in text.lower():
            vector[0] = 1.0
        elif "bedtime" in text.lower():
            vector[1] = 1.0
        else:
            vector[2] = 1.0
        return vector


class ThrowingEmbedding:
    async def generate_embedding_async(self, text: str) -> list[float]:
        raise AiQuotaExceededError("hh-test", "embedding", "household-cost")


class FixedRetriever:
    async def retrieve_async(self, *args, **kwargs) -> list[str]:
        return []


async def _create(contributor: dict | None = None, chat=None, retriever=None):
    documents = InMemoryDocumentStore()
    if contributor is not None:
        await documents.upsert_async("contributors", contributor)
    service = CadencePromptService(
        documents,
        retriever or FixedRetriever(),
        chat or FakeChat(),
    )
    return service, documents


async def test_checkin_due_creates_prompt_and_skips_not_due() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    service, documents = await _create(
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "weekly"},
        }
    )
    prompt = await service.handle_async({"chronicle_id": "c1", "contributor_id": "contrib-1"}, now)
    assert prompt is not None
    assert prompt["alias"] == "Nana"
    assert prompt["question"] == "How are you?"
    assert prompt["status"] == "pending"
    assert len(await documents.list_async("prompts")) == 1
    second_now = datetime(2026, 12, 22, 8, tzinfo=UTC)
    assert (
        await service.handle_async(
            {"chronicle_id": "c1", "contributor_id": "contrib-1"}, second_now
        )
        is None
    )


async def test_cadence_none_is_not_due() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    service, documents = await _create(
        {
            "id": "contrib-1",
            "householdId": "h1",
            "promptCadence": {"c1": "none"},
        }
    )
    result = await service.handle_async({"chronicle_id": "c1", "contributor_id": "contrib-1"}, now)
    assert result is None
    assert await documents.list_async("prompts") == []


async def test_checkin_due_skips_missing_identifiers_and_uses_event_cadence_fallback() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    service, documents = await _create()
    assert await service.handle_async({"chronicle_id": "c1"}, now) is None
    prompt = await service.handle_async(
        {
            "chronicle_id": "c1",
            "contributor_id": "unknown-contributor",
            "household_id": "h1",
            "cadence": "weekly",
            "alias": "Guest",
        },
        now,
    )
    assert prompt is not None
    stored = (await documents.list_async("prompts"))[0]
    assert stored["alias"] == "Guest"
    assert stored["cadence"] == "weekly"
    assert stored["question"] == "How are you?"


async def test_cadence_prompt_survives_unconfigured_chat_model() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    service, _documents = await _create(chat=UnconfiguredChat())
    prompt = await service.handle_async(
        {"chronicle_id": "c1", "contributor_id": "u1", "cadence": "weekly"}, now
    )
    assert prompt is not None
    assert prompt["question"] is None or prompt["question"] == ""


async def test_cadence_prompt_quota_during_retrieval_still_persists_prompt() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    documents = InMemoryDocumentStore()
    await documents.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "weekly"},
        },
    )
    repository = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    await repository.save_async(
        MemoryDocument(
            id="rag-memory",
            household_id="h1",
            chronicle_id="c1",
            contributor_id="contrib-1",
            alias_at_write_time="Nana",
            author_alias="Nana",
            text="garden memory",
            body="garden memory",
            embedding=[0.1] * EmbeddingDimensions.SIZE,
            created_at=now,
        )
    )
    service = CadencePromptService(
        documents,
        RagMemoryRetriever(repository, ThrowingEmbedding()),
        FakeChat(),
    )
    prompt = await service.handle_async({"chronicle_id": "c1", "contributor_id": "contrib-1"}, now)
    assert prompt is not None
    assert prompt["question"] == "How are you?"
    assert len(await documents.list_async("prompts")) == 1


async def test_cadence_prompt_quota_defers_question_but_persists_prompt() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)

    class QuotaChat:
        async def complete_async(self, messages, json):
            raise AiQuotaExceededError("hh-test", "prompter", "household-cost")

    service, documents = await _create(
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "weekly"},
        },
        chat=QuotaChat(),
    )
    prompt = await service.handle_async({"chronicle_id": "c1", "contributor_id": "contrib-1"}, now)
    assert prompt is not None
    assert prompt["question"] is None
    assert len(await documents.list_async("prompts")) == 1


class CountingChat:
    def __init__(self):
        self.calls = 0

    async def complete_async(self, messages: list[ChatMessage], json: bool) -> str:
        self.calls += 1
        return "What detail do you remember most?"


async def test_followup_is_allowed_when_cadence_is_none_and_is_idempotent() -> None:
    now = datetime(2026, 12, 21, 9, tzinfo=UTC)
    chat = CountingChat()
    service, documents = await _create(
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "none"},
        },
        chat=chat,
    )
    prompt = await service.schedule_followup_async(
        "c1",
        "contrib-1",
        "We went to the lake.",
        household_id="h1",
        memory_id="m1",
        now=now,
    )
    assert prompt["kind"] == "followup"
    assert prompt["question"] == "What detail do you remember most?"
    assert prompt["status"] == "pending"
    repeated = await service.schedule_followup_async(
        "c1",
        "contrib-1",
        "We went to the lake.",
        household_id="h1",
        memory_id="m1",
        now=now,
    )
    assert repeated["id"] == prompt["id"]
    assert chat.calls == 1


async def test_prompt_delivery_and_response_transitions_and_dedup() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    chat = CountingChat()
    service, documents = await _create(
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"c1": "Nana"},
            "promptCadence": {"c1": "weekly"},
        },
        chat=chat,
    )
    first = await service.handle_async({"chronicle_id": "c1", "contributor_id": "contrib-1"}, now)
    assert first is not None
    duplicate = await service.handle_async(
        {"chronicle_id": "c1", "contributor_id": "contrib-1"}, now
    )
    assert duplicate is not None and duplicate["id"] == first["id"]
    assert chat.calls == 1
    assert await service.latest_pending_async("c1", "contrib-1") == first
    delivered = await service.deliver_pending_async("c1", "contrib-1", now=now)
    assert delivered is not None and delivered["status"] == "delivered"
    assert await service.latest_pending_async("c1", "contrib-1") is None
    responded = await service.mark_responded_async("c1", "contrib-1", "memory-1", now=now)
    assert responded is not None
    assert responded["status"] == "responded"
    assert responded["responseMemoryId"] == "memory-1"
    stored = await documents.get_async("prompts", first["id"], "c1")
    assert stored is not None and stored["status"] == "responded"
