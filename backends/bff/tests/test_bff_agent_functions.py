import json

from memorywell_bff.application import create_bff_application
from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.legacy import BffLegacyMemoryService
from memorywell_bff.prompt import BffPromptService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.errors import AiQuotaExceededError, InvalidOperationError
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import MemoryDocument
from memorywell_core.security import AuthenticatedPrincipal


def principal(user_id="user-1", role=None):
    return AuthenticatedPrincipal(user_id, "Nana", "aad")


async def seed_owner(store, household_id="h1", role="Owner"):
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": household_id,
            "userId": "user-1",
            "name": "Owner",
            "role": role,
            "identityProvider": "aad",
        },
    )
    await store.upsert_async(
        "chronicles", {"id": "c1", "householdId": household_id, "name": "Mila"}
    )


class FakeChat:
    def __init__(self, reply="How are you?", error=None):
        self.reply = reply
        self.error = error

    async def complete_async(self, messages, json_object):
        if self.error is not None:
            raise self.error
        return self.reply


class FakeRetriever:
    def __init__(self, memories=()):
        self.memories = list(memories)

    async def retrieve_async(self, *args, **kwargs):
        return list(self.memories)


class FakePromptContext:
    def __init__(self, retriever):
        self.retriever = retriever

    async def enrich_async(self, context):
        from dataclasses import replace

        if context.memories:
            return context
        return replace(context, memories=tuple(self.retriever.memories))


def build_handlers(store, relationships=None, chat=None, publisher=None):
    base = create_bff_application({}, store=store, event_publisher=publisher, chat_client=chat)
    if relationships is not None:
        auth = BffAuthorizationService(store)
        prompt = BffPromptService(
            FakePromptContext(FakeRetriever(relationships)), chat or FakeChat(), auth
        )
        base.handlers.prompts = prompt
    return base.handlers


def request(method, url, body=None, headers=None, principal_obj=None):
    import base64

    all_headers = dict(headers or {})
    if principal_obj is not None:
        payload = {
            "identityProvider": principal_obj.identity_provider,
            "userId": principal_obj.user_id,
            "userDetails": principal_obj.user_details,
        }
        all_headers["x-ms-client-principal"] = base64.b64encode(
            json.dumps(payload).encode()
        ).decode()
    return BffHttpRequest(
        method,
        url,
        all_headers,
        json.dumps(body).encode()
        if body is not None and not isinstance(body, bytes)
        else (body or b""),
    )


async def test_prompt_endpoint_keeps_snake_case_contract_and_returns_question() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    handlers = build_handlers(store, relationships=["A memory"], chat=FakeChat("Why?"))
    response = await handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            {
                "chronicle_id": "c1",
                "contributor_id": "contrib-1",
                "alias": "Nana",
                "household_id": "h1",
            },
            principal_obj=principal(),
        )
    )
    assert response.status_code == 200
    assert json.loads(response.text) == {"question": "Why?"}


async def test_prompt_endpoint_rejects_unauthenticated_roleless_and_scoped_callers() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store, role="Observer")
    handlers = build_handlers(store)
    body = {"chronicle_id": "c1", "contributor_id": "contrib-1", "alias": "Nana"}
    unauth = await handlers.prompts_generate(
        request("POST", "http://localhost/api/prompts/generate", body)
    )
    assert unauth.status_code == 401
    forbidden = await handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            body,
            principal_obj=principal(),
        )
    )
    assert forbidden.status_code == 403
    scoped = await handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            {
                **body,
                "household_id": "h2",
            },
            principal_obj=principal(),
        )
    )
    assert scoped.status_code == 403


async def test_prompt_endpoint_422_429_and_400_paths() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    handlers = build_handlers(
        store, chat=FakeChat(error=AiQuotaExceededError("h", "prompter", "cost"))
    )
    invalid = await handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            {"chronicle_id": None},
            principal_obj=principal(),
        )
    )
    assert invalid.status_code == 422
    empty_required = await handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            {"chronicle_id": "", "contributor_id": "", "alias": ""},
            principal_obj=principal(),
        )
    )
    assert empty_required.status_code == 403
    quota = await handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            {"chronicle_id": "c1", "contributor_id": "contrib-1", "alias": "Nana"},
            principal_obj=principal(),
        )
    )
    assert quota.status_code == 429
    assert json.loads(quota.text)["code"] == "ai_quota_exceeded"
    malformed = await handlers.prompts_generate(
        request("POST", "http://localhost/api/prompts/generate", b"{", principal_obj=principal())
    )
    assert malformed.status_code == 400

    unavailable_handlers = build_handlers(
        store,
        chat=FakeChat(error=InvalidOperationError("Azure OpenAI not configured")),
    )
    unavailable = await unavailable_handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            {"chronicle_id": "c1", "contributor_id": "contrib-1", "alias": "Nana"},
            principal_obj=principal(),
        )
    )
    assert unavailable.status_code == 503
    body = json.loads(unavailable.text)
    assert body["code"] == "ai_unavailable"
    assert "unavailable" in body["detail"].lower()


async def test_raw_principal_id_header_without_signed_principal_is_rejected() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    handlers = build_handlers(store)
    response = await handlers.prompts_generate(
        request(
            "POST",
            "http://localhost/api/prompts/generate",
            {"chronicle_id": "c1", "contributor_id": "c1", "alias": "Nana"},
            headers={"x-ms-client-principal-id": "user-1"},
        )
    )
    assert response.status_code == 401


async def multipart(parts):
    boundary = "test-boundary"
    chunks = []
    for name, value in parts:
        if isinstance(value, tuple):
            filename, content_type, data = value
            header = (
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f'name="{name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            )
            chunks.append(header.encode() + data + b"\r\n")
        else:
            header = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            )
            chunks.append(header.encode())
    chunks.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


async def test_upload_endpoint_returns_metadata_and_publishes_deterministic_event() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    await store.upsert_async(
        "memories",
        {
            "id": "m1",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "text": "A memory",
        },
    )
    publisher = RecordingEventPublisher()
    handlers = build_handlers(store, publisher=publisher)
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("contributor_id", "contrib-1"),
            ("memory_id", "m1"),
            ("file", ("note.mp3", "audio/mpeg", b"ID3" + b"\x00" * 9)),
        ]
    )
    response = await handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type},
            body,
        )
    )
    assert response.status_code == 401

    headers = {"Content-Type": content_type}
    import base64

    headers["x-ms-client-principal"] = base64.b64encode(
        json.dumps({"identityProvider": "aad", "userId": "user-1", "userDetails": "Nana"}).encode()
    ).decode()
    response = await handlers.uploads_handler(
        BffHttpRequest("POST", "http://localhost/api/uploads", headers, body)
    )
    assert response.status_code == 200
    payload = json.loads(response.text)
    assert payload["filename"] == "note.mp3"
    assert payload["size"] == 12
    assert payload["status"] == "queued"
    assert payload["kind"] == "voice"
    assert payload["container"] == "voice-notes"
    assert payload["content_hash"]
    assert payload["event_id"] == str(__import__("uuid").UUID(payload["event_id"]))
    assert len(publisher.events) == 1
    assert publisher.events[0].event_type == "voice.received"
    assert publisher.events[0].data["blob_name"] == payload["blob_name"]
    assert publisher.events[0].data["content_hash"] == payload["content_hash"]


async def test_upload_rejects_unauthenticated_observer_missing_file_and_too_large() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store, role="Observer")
    handlers = build_handlers(store)
    content_type, body = await multipart(
        [("chronicle_id", "c1"), ("file", ("note.txt", "text/plain", b"hi"))]
    )
    unauth = await handlers.uploads_handler(
        BffHttpRequest("POST", "http://localhost/api/uploads", {"Content-Type": content_type}, body)
    )
    assert unauth.status_code == 401
    observer = await handlers.uploads_handler(
        request(
            "POST",
            "http://localhost/api/uploads",
            body,
            {"Content-Type": content_type},
            principal(),
        )
    )
    assert observer.status_code == 403

    owner_store = InMemoryBffCosmosStore()
    await seed_owner(owner_store)
    owner_handlers = build_handlers(owner_store)
    missing_content_type, missing_body = await multipart([("chronicle_id", "c1")])
    missing = await owner_handlers.uploads_handler(
        request(
            "POST",
            "http://localhost/api/uploads",
            missing_body,
            {"Content-Type": missing_content_type},
            principal(),
        )
    )
    assert missing.status_code == 422
    too_large_type, too_large_body = await multipart(
        [
            ("chronicle_id", "c1"),
            (
                "file",
                (
                    "big.bin",
                    "application/octet-stream",
                    b"x" * (10 * 1024 * 1024 + 1),
                ),
            ),
        ]
    )
    too_large = await owner_handlers.uploads_handler(
        request(
            "POST",
            "http://localhost/api/uploads",
            too_large_body,
            {"Content-Type": too_large_type},
            principal(),
        )
    )
    assert too_large.status_code == 413


async def test_prompts_item_delegates_reserved_pending_route() -> None:
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    from memorywell_bff.http import BffHttpResponse

    module_path = Path(__file__).resolve().parents[1] / "function_app.py"
    spec = importlib.util.spec_from_file_location("memorywell_bff_pending_route", module_path)
    assert spec is not None and spec.loader is not None
    function_app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(function_app)

    class FakeRequest:
        method = "GET"
        url = "http://localhost/api/prompts/pending?chronicleId=c1&contributorId=contrib-1"
        headers: dict[str, str] = {}

        def get_body(self) -> bytes:
            return b""

    calls: list[tuple[str, str]] = []

    async def pending(request):
        calls.append(("pending", request.path))
        return BffHttpResponse(200, body=b'{"prompt":null}')

    async def item(request):
        calls.append(("item", request.path))
        return BffHttpResponse(404, body=b"Not found")

    original = function_app.handlers
    function_app.handlers = SimpleNamespace(
        prompts_pending=pending,
        item=lambda entity, request: item(request),
    )
    try:
        pending_response = await function_app.prompts_item(FakeRequest())
        assert pending_response.status_code == 200
        FakeRequest.url = "http://localhost/api/prompts/prompt-1?chronicleId=c1"
        item_response = await function_app.prompts_item(FakeRequest())
        assert item_response.status_code == 404
        assert calls == [
            ("pending", "/api/prompts/pending"),
            ("item", "/api/prompts/prompt-1"),
        ]
    finally:
        function_app.handlers = original


async def test_health_ready_and_openapi_routes() -> None:
    store = InMemoryBffCosmosStore()
    handlers = build_handlers(store)
    health = await handlers.health(request("GET", "http://localhost/api/health"))
    assert health.status_code == 200
    assert json.loads(health.text) == {"status": "ok"}
    ready = await handlers.ready(request("GET", "http://localhost/api/ready"))
    assert ready.status_code == 200

    class Unready(InMemoryBffCosmosStore):
        async def is_ready_async(self) -> bool:
            return False

    unready_handlers = build_handlers(Unready())
    unavailable = await unready_handlers.ready(request("GET", "http://localhost/api/ready"))
    assert unavailable.status_code == 503
    spec = await handlers.openapi(request("GET", "http://localhost/api/openapi.json"))
    assert spec.status_code == 200
    assert json.loads(spec.text)["openapi"] == "3.0.0"


class FakeMemoryWriter:
    def __init__(self, store=None):
        self.store = store

    async def process_async(self, request):
        memory = MemoryDocument(
            id="m1",
            household_id=request.household_id,
            chronicle_id=request.chronicle_id,
            contributor_id=request.contributor_id,
            alias_at_write_time=request.alias,
            author_alias=request.alias,
            text=request.text,
            body=request.text,
            topic="family",
            milestone=request.milestone,
            date=request.date,
            alias_change_requested=request.alias_change_requested,
            requested_alias=request.requested_alias,
            is_private=request.is_private,
        )
        if self.store is not None:
            await self.store.upsert_async("memories", memory.to_dict())
        return memory


async def test_legacy_memory_routes_record_list_and_preserve_visibility_and_scope() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    auth = BffAuthorizationService(store)
    crud = BffCrudService(store, auth, FakeMemoryWriter(store))
    legacy = BffLegacyMemoryService(crud)
    record = await legacy.record_async(
        principal(),
        json.dumps(
            {
                "chronicle_id": "c1",
                "contributor_id": "contrib-1",
                "alias": "Nana",
                "text": "A memory",
                "is_private": True,
            }
        ),
    )
    assert record.status_code == 200
    saved = json.loads(record.body)
    assert saved["text"] == "A memory"
    assert saved["is_private"] is True
    bad = await legacy.record_async(principal(), json.dumps({"chronicle_id": "c1"}))
    assert bad.status_code == 422
    malformed = await legacy.record_async(principal(), "{")
    assert malformed.status_code == 400
    listed = await legacy.list_by_chronicle_async(principal(), "c1")
    assert listed.status_code == 200
    assert len(json.loads(listed.body)) == 1
