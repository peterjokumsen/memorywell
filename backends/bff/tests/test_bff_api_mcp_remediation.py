"""Regression tests for contributor DTOs, bounded queries, MCP and CORS."""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from memorywell_bff.application import create_bff_application
from memorywell_bff.auth import BffAuthentication
from memorywell_bff.contributor_api import ContributorRateLimiter
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.models import MemoryCollectionQuery
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.auth import AccessTokenVerifier, EntraAuthSettings, JwksKeyProvider
from memorywell_core.media import InMemoryMediaBlobStore
from memorywell_core.persistence import MemoryDocument

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
AUDIENCE = "api-client-123"
ALL_SCOPES = "memory.read,memory.write,media.read,media.write,transcript.write"
ALL_TOKEN_SCOPES = ALL_SCOPES.replace(",", " ")
PROD = {
    "DEPLOYMENT_ENVIRONMENT": "prod",
    "DEV_SYNTHETIC_USERS_ENABLED": "false",
    "INTEGRATION_ALLOWED_SCOPES": ALL_SCOPES,
    "CORS_ALLOWED_ORIGINS": "https://web.example",
}


def token_fixture():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk.update({"kid": "key-1", "use": "sig", "alg": "RS256"})

    def fetcher(_uri: str) -> dict[str, Any]:
        return {"keys": [jwk]}

    verifier = AccessTokenVerifier(
        EntraAuthSettings(issuer=ISSUER, audience=AUDIENCE, tenant_id="tenant-123"),
        key_provider=JwksKeyProvider("https://issuer.test/keys", fetcher=fetcher),
    )

    def token(subject: str = "subject-1") -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": ISSUER,
                "aud": AUDIENCE,
                "sub": subject,
                "tid": "tenant-123",
                "iat": now - 10,
                "exp": now + 300,
                "scp": ALL_TOKEN_SCOPES,
                "name": "Nana",
                "azp": "ai-client-1",
            },
            private,
            algorithm="RS256",
            headers={"kid": "key-1"},
        )

    return token, verifier


def bearer(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


async def seed(store: InMemoryBffCosmosStore) -> None:
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "subject-1",
            "name": "Nana",
            "role": "Owner",
            "identityProvider": ISSUER,
            "displayAlias": {"c1": "Nana"},
        },
    )
    await store.upsert_async(
        "integrationGrants",
        {
            "id": "grant-1",
            "userId": "subject-1",
            "identityProvider": ISSUER,
            "householdId": "h1",
            "chronicleId": "c1",
            "scopes": ALL_SCOPES.split(","),
            "clientId": "ai-client-1",
            "status": "active",
            "createdAt": "2026-12-29T10:00:00Z",
        },
    )


def make_app(store: InMemoryBffCosmosStore, verifier, **overrides: Any):
    media_store = overrides.pop("media_store", InMemoryMediaBlobStore())
    return create_bff_application(
        {**PROD, **overrides},
        store=store,
        media_store=media_store,
        authentication=BffAuthentication(verifier=verifier),
    )


async def test_contributor_responses_use_allowlisted_dtos_without_internal_fields() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    created = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, bearer(token()), b'{"text":"DTO memory"}')
    )
    assert created.status_code == 201
    payload = json.loads(created.text)
    assert "_etag" not in payload
    assert "embedding" not in payload
    memory_id = payload["id"]
    fetched = await app.handlers.contributor_memory_item(
        BffHttpRequest("GET", f"{path}/{memory_id}", bearer(token()))
    )
    assert fetched.status_code == 200
    assert "_etag" not in json.loads(fetched.text)
    assert fetched.headers["ETag"]
    searched = await app.handlers.contributor_memories_collection(
        BffHttpRequest("GET", f"{path}?q=DTO", bearer(token()))
    )
    assert searched.status_code == 200
    items = json.loads(searched.text)["items"]
    assert items and "_etag" not in items[0]


async def test_search_uses_bounded_store_query_not_whole_crud_listing() -> None:
    class CountingStore(InMemoryBffCosmosStore):
        def __init__(self) -> None:
            super().__init__()
            self.list_memories_calls = 0
            self.queries: list[MemoryCollectionQuery] = []

        async def list_async(self, entity: str, filters: dict[str, str]):
            if entity == "memories":
                self.list_memories_calls += 1
            return await super().list_async(entity, filters)

        async def query_memories_async(self, query: MemoryCollectionQuery):
            self.queries.append(query)
            return await super().query_memories_async(query)

    store = CountingStore()
    await seed(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    for text, tag, date in [
        ("Lake day one", "lake", "2026-01-02"),
        ("Lake day two", "lake", "2026-01-03"),
        ("Garden day", "garden", "2026-01-04"),
    ]:
        created = await app.handlers.contributor_memories_collection(
            BffHttpRequest(
                "POST",
                path,
                bearer(token()),
                json.dumps({"text": text, "tags": [tag], "date": date}).encode(),
            )
        )
        assert created.status_code == 201
    store.queries.clear()
    response = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?q=lake&tag=lake&from=2026-01-01&to=2026-01-31&limit=1",
            bearer(token()),
        )
    )
    assert response.status_code == 200
    body = json.loads(response.text)
    assert body["total"] == 2
    assert len(body["items"]) == 1
    assert body["hasMore"] is True
    assert store.list_memories_calls == 0
    assert store.queries and store.queries[-1].limit == 1
    assert store.queries[-1].search_text == "lake"
    assert store.queries[-1].tag_filter == "lake"


async def test_distributed_rate_limit_is_shared_between_app_instances() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture()
    app_one = make_app(store, verifier)
    app_two = make_app(store, verifier)
    app_one.contributor.resolve()._rate = ContributorRateLimiter(1, 60, store=store)
    app_two.contributor.resolve()._rate = ContributorRateLimiter(1, 60, store=store)
    first = await app_one.handlers.contributor_chronicles(
        BffHttpRequest("GET", "https://api.test/api/v1/chronicles", bearer(token()))
    )
    assert first.status_code == 200
    second = await app_two.handlers.contributor_chronicles(
        BffHttpRequest("GET", "https://api.test/api/v1/chronicles", bearer(token()))
    )
    assert second.status_code == 429
    assert await store.list_async("rateLimits", {}) != []


async def test_transcript_rejects_missing_wrong_stale_and_cross_resource_media() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    created = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, bearer(token()), b'{"text":"Voice memory"}')
    )
    memory = json.loads(created.text)
    memory_id = memory["id"]
    transcript_path = f"{path}/{memory_id}/transcript"
    hash_a = "a" * 64
    hash_b = "b" * 64

    no_media = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token()),
            json.dumps({"text": "Transcript", "mediaContentHash": hash_a}).encode(),
        )
    )
    assert no_media.status_code == 422

    memory_doc = await store.find_async("memories", memory_id, "c1")
    assert memory_doc is not None
    memory_doc["audioMedia"] = {
        "container": "voice-notes",
        "blobName": f"{memory_id}/{hash_a}.mp3",
        "contentType": "audio/mpeg",
        "contentHash": hash_a,
    }
    await store.upsert_async("memories", memory_doc)
    missing_hash = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token()),
            json.dumps({"text": "Transcript"}).encode(),
        )
    )
    assert missing_hash.status_code == 422
    wrong_hash = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token()),
            json.dumps({"text": "Transcript", "mediaContentHash": hash_b}).encode(),
        )
    )
    assert wrong_hash.status_code == 409
    cross_resource = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token()),
            json.dumps(
                {
                    "text": "Transcript",
                    "mediaContentHash": hash_a,
                    "memoryId": "other-memory",
                }
            ).encode(),
        )
    )
    assert cross_resource.status_code == 422
    stale_version = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token()),
            json.dumps(
                {
                    "text": "Transcript",
                    "mediaContentHash": hash_a,
                    "mediaVersion": "stale-version",
                }
            ).encode(),
        )
    )
    assert stale_version.status_code == 409
    stored = await store.find_versioned_async("memories", memory_id, "c1")
    assert stored is not None
    accepted = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token()),
            json.dumps(
                {
                    "text": "Transcript",
                    "mediaContentHash": hash_a,
                    "mediaVersion": stored.version,
                }
            ).encode(),
        )
    )
    assert accepted.status_code == 201
    assert json.loads(accepted.text)["mediaContentHash"] == hash_a


async def test_mcp_preserves_request_ids_negotiates_version_and_surfaces_etags() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)

    def rpc(method: str, params: Any = None, request_id: Any = 7) -> BffHttpRequest:
        payload = {"jsonrpc": "2.0", "method": method}
        if request_id is not None:
            payload["id"] = request_id
        if params is not None:
            payload["params"] = params
        return BffHttpRequest(
            "POST",
            "https://api.test/api/mcp",
            {"Authorization": f"Bearer {token()}", "Content-Type": "application/json"},
            json.dumps(payload).encode(),
        )

    initialize = await app.handlers.mcp_handler(
        rpc("initialize", {"protocolVersion": "2025-03-26"}, "init-1")
    )
    init_body = json.loads(initialize.text)
    assert init_body["id"] == "init-1"
    assert init_body["result"]["protocolVersion"] == "2025-03-26"
    notification = await app.handlers.mcp_handler(rpc("notifications/initialized", request_id=None))
    assert notification.status_code == 202
    assert notification.body == b""
    unsupported = await app.handlers.mcp_handler(
        BffHttpRequest(
            "POST",
            "https://api.test/api/mcp",
            {
                "Authorization": f"Bearer {token()}",
                "Content-Type": "application/json",
                "MCP-Protocol-Version": "1999-01-01",
            },
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}).encode(),
        )
    )
    assert json.loads(unsupported.text)["id"] == 3
    assert "error" in json.loads(unsupported.text)

    tool_error = await app.handlers.mcp_handler(
        rpc(
            "tools/call",
            {"name": "create_memory", "arguments": {"chronicleId": "c1", "text": "x"}},
            "tool-error-id",
        )
    )
    error_body = json.loads(tool_error.text)
    assert error_body["id"] == "tool-error-id"
    assert error_body["result"]["isError"] is True

    denied = await app.handlers.mcp_handler(
        rpc(
            "tools/call",
            {
                "name": "create_memory",
                "arguments": {
                    "chronicleId": "c1",
                    "text": "MCP etag memory",
                    "confirm": True,
                },
            },
            "create-id",
        )
    )
    create_body = json.loads(denied.text)
    assert create_body["id"] == "create-id"
    created = create_body["result"]["structuredContent"]
    assert created["etag"]
    fetched = await app.handlers.mcp_handler(
        rpc(
            "tools/call",
            {
                "name": "get_memory",
                "arguments": {"chronicleId": "c1", "memoryId": created["id"]},
            },
            "get-id",
        )
    )
    fetched_data = json.loads(fetched.text)
    assert fetched_data["id"] == "get-id"
    assert fetched_data["result"]["structuredContent"]["etag"] == created["etag"]
    conflict = await app.handlers.mcp_handler(
        rpc(
            "tools/call",
            {
                "name": "update_memory",
                "arguments": {
                    "chronicleId": "c1",
                    "memoryId": created["id"],
                    "etag": "stale-etag",
                    "text": "Should conflict",
                    "confirm": True,
                },
            },
            "conflict-id",
        )
    )
    assert json.loads(conflict.text)["id"] == "conflict-id"
    assert json.loads(conflict.text)["result"]["isError"] is True
    updated = await app.handlers.mcp_handler(
        rpc(
            "tools/call",
            {
                "name": "update_memory",
                "arguments": {
                    "chronicleId": "c1",
                    "memoryId": created["id"],
                    "etag": created["etag"],
                    "text": "MCP updated",
                    "confirm": True,
                },
            },
            "update-id",
        )
    )
    updated_data = json.loads(updated.text)
    assert updated_data["id"] == "update-id"
    assert updated_data["result"]["structuredContent"]["etag"] != created["etag"]


async def test_cors_exposes_etag_and_media_supports_private_range_requests() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture()
    blobs = InMemoryMediaBlobStore()
    app = make_app(store, verifier, media_store=blobs)
    preflight = await app.handlers.contributor_chronicles(
        BffHttpRequest(
            "OPTIONS",
            "https://api.test/api/v1/chronicles",
            {
                "Origin": "https://web.example",
                "Access-Control-Request-Headers": "Authorization, If-Match",
            },
        )
    )
    assert preflight.headers["Access-Control-Allow-Origin"] == "https://web.example"
    assert "ETag" in preflight.headers["Access-Control-Expose-Headers"]
    denied_origin = await app.handlers.contributor_chronicles(
        BffHttpRequest(
            "OPTIONS",
            "https://api.test/api/v1/chronicles",
            {"Origin": "https://evil.example"},
        )
    )
    assert "Access-Control-Allow-Origin" not in denied_origin.headers

    await blobs.upload_blob_async("voice-notes", "m1/hash.mp3", b"0123456789", "audio/mpeg")
    await store.upsert_async(
        "memories",
        MemoryDocument(
            id="m1",
            household_id="h1",
            chronicle_id="c1",
            contributor_id="contrib-1",
            text="Media",
            body="Media",
            audio_media={
                "container": "voice-notes",
                "blobName": "m1/hash.mp3",
                "contentType": "audio/mpeg",
            },
        ).to_dict(),
    )
    media_path = "https://api.test/api/v1/chronicles/c1/memories/m1/media?kind=voice"
    partial = await app.handlers.contributor_memory_media(
        BffHttpRequest("GET", media_path, bearer(token(), **{"Range": "bytes=2-5"}))
    )
    assert partial.status_code == 206
    assert partial.body == b"2345"
    assert partial.headers["Content-Range"] == "bytes 2-5/10"
    assert partial.headers["Accept-Ranges"] == "bytes"
    invalid_range = await app.handlers.contributor_memory_media(
        BffHttpRequest("GET", media_path, bearer(token(), **{"Range": "bytes=99-100"}))
    )
    assert invalid_range.status_code == 416
    denied_media = await app.handlers.contributor_memory_media(BffHttpRequest("GET", media_path))
    assert denied_media.status_code == 401
