import base64
import json

from memorywell_bff.adapters import BffDocumentStore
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
    assert payload == {
        "reply": "What detail do you remember most?",
        "savedMemoryId": "memory-1",
    }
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
