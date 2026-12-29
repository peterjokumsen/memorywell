import asyncio
import base64
import json

import pytest

from memorywell_bff.adapters import BffDocumentStore, BffMemoryStore
from memorywell_bff.application import create_bff_application
from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.prompt_chat import BffPromptChatService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.errors import AiQuotaExceededError
from memorywell_core.events import CadencePromptService
from memorywell_core.persistence import MemoryDocument
from memorywell_core.security import AuthenticatedPrincipal


def principal(user_id="user-1", display="Nana"):
    return AuthenticatedPrincipal(user_id, display, "aad")


def request(method, url, body=None, principal_obj=None):
    headers = {}
    if principal_obj is not None:
        payload = {
            "identityProvider": principal_obj.identity_provider,
            "userId": principal_obj.user_id,
            "userDetails": principal_obj.user_details,
        }
        headers["x-ms-client-principal"] = base64.b64encode(json.dumps(payload).encode()).decode()
    raw = b""
    if body is not None:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return BffHttpRequest(method, url, headers, raw)


class FakeChat:
    def __init__(self, reply="What detail do you remember most?", error=None):
        self.reply = reply
        self.error = error
        self.contexts = []

    async def complete_async(self, messages, json_object):
        if self.error is not None:
            raise self.error
        self.contexts.append(messages)
        return self.reply


class FakeRetriever:
    async def retrieve_async(self, *args, **kwargs):
        return ["We went to the lake."]


class FakeMemoryWriter:
    def __init__(self):
        self.requests = []
        self.saved = []

    async def process_async(self, request):
        self.requests.append(request)
        memory = MemoryDocument(
            id=f"memory-{len(self.saved) + 1}",
            household_id=request.household_id,
            chronicle_id=request.chronicle_id,
            contributor_id=request.contributor_id,
            alias_at_write_time=request.alias,
            author_alias=request.alias,
            text=request.text,
            body=request.text,
            prompt_id=request.prompt_id,
            is_private=request.is_private,
        )
        self.saved.append(memory)
        return memory


async def seed(store):
    await store.upsert_async("households", {"id": "h1", "name": "Family"})
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
            "displayAlias": {"c1": "Nana"},
            "persona": "curious-learner",
        },
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})


def build_chat_service(store, chat=None, writer=None, now=None):
    chat = chat or FakeChat()
    writer = writer or FakeMemoryWriter()
    # Use the same BFF store so prompts, contributors and replies share state.
    cadence = CadencePromptService(BffDocumentStore(store), FakeRetriever(), chat)
    return (
        BffPromptChatService(BffAuthorizationService(store), store, cadence, writer),
        writer,
        chat,
        cadence,
    )


async def test_chat_requires_auth_validates_body_and_resolves_membership() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    service, writer, _chat, _cadence = build_chat_service(store)
    unauth = await service.chat_async(None, json.dumps({}))
    assert unauth.status_code == 401
    malformed = await service.chat_async(principal(), "{")
    assert malformed.status_code == 400
    missing = await service.chat_async(principal(), json.dumps({"chronicleId": "c1"}))
    assert missing.status_code == 422
    mismatch = await service.chat_async(
        principal(),
        json.dumps({"chronicleId": "c1", "contributorId": "other", "message": "Hi"}),
    )
    assert mismatch.status_code == 403
    assert writer.requests == []


async def test_chat_saves_memory_marks_prompt_responded_and_returns_followup() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-c1-contrib-1-20261221",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "alias": "Nana",
            "question": "What happened at the lake?",
            "status": "pending",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    service, writer, chat, cadence = build_chat_service(store)
    response = await service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "message": "We watched the ducks.",
            }
        ),
    )
    assert response.status_code == 200
    payload = json.loads(response.body)
    assert payload["reply"] == "What detail do you remember most?"
    assert payload["savedMemoryId"] == "memory-1"
    saved_request = writer.requests[0]
    assert saved_request.contributor_id == "contrib-1"
    assert saved_request.alias == "Nana"
    assert saved_request.prompt_id == "prompt-c1-contrib-1-20261221"
    assert saved_request.household_id == "h1"
    assert chat.contexts
    assert "Nana" in chat.contexts[0][1].content
    assert "We watched the ducks." in chat.contexts[0][1].content
    original = await store.find_async("prompts", "prompt-c1-contrib-1-20261221", "c1")
    assert original is not None
    assert original["status"] == "responded"
    assert original["responseMemoryId"] == "memory-1"
    prompts = await store.list_async("prompts", {})
    followups = [prompt for prompt in prompts if prompt.get("kind") == "followup"]
    assert len(followups) == 1
    assert followups[0]["status"] == "delivered"
    assert followups[0]["parentPromptId"] == "prompt-c1-contrib-1-20261221"
    assert followups[0]["triggerMemoryId"] == "memory-1"
    assert followups[0]["persona"] == "curious-learner"
    assert payload["followupPromptId"] == followups[0]["id"]


async def test_chat_marks_delivered_prompt_responded_and_links_followup() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-delivered",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "alias": "Nana",
            "question": "What happened at the lake?",
            "status": "delivered",
            "createdAt": "2026-12-21T08:00:00+00:00",
            "deliveredAt": "2026-12-21T08:05:00+00:00",
        },
    )
    service, writer, _chat, _cadence = build_chat_service(store)
    response = await service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "message": "We watched the ducks.",
            }
        ),
    )
    assert response.status_code == 200
    assert writer.requests[0].prompt_id == "prompt-delivered"
    original = await store.find_async("prompts", "prompt-delivered", "c1")
    assert original is not None
    assert original["status"] == "responded"
    assert original["responseMemoryId"] == "memory-1"
    assert original["respondedAt"]
    followups = [
        prompt
        for prompt in await store.list_async("prompts", {})
        if prompt.get("kind") == "followup"
    ]
    assert len(followups) == 1
    assert followups[0]["parentPromptId"] == "prompt-delivered"


async def test_chat_rejects_observer_and_cross_household_and_falls_back_on_quota() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-observer",
            "householdId": "h1",
            "userId": "observer-1",
            "name": "Observer",
            "role": "Observer",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h2", "name": "Other"})
    service, _writer, _chat, _cadence = build_chat_service(store)
    observer = await service.chat_async(
        principal("observer-1"),
        json.dumps({"chronicleId": "c1", "contributorId": "contrib-observer", "message": "Hi"}),
    )
    assert observer.status_code == 403
    cross = await service.chat_async(
        principal(),
        json.dumps({"chronicleId": "c2", "contributorId": "contrib-1", "message": "Hi"}),
    )
    assert cross.status_code == 403
    quota_chat = FakeChat(error=AiQuotaExceededError("hh", "prompter", "household-cost"))
    quota_service, quota_writer, _chat, _cadence = build_chat_service(store, chat=quota_chat)
    quota_response = await quota_service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "user-1",
                "message": "A memory during quota",
            }
        ),
    )
    assert quota_response.status_code == 200
    body = json.loads(quota_response.body)
    assert body["savedMemoryId"] == "memory-1"
    assert "What detail" in body["reply"]
    assert len(quota_writer.saved) == 1


async def test_chat_persists_and_returns_fallback_when_models_are_unavailable() -> None:
    from memorywell_core.errors import InvalidOperationError
    from memorywell_core.events import RecordingEventPublisher
    from memorywell_core.persistence import (
        GuardianProcessingService,
        InMemoryMemoryMirror,
        MemoryProcessingService,
        MemoryRepository,
    )

    class UnavailableChat:
        async def complete_async(self, messages, json_object):
            raise InvalidOperationError("Azure OpenAI not configured")

    class UnavailableEmbedding:
        async def generate_embedding_async(self, text):
            raise InvalidOperationError("Azure OpenAI embedding model not configured")

    store = InMemoryBffCosmosStore()
    await seed(store)
    repository = MemoryRepository(
        BffMemoryStore(store), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = BffDocumentStore(store)
    events = RecordingEventPublisher()
    guardian = GuardianProcessingService(repository, documents, UnavailableChat(), events)
    writer = MemoryProcessingService(
        repository, UnavailableChat(), UnavailableEmbedding(), guardian, events
    )
    service, _writer, _chat, _cadence = build_chat_service(store, writer=writer)
    response = await service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "message": "Saved even when AI is unavailable.",
            }
        ),
    )
    assert response.status_code == 200
    payload = json.loads(response.body)
    assert payload["reply"]
    assert payload["savedMemoryId"]
    memories = await documents.list_async("memories", {"chronicleId": "c1"})
    assert len(memories) == 1
    assert memories[0]["text"] == "Saved even when AI is unavailable."
    assert memories[0]["embedding"] is None
    assert memories[0]["guardianStatus"] == "quota-deferred"


async def test_pending_prompt_delivery_and_auth_contract() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-pending",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "Tell me about the garden.",
            "status": "pending",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    service, _writer, _chat, _cadence = build_chat_service(store)
    unauth = await service.pending_async(None, {"chronicleId": "c1", "contributorId": "contrib-1"})
    assert unauth.status_code == 401
    missing = await service.pending_async(principal(), {"chronicleId": "c1"})
    assert missing.status_code == 400
    response = await service.pending_async(
        principal(), {"chronicleId": "c1", "contributorId": "contrib-1"}
    )
    assert response.status_code == 200
    prompt = json.loads(response.body)["prompt"]
    assert prompt["id"] == "prompt-pending"
    assert prompt["status"] == "delivered"
    second = await service.pending_async(
        principal(), {"chronicleId": "c1", "contributorId": "contrib-1"}
    )
    assert json.loads(second.body) == {"prompt": None}


async def test_bff_application_wires_chat_and_pending_handlers() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    writer = FakeMemoryWriter()
    app = create_bff_application({}, store=store, memory_writer=writer, chat_client=FakeChat())
    assert app.handlers.prompt_chat is not None
    response = await app.handlers.prompts_chat(
        request(
            "POST",
            "http://localhost/api/prompts/chat",
            {"chronicleId": "c1", "contributorId": "contrib-1", "message": "Hello"},
            principal_obj=principal(),
        )
    )
    assert response.status_code == 200
    assert len(writer.saved) == 1


class UnconfiguredStore(InMemoryBffCosmosStore):
    @property
    def is_configured(self) -> bool:
        return False


async def test_chat_validation_edges_unconfigured_paths_and_alias_fallbacks() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    service, writer, _chat, _cadence = build_chat_service(store)
    too_long = await service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "message": "x" * 8001,
            }
        ),
    )
    assert too_long.status_code == 422
    invalid_persona = await service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "message": "Hi",
                "persona": " ",
            }
        ),
    )
    assert invalid_persona.status_code == 422
    not_dict = await service.chat_async(principal(), json.dumps([]))
    assert not_dict.status_code == 422
    unconfigured, _writer, _chat2, _cadence2 = build_chat_service(UnconfiguredStore())
    assert (await unconfigured.chat_async(principal(), json.dumps({}))).status_code == 503
    no_writer = BffPromptChatService(
        BffAuthorizationService(store),
        store,
        _cadence,
        None,
    )
    assert (await no_writer.chat_async(principal(), json.dumps({}))).status_code == 503
    assert (
        await no_writer.pending_async(
            principal(), {"chronicleId": "c1", "contributorId": "contrib-1"}
        )
    ).status_code == 200
    missing_chronicle = await service.chat_async(
        principal(),
        json.dumps({"chronicleId": "missing", "contributorId": "contrib-1", "message": "Hi"}),
    )
    assert missing_chronicle.status_code == 403
    await store.upsert_async("chronicles", {"id": "c-empty", "householdId": "", "name": "X"})
    empty_household = await service.chat_async(
        principal(),
        json.dumps({"chronicleId": "c-empty", "contributorId": "contrib-1", "message": "Hi"}),
    )
    assert empty_household.status_code == 403
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-wild",
            "householdId": "h1",
            "userId": "wild-1",
            "name": "Wild",
            "role": "Full Contributor",
            "identityProvider": "aad",
            "displayAlias": {"*": "Wildcard Nana"},
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-name",
            "householdId": "h1",
            "userId": "name-1",
            "name": "Fallback Name",
            "role": "Full Contributor",
            "identityProvider": "aad",
            "displayAlias": {},
        },
    )
    wild_chat = FakeChat(reply="Wild reply")
    wild_service, _w, _c, _cad = build_chat_service(store, chat=wild_chat)
    wild = await wild_service.chat_async(
        principal("wild-1"),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-wild",
                "message": "Hi from wild",
            }
        ),
    )
    assert wild.status_code == 200
    name_chat = FakeChat(reply="Name reply")
    name_service, _w2, _c2, _cad2 = build_chat_service(store, chat=name_chat)
    named = await name_service.chat_async(
        principal("name-1"),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-name",
                "message": "Hi from name",
            }
        ),
    )
    assert named.status_code == 200
    assert "Fallback Name" in name_chat.contexts[0][1].content


async def test_chat_and_pending_http_handlers_and_function_routes() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    writer = FakeMemoryWriter()
    app = create_bff_application({}, store=store, memory_writer=writer, chat_client=FakeChat())
    chat_response = await app.handlers.prompts_chat(
        request(
            "POST",
            "http://localhost/api/prompts/chat",
            {"chronicleId": "c1", "contributorId": "contrib-1", "message": "Hello"},
            principal_obj=principal(),
        )
    )
    assert chat_response.status_code == 200
    pending_response = await app.handlers.prompts_pending(
        request(
            "GET",
            "http://localhost/api/prompts/pending?chronicleId=c1&contributorId=contrib-1",
            principal_obj=principal(),
        )
    )
    assert pending_response.status_code == 200
    options = await app.handlers.prompts_pending(
        request("OPTIONS", "http://localhost/api/prompts/pending")
    )
    assert options.status_code == 204
    app.handlers.prompt_chat = None
    unavailable_chat = await app.handlers.prompts_chat(
        request("POST", "http://localhost/api/prompts/chat", {})
    )
    assert unavailable_chat.status_code == 503
    unavailable_pending = await app.handlers.prompts_pending(
        request("GET", "http://localhost/api/prompts/pending")
    )
    assert unavailable_pending.status_code == 503

    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    from memorywell_bff.http import BffHttpResponse

    module_path = Path(__file__).resolve().parents[1] / "function_app.py"
    spec = importlib.util.spec_from_file_location("memorywell_bff_function_app", module_path)
    assert spec is not None and spec.loader is not None
    function_app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(function_app)

    class FakeRequest:
        method = "POST"
        url = "http://localhost/api/prompts/chat"
        headers: dict[str, str] = {}

        def get_body(self) -> bytes:
            return b"{}"

    calls: list[str] = []

    async def handle_chat(_request):
        calls.append("chat")
        return BffHttpResponse(200, body=b"ok")

    async def handle_pending(_request):
        calls.append("pending")
        return BffHttpResponse(200, body=b"ok")

    original = function_app.handlers
    function_app.handlers = SimpleNamespace(
        prompts_chat=handle_chat, prompts_pending=handle_pending
    )
    try:
        assert (await function_app.prompts_chat(FakeRequest())).status_code == 200
        assert (await function_app.prompts_pending(FakeRequest())).status_code == 200
    finally:
        function_app.handlers = original
    assert calls == ["chat", "pending"]


def chat_request(message: str, prompt_id: str | None = None):
    body = {
        "chronicleId": "c1",
        "contributorId": "contrib-1",
        "message": message,
    }
    if prompt_id is not None:
        body["promptId"] = prompt_id
    return json.dumps(body)


async def test_chat_associates_response_with_explicit_displayed_prompt() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    for prompt_id, status, timestamp in (
        ("prompt-displayed", "delivered", "2026-12-21T08:00:00+00:00"),
        ("prompt-newer", "pending", "2026-12-21T09:00:00+00:00"),
    ):
        await store.upsert_async(
            "prompts",
            {
                "id": prompt_id,
                "householdId": "h1",
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "question": f"Question for {prompt_id}",
                "status": status,
                "createdAt": timestamp,
            },
        )
    service, writer, _chat, _cadence = build_chat_service(store)
    response = await service.chat_async(
        principal(), chat_request("We watched the ducks.", "prompt-displayed")
    )
    assert response.status_code == 200
    displayed = await store.find_async("prompts", "prompt-displayed", "c1")
    newer = await store.find_async("prompts", "prompt-newer", "c1")
    assert displayed is not None and displayed["status"] == "responded"
    assert displayed["responseMemoryId"] == "memory-1"
    assert newer is not None and newer["status"] == "pending"
    assert writer.requests[0].prompt_id == "prompt-displayed"
    followups = [
        prompt
        for prompt in await store.list_async("prompts", {})
        if prompt.get("kind") == "followup"
    ]
    assert len(followups) == 1
    assert followups[0]["parentPromptId"] == "prompt-displayed"
    assert followups[0]["triggerMemoryId"] == "memory-1"


async def test_chat_concurrent_responses_claim_prompt_once_and_keep_one_followup() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-race",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "What happened?",
            "status": "pending",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    service, writer, _chat, _cadence = build_chat_service(store)
    first, second = await asyncio.gather(
        service.chat_async(principal(), chat_request("First answer", "prompt-race")),
        service.chat_async(principal(), chat_request("Second answer", "prompt-race")),
    )
    statuses = sorted([first.status_code, second.status_code])
    assert statuses == [200, 409]
    winner = first if first.status_code == 200 else second
    saved_id = json.loads(winner.body)["savedMemoryId"]
    prompt = await store.find_async("prompts", "prompt-race", "c1")
    assert prompt is not None
    assert prompt["status"] == "responded"
    assert prompt["responseMemoryId"] == saved_id
    assert len(writer.saved) == 1
    followups = [p for p in await store.list_async("prompts", {}) if p.get("kind") == "followup"]
    assert len(followups) == 1
    assert followups[0]["parentPromptId"] == "prompt-race"
    assert followups[0]["triggerMemoryId"] == saved_id


async def test_chat_retry_is_idempotent_and_already_responded_prompt_is_not_overwritten() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-retry",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "What happened?",
            "status": "delivered",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    service, writer, _chat, _cadence = build_chat_service(store)
    first = await service.chat_async(principal(), chat_request("Same answer", "prompt-retry"))
    retry = await service.chat_async(principal(), chat_request("Same answer", "prompt-retry"))
    assert first.status_code == 200
    assert retry.status_code == 200
    assert json.loads(first.body) == json.loads(retry.body)
    assert len(writer.requests) == 1
    assert len(writer.saved) == 1

    conflict = await service.chat_async(
        principal(), chat_request("Different answer", "prompt-retry")
    )
    assert conflict.status_code == 409
    assert len(writer.requests) == 1
    prompt = await store.find_async("prompts", "prompt-retry", "c1")
    assert prompt is not None
    assert prompt["status"] == "responded"
    assert prompt["responseMemoryId"] == "memory-1"
    assert (
        len([p for p in await store.list_async("prompts", {}) if p.get("kind") == "followup"]) == 1
    )


async def test_chat_releases_claim_after_writer_failure_then_retry_succeeds() -> None:
    class FailingOnceWriter(FakeMemoryWriter):
        def __init__(self) -> None:
            super().__init__()
            self.failures = 1

        async def process_async(self, request):
            self.requests.append(request)
            if self.failures > 0:
                self.failures -= 1
                raise RuntimeError("transient writer failure")
            return await FakeMemoryWriter.process_async(self, request)

    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-retry-after-error",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "What happened?",
            "status": "pending",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    writer = FailingOnceWriter()
    service, _writer, _chat, _cadence = build_chat_service(store, writer=writer)
    with pytest.raises(RuntimeError):
        await service.chat_async(
            principal(), chat_request("Retry answer", "prompt-retry-after-error")
        )
    prompt = await store.find_async("prompts", "prompt-retry-after-error", "c1")
    assert prompt is not None
    assert prompt["status"] == "pending"
    assert "responseClaimId" not in prompt
    response = await service.chat_async(
        principal(), chat_request("Retry answer", "prompt-retry-after-error")
    )
    assert response.status_code == 200
    prompt = await store.find_async("prompts", "prompt-retry-after-error", "c1")
    assert prompt is not None
    assert prompt["status"] == "responded"
    assert prompt["responseMemoryId"] == "memory-1"
    assert len(writer.saved) == 1


async def test_chat_rejects_prompt_from_other_contributor() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-other",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "someone-else",
            "question": "Other prompt",
            "status": "pending",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    service, writer, _chat, _cadence = build_chat_service(store)
    response = await service.chat_async(principal(), chat_request("Answer", "prompt-other"))
    assert response.status_code == 403
    assert writer.requests == []


async def test_chat_and_async_worker_followup_creation_are_single_and_linked_both_orders() -> None:
    for worker_first in (True, False):
        store = InMemoryBffCosmosStore()
        await seed(store)
        await store.upsert_async(
            "prompts",
            {
                "id": "prompt-linked",
                "householdId": "h1",
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "question": "Tell me more",
                "status": "delivered",
                "createdAt": "2026-12-21T08:00:00+00:00",
            },
        )
        cadence = CadencePromptService(BffDocumentStore(store), FakeRetriever(), FakeChat())

        class WorkerRacingWriter(FakeMemoryWriter):
            run_worker_first = worker_first
            worker_cadence = cadence

            async def process_async(self, request):
                memory = await super().process_async(request)
                if self.run_worker_first:
                    await self.worker_cadence.schedule_followup_async(
                        request.chronicle_id,
                        request.contributor_id,
                        request.text,
                        household_id=request.household_id,
                        memory_id=memory.id,
                        parent_prompt_id=request.prompt_id,
                        alias=request.alias,
                        status="pending",
                    )
                return memory

        writer = WorkerRacingWriter()
        service = BffPromptChatService(BffAuthorizationService(store), store, cadence, writer)
        response = await service.chat_async(
            principal(), chat_request("A linked memory", "prompt-linked")
        )
        assert response.status_code == 200
        assert writer.requests[0].prompt_id == "prompt-linked"
        if not worker_first:
            await cadence.schedule_followup_async(
                "c1",
                "contrib-1",
                "A linked memory",
                household_id="h1",
                memory_id="memory-1",
                parent_prompt_id="prompt-linked",
                alias="Nana",
                status="pending",
            )
        followups = [
            p for p in await store.list_async("prompts", {}) if p.get("kind") == "followup"
        ]
        assert len(followups) == 1
        assert followups[0]["status"] == "delivered"
        assert followups[0]["parentPromptId"] == "prompt-linked"
        assert followups[0]["triggerMemoryId"] == "memory-1"


async def test_chat_rejects_invalid_prompt_id_values() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    service, writer, _chat, _cadence = build_chat_service(store)
    empty = await service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "message": "A memory",
                "promptId": "   ",
            }
        ),
    )
    assert empty.status_code == 422
    non_string = await service.chat_async(
        principal(),
        json.dumps(
            {
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "message": "A memory",
                "promptId": 42,
            }
        ),
    )
    assert non_string.status_code == 422
    assert writer.requests == []


async def test_chat_rejects_latest_prompt_without_identifier() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "Broken prompt",
            "status": "pending",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    service, writer, _chat, _cadence = build_chat_service(store)
    response = await service.chat_async(principal(), chat_request("A memory"))
    assert response.status_code == 403
    assert writer.requests == []


async def test_chat_conflicts_when_prompt_changes_during_save() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-changed",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "What happened?",
            "status": "delivered",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )

    class RacingWriter(FakeMemoryWriter):
        async def process_async(self, request):
            memory = await super().process_async(request)
            current = await store.find_async("prompts", "prompt-changed", "c1")
            assert current is not None
            current["status"] = "pending"
            current.pop("responseClaimId", None)
            current.pop("responseRequestKey", None)
            await store.upsert_async("prompts", current)
            return memory

    writer = RacingWriter()
    service, _writer, _chat, _cadence = build_chat_service(store, writer=writer)
    response = await service.chat_async(
        principal(), chat_request("Changed answer", "prompt-changed")
    )
    assert response.status_code == 409
    prompt = await store.find_async("prompts", "prompt-changed", "c1")
    assert prompt is not None
    assert prompt["status"] == "pending"
    assert "responseMemoryId" not in prompt
    assert (
        len([p for p in await store.list_async("prompts", {}) if p.get("kind") == "followup"]) == 0
    )


async def test_chat_returns_conflict_for_responded_prompt_missing_memory_id() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    request_key = CadencePromptService.response_request_key(
        "c1", "contrib-1", "prompt-corrupt", "Same answer"
    )
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-corrupt",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "What happened?",
            "status": "responded",
            "responseRequestKey": request_key,
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    service, writer, _chat, _cadence = build_chat_service(store)
    response = await service.chat_async(principal(), chat_request("Same answer", "prompt-corrupt"))
    assert response.status_code == 409
    assert writer.requests == []


class StoringWriter(FakeMemoryWriter):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.fail_after_persistence = False

    async def process_async(self, request):
        memory = await super().process_async(request)
        if request.id:
            memory.id = request.id
        memory.tags = ["initial"]
        await self.store.upsert_async("memories", memory.to_dict())
        if self.fail_after_persistence:
            self.fail_after_persistence = False
            raise RuntimeError("interrupted after memory persistence")
        return memory


async def test_chat_association_spans_multiple_explicit_turns() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    for prompt_id, created_at, status in (
        ("prompt-turn-1", "2026-12-21T08:00:00+00:00", "delivered"),
        ("prompt-other", "2026-12-21T09:00:00+00:00", "pending"),
    ):
        await store.upsert_async(
            "prompts",
            {
                "id": prompt_id,
                "householdId": "h1",
                "chronicleId": "c1",
                "contributorId": "contrib-1",
                "question": f"Question for {prompt_id}",
                "status": status,
                "createdAt": created_at,
            },
        )
    service, writer, _chat, _cadence = build_chat_service(store)
    first = await service.chat_async(principal(), chat_request("First answer", "prompt-turn-1"))
    assert first.status_code == 200
    first_payload = json.loads(first.body)
    first_followup = first_payload["followupPromptId"]
    assert first_payload["savedMemoryId"] == "memory-1"
    assert first_followup

    second = await service.chat_async(principal(), chat_request("Second answer", first_followup))
    assert second.status_code == 200
    second_payload = json.loads(second.body)
    assert second_payload["savedMemoryId"] == "memory-2"
    assert second_payload["followupPromptId"] != first_followup
    assert writer.requests[1].prompt_id == first_followup

    original = await store.find_async("prompts", "prompt-turn-1", "c1")
    first_followup_doc = await store.find_async("prompts", first_followup, "c1")
    second_followup_doc = await store.find_async(
        "prompts", second_payload["followupPromptId"], "c1"
    )
    other = await store.find_async("prompts", "prompt-other", "c1")
    assert original is not None and original["status"] == "responded"
    assert original["responseMemoryId"] == "memory-1"
    assert first_followup_doc is not None
    assert first_followup_doc["status"] == "responded"
    assert first_followup_doc["responseMemoryId"] == "memory-2"
    assert first_followup_doc["parentPromptId"] == "prompt-turn-1"
    assert second_followup_doc is not None
    assert second_followup_doc["parentPromptId"] == first_followup
    assert second_followup_doc["triggerMemoryId"] == "memory-2"
    assert other is not None and other["status"] == "pending"


async def test_chat_retry_after_finalize_interruption_preserves_memory_data(monkeypatch) -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-interrupt",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "What happened?",
            "status": "delivered",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    writer = StoringWriter(store)
    service, _writer, _chat, cadence = build_chat_service(store, writer=writer)
    original_finalize = cadence.finalize_response_async
    state = {"fail": True}

    async def flaky_finalize(*args, **kwargs):
        if state["fail"]:
            state["fail"] = False
            raise RuntimeError("interrupted before prompt finalization")
        return await original_finalize(*args, **kwargs)

    monkeypatch.setattr(cadence, "finalize_response_async", flaky_finalize)
    with pytest.raises(RuntimeError):
        await service.chat_async(
            principal(), chat_request("Interrupted answer", "prompt-interrupt")
        )
    assert len(writer.requests) == 1
    memory_id = writer.requests[0].id
    assert memory_id
    existing = await store.find_async("memories", memory_id, "c1")
    assert existing is not None
    existing["tags"] = ["concurrent"]
    existing["isPrivate"] = True
    existing["photoUrl"] = f"/api/media/{memory_id}?kind=photo&variant=display"
    existing["text"] = "Concurrent edit"
    await store.upsert_async("memories", existing)

    response = await service.chat_async(
        principal(), chat_request("Interrupted answer", "prompt-interrupt")
    )
    assert response.status_code == 200
    payload = json.loads(response.body)
    assert payload["savedMemoryId"] == memory_id
    assert payload["followupPromptId"]
    assert len(writer.requests) == 1
    stored = await store.find_async("memories", memory_id, "c1")
    assert stored is not None
    assert stored["tags"] == ["concurrent"]
    assert stored["isPrivate"] is True
    assert stored["photoUrl"] == f"/api/media/{memory_id}?kind=photo&variant=display"
    assert stored["text"] == "Concurrent edit"
    prompt = await store.find_async("prompts", "prompt-interrupt", "c1")
    assert prompt is not None and prompt["responseMemoryId"] == memory_id


async def test_chat_retry_after_writer_interruption_skips_duplicate_processing() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "prompts",
        {
            "id": "prompt-writer-interrupt",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "question": "What happened?",
            "status": "pending",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )
    writer = StoringWriter(store)
    writer.fail_after_persistence = True
    service, _writer, _chat, _cadence = build_chat_service(store, writer=writer)
    with pytest.raises(RuntimeError):
        await service.chat_async(
            principal(), chat_request("Persisted then interrupted", "prompt-writer-interrupt")
        )
    assert len(writer.requests) == 1
    memory_id = writer.requests[0].id
    assert memory_id
    existing = await store.find_async("memories", memory_id, "c1")
    assert existing is not None
    existing["tags"] = ["kept"]
    await store.upsert_async("memories", existing)

    response = await service.chat_async(
        principal(), chat_request("Persisted then interrupted", "prompt-writer-interrupt")
    )
    assert response.status_code == 200
    payload = json.loads(response.body)
    assert payload["savedMemoryId"] == memory_id
    assert len(writer.requests) == 1
    stored = await store.find_async("memories", memory_id, "c1")
    assert stored is not None and stored["tags"] == ["kept"]
    prompt = await store.find_async("prompts", "prompt-writer-interrupt", "c1")
    assert prompt is not None and prompt["status"] == "responded"
    assert prompt["responseMemoryId"] == memory_id
