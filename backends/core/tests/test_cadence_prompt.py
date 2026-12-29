from datetime import UTC, datetime, timedelta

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


async def test_create_document_async_fallback_store_handles_new_and_existing() -> None:
    import copy

    from memorywell_core.persistence import create_document_async

    class LegacyStore:
        def __init__(self) -> None:
            self.documents: dict[str, dict] = {}

        async def get_async(self, container_name, document_id, partition_key=None):
            return copy.deepcopy(self.documents.get(document_id))

        async def upsert_async(self, container_name, document):
            self.documents[document["id"]] = copy.deepcopy(document)

    store = LegacyStore()
    assert await create_document_async(store, "prompts", {"id": "p1", "chronicleId": "c1"})
    assert not await create_document_async(store, "prompts", {"id": "p1", "chronicleId": "c1"})
    assert store.documents["p1"]["chronicleId"] == "c1"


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


async def test_followup_existing_pending_becomes_delivered_and_existing_delivered_reused() -> None:
    now = datetime(2026, 12, 21, 10, tzinfo=UTC)
    service, documents = await _create(
        {
            "id": "contrib-1",
            "householdId": "h1",
            "displayAlias": {"*": "Nana"},
            "promptCadence": {"c1": "none"},
        }
    )
    pending = await service.schedule_followup_async(
        "c1", "contrib-1", "A memory", memory_id="m1", now=now
    )
    assert pending["status"] == "pending"
    delivered = await service.schedule_followup_async(
        "c1", "contrib-1", "A memory", memory_id="m1", status="delivered", now=now
    )
    assert delivered["status"] == "delivered"
    assert delivered["deliveredAt"] is not None
    again = await service.schedule_followup_async(
        "c1", "contrib-1", "A memory", memory_id="m1", status="delivered", now=now
    )
    assert again["status"] == "delivered"
    assert len(await documents.list_async("prompts")) == 1


async def test_delivery_and_response_transition_edge_cases_and_contributor_lookup() -> None:
    now = datetime(2026, 12, 21, 8, tzinfo=UTC)
    service, documents = await _create(
        {
            "id": "contrib-1",
            "userId": "user-1",
            "householdId": "h1",
            "displayAlias": {"*": "Wildcard"},
            "promptCadence": {"c1": "weekly"},
        }
    )
    assert await service.deliver_pending_async("c1", "contrib-1", now=now) is None
    assert await service.mark_responded_async("c1", "contrib-1", "m1", now=now) is None
    prompt = await service.handle_async({"chronicle_id": "c1", "contributor_id": "user-1"}, now)
    assert prompt is not None
    assert prompt["alias"] == "Wildcard"
    delivered = await service.deliver_pending_async("c1", "user-1", prompt["id"], now)
    assert delivered is not None and delivered["status"] == "delivered"
    repeated = await service.deliver_pending_async("c1", "user-1", prompt["id"], now)
    assert repeated is not None and repeated["status"] == "delivered"
    missing = await service.deliver_pending_async("c1", "user-1", "missing-prompt", now)
    assert missing is None
    responded = await service.mark_responded_async("c1", "user-1", "memory-1", prompt["id"], now)
    assert responded is not None and responded["status"] == "responded"
    assert len(await documents.list_async("prompts")) == 1


async def test_memory_writer_handler_schedules_followup() -> None:
    from memorywell_core.persistence import (
        InMemoryMemoryMirror,
        InMemoryMemoryStore,
        MemoryDocument,
        MemoryRepository,
    )
    from memorywell_core.persistence.handlers import MemoryWriterHandler

    repo = MemoryRepository(
        InMemoryMemoryStore(), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    memory = MemoryDocument(
        id="m-writer",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        text="A memory",
        body="A memory",
        embedding=[0.0] * 1536,
    )
    await repo.save_async(memory)
    calls = []

    class FakeCadence:
        async def schedule_followup_async(self, *args, **kwargs):
            calls.append((args, kwargs))
            return {"id": "followup"}

    documents = InMemoryDocumentStore()
    handler = MemoryWriterHandler(repo, object(), cadence_prompts=FakeCadence())
    import json

    await handler.handle_async(json.dumps({"memory_id": "m-writer", "chronicle_id": "c1"}))
    assert len(calls) == 1
    assert calls[0][0][:3] == ("c1", "contrib-1", "A memory")
    _ = documents


async def _seed_prompt(documents, **overrides):
    prompt = {
        "id": "p1",
        "householdId": "h1",
        "chronicleId": "c1",
        "contributorId": "contrib-1",
        "question": "What happened?",
        "status": "pending",
        "createdAt": "2026-12-21T08:00:00+00:00",
        "updatedAt": "2026-12-21T08:00:00+00:00",
    }
    prompt.update(overrides)
    await documents.upsert_async("prompts", prompt)
    return prompt


async def test_prompt_lookup_rejects_wrong_owner_and_chronicle() -> None:
    service, documents = await _create()
    assert await service.get_prompt_async("c1", "contrib-1", "missing") is None
    await _seed_prompt(documents, id="p-owner", contributorId="other")
    assert await service.get_prompt_async("c1", "contrib-1", "p-owner") is None
    await _seed_prompt(documents, id="p-chronicle", chronicleId="c2")
    assert await service.get_prompt_async("c1", "contrib-1", "p-chronicle") is None
    await _seed_prompt(documents, id="p-ok")
    found = await service.get_prompt_async("c1", "contrib-1", "p-ok")
    assert found is not None and found["id"] == "p-ok"


async def test_response_claim_finalize_and_release_lifecycle() -> None:
    service, documents = await _create()
    now = datetime(2026, 12, 21, 9, tzinfo=UTC)
    missing = await service.claim_response_async("c1", "contrib-1", "missing", "key", now)
    assert missing.outcome == "not_found"

    await _seed_prompt(documents, id="p-wrong", contributorId="other")
    wrong = await service.claim_response_async("c1", "contrib-1", "p-wrong", "key", now)
    assert wrong.outcome == "not_found"

    await _seed_prompt(documents, id="p1")
    request_key = service.response_request_key("c1", "contrib-1", "p1", "We went to the park")
    claim = await service.claim_response_async("c1", "contrib-1", "p1", request_key, now)
    assert claim.outcome == "claimed" and claim.claim_id is not None
    busy = await service.claim_response_async("c1", "contrib-1", "p1", request_key, now)
    assert busy.outcome == "busy"
    assert not await service.release_response_claim_async(
        "c1", "contrib-1", "p1", "wrong-claim", now
    )
    released = await service.release_response_claim_async(
        "c1", "contrib-1", "p1", claim.claim_id, now
    )
    assert released is True
    reclaimed = await service.claim_response_async("c1", "contrib-1", "p1", request_key, now)
    assert reclaimed.outcome == "claimed" and reclaimed.claim_id is not None
    assert (
        await service.finalize_response_async(
            "c1", "contrib-1", "p1", "wrong-claim", "memory-1", request_key, now
        )
        is None
    )
    finalized = await service.finalize_response_async(
        "c1", "contrib-1", "p1", reclaimed.claim_id, "memory-1", request_key, now
    )
    assert finalized is not None
    assert finalized["status"] == "responded"
    assert finalized["responseMemoryId"] == "memory-1"
    assert "responseClaimId" not in finalized
    idempotent = await service.claim_response_async("c1", "contrib-1", "p1", request_key, now)
    assert idempotent.outcome == "idempotent"
    conflict = await service.claim_response_async("c1", "contrib-1", "p1", "other-key", now)
    assert conflict.outcome == "conflict"


async def test_expired_and_invalid_claims_handle_previous_status_fallbacks() -> None:
    service, documents = await _create()
    now = datetime(2026, 12, 21, 9, tzinfo=UTC)
    await _seed_prompt(
        documents,
        id="p-expired",
        status="responding",
        responseClaimedAt=iso_datetime(now - service.CLAIM_TIMEOUT - timedelta(minutes=1)),
    )
    reclaimed = await service.claim_response_async("c1", "contrib-1", "p-expired", "key", now)
    assert reclaimed.outcome == "claimed" and reclaimed.claim_id is not None

    await _seed_prompt(documents, id="p-cancelled", status="cancelled")
    cancelled = await service.claim_response_async("c1", "contrib-1", "p-cancelled", "key", now)
    assert cancelled.outcome == "conflict"


def iso_datetime(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


async def test_followup_lookup_and_responded_mark_edge_cases() -> None:
    service, documents = await _create()
    now = datetime(2026, 12, 21, 10, tzinfo=UTC)
    assert await service.find_followup_for_memory_async("c1", "contrib-1", "missing") is None
    await _seed_prompt(
        documents, id="f1", kind="followup", triggerMemoryId="m1", createdAt="2026-12-21T08:00:00Z"
    )
    await _seed_prompt(
        documents, id="f2", kind="followup", triggerMemoryId="m1", createdAt="2026-12-21T09:00:00Z"
    )
    latest = await service.find_followup_for_memory_async("c1", "contrib-1", "m1")
    assert latest is not None and latest["id"] == "f2"

    await _seed_prompt(documents, id="p-owner", contributorId="other")
    assert await service.mark_responded_async("c1", "contrib-1", "memory-1", "p-owner", now) is None
    await _seed_prompt(documents, id="p-done", status="responded", responseMemoryId="memory-1")
    same = await service.mark_responded_async("c1", "contrib-1", "memory-1", "p-done", now)
    assert same is not None and same["responseMemoryId"] == "memory-1"
    assert (
        await service.mark_responded_async("c1", "contrib-1", "other-memory", "p-done", now) is None
    )
    await _seed_prompt(documents, id="p-invalid", status="cancelled")
    assert (
        await service.mark_responded_async("c1", "contrib-1", "memory-1", "p-invalid", now) is None
    )
    await _seed_prompt(
        documents,
        id="p-latest",
        status="delivered",
        createdAt="2026-12-21T11:00:00Z",
    )
    marked = await service.mark_responded_async("c1", "contrib-1", "memory-1", now=now)
    assert marked is not None and marked["id"] == "p-latest"


async def test_followup_parent_link_and_racing_creation_are_reconciled() -> None:
    service, documents = await _create()
    now = datetime(2026, 12, 21, 10, tzinfo=UTC)
    await service.schedule_followup_async("c1", "contrib-1", "A memory", memory_id="m1", now=now)
    linked = await service.schedule_followup_async(
        "c1",
        "contrib-1",
        "A memory",
        memory_id="m1",
        parent_prompt_id="parent-1",
        status="delivered",
        now=now,
    )
    assert linked["status"] == "delivered"
    assert linked["parentPromptId"] == "parent-1"
    other_prompt_id = service._followup_prompt_id("c1", "other", "m1", "A memory", now)
    await _seed_prompt(documents, id=other_prompt_id, contributorId="contrib-1")
    other = await service.schedule_followup_async(
        "c1", "other", "A memory", memory_id="m1", status="delivered", now=now
    )
    assert other["contributorId"] == "contrib-1"

    class LosingCreateStore(InMemoryDocumentStore):
        async def try_create_async(self, container_name, document):
            return False

    losing = CadencePromptService(LosingCreateStore(), FixedRetriever(), FakeChat())
    fallback = await losing.schedule_followup_async(
        "c1", "contrib-1", "New memory", memory_id="m2", now=now
    )
    assert fallback["id"]

    class RacingFollowupStore(InMemoryDocumentStore):
        async def try_create_async(self, container_name, document):
            if container_name == "prompts":
                await self.upsert_async(container_name, {**document, "status": "pending"})
                return False
            return await super().try_create_async(container_name, document)

    racing = CadencePromptService(RacingFollowupStore(), FixedRetriever(), FakeChat())
    raced = await racing.schedule_followup_async(
        "c1",
        "contrib-1",
        "Racing memory",
        memory_id="m3",
        parent_prompt_id="race-parent",
        status="delivered",
        now=now,
    )
    assert raced["status"] == "delivered"
    assert raced["parentPromptId"] == "race-parent"
