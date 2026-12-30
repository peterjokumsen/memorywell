import io
import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from PIL import Image

from memorywell_bff.application import create_bff_application
from memorywell_bff.auth import BffAuthentication
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.auth import AccessTokenVerifier, EntraAuthSettings, JwksKeyProvider

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
AUDIENCE = "api-client-123"
PROD = {"DEPLOYMENT_ENVIRONMENT": "prod", "DEV_SYNTHETIC_USERS_ENABLED": "false"}
ALL_API_SCOPES = "memory.read memory.write media.read media.write transcript.write"


def make_token_provider():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk.update({"kid": "key-1", "use": "sig", "alg": "RS256"})

    def fetcher(_uri: str) -> dict[str, Any]:
        return {"keys": [jwk]}

    verifier = AccessTokenVerifier(
        EntraAuthSettings(issuer=ISSUER, audience=AUDIENCE, tenant_id="tenant-123"),
        key_provider=JwksKeyProvider("https://issuer.test/keys", fetcher=fetcher),
    )

    def token(
        subject: str = "subject-1",
        scopes: str = ALL_API_SCOPES,
        *,
        expired: bool = False,
    ) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": ISSUER,
                "aud": AUDIENCE,
                "sub": subject,
                "tid": "tenant-123",
                "iat": now - 10,
                "exp": now - 60 if expired else now + 300,
                "scp": scopes,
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
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h2", "name": "Other"})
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
            "canonicalRelation": "Grandmother",
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-2",
            "householdId": "h1",
            "userId": "subject-2",
            "name": "Sam",
            "role": "Full Contributor",
            "identityProvider": ISSUER,
            "displayAlias": {"c1": "Uncle Sam"},
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-3",
            "householdId": "h1",
            "userId": "subject-3",
            "name": "Olive",
            "role": "Observer",
            "identityProvider": ISSUER,
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-other",
            "householdId": "h2",
            "userId": "subject-other",
            "name": "Other",
            "role": "Owner",
            "identityProvider": ISSUER,
        },
    )


async def add_grant(
    store: InMemoryBffCosmosStore,
    subject: str,
    chronicle_id: str,
    household_id: str,
    scopes: list[str],
    grant_id: str = "grant-1",
    *,
    status: str = "active",
    expires_at: str | None = None,
) -> None:
    await store.upsert_async(
        "integrationGrants",
        {
            "id": grant_id,
            "userId": subject,
            "identityProvider": ISSUER,
            "householdId": household_id,
            "chronicleId": chronicle_id,
            "scopes": scopes,
            "clientId": "ai-client-1",
            "status": status,
            "createdAt": "2026-12-29T10:00:00Z",
            "revokedAt": None,
            "expiresAt": expires_at,
        },
    )


def make_app(store: InMemoryBffCosmosStore, token, verifier):
    return create_bff_application(
        PROD,
        store=store,
        authentication=BffAuthentication(verifier=verifier),
    )


def image_bytes() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), (20, 140, 200)).save(output, format="PNG")
    return output.getvalue()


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


async def test_create_memory_uses_grant_audit_etag_and_idempotency() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    body = {
        "text": "A memory from the lake",
        "date": "1995-04-18",
        "topic": "family",
        "milestone": "first",
        "tags": ["family", "lake"],
        "isPrivate": True,
    }
    first = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token(), **{"Idempotency-Key": "create-1", "X-Request-Id": "req-1"}),
            json.dumps(body).encode(),
        )
    )
    assert first.status_code == 201
    saved = json.loads(first.text)
    assert saved["text"] == body["text"]
    assert saved["date"] == "1995-04-18"
    assert saved["topic"] == "family"
    assert saved["milestoneChapter"] == "first"
    assert saved["tags"] == ["family", "lake"]
    assert saved["isPrivate"] is True
    assert saved["contributorId"] == "contrib-1"
    assert saved["authorAlias"] == "Nana"
    assert saved["authorRelation"] == "Grandmother"
    assert saved["source"] == "contributor-api"
    assert first.headers["ETag"]
    assert first.headers["X-Request-Id"] == "req-1"

    replay = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token(), **{"Idempotency-Key": "create-1"}),
            json.dumps(body).encode(),
        )
    )
    assert replay.status_code == 201
    assert json.loads(replay.text)["id"] == saved["id"]
    assert len(await store.list_async("memories", {"chronicleId": "c1"})) == 1

    conflict = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token(), **{"Idempotency-Key": "create-1"}),
            json.dumps({**body, "text": "different"}).encode(),
        )
    )
    assert conflict.status_code == 409

    forbidden = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token()),
            json.dumps({**body, "contributorId": "contrib-2"}).encode(),
        )
    )
    assert forbidden.status_code == 403
    invalid = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token()),
            json.dumps({**body, "text": 123, "unknown": True}).encode(),
        )
    )
    assert invalid.status_code == 422

    audit = await store.list_async("auditEvents", {"householdId": "h1"})
    assert audit
    serialized = json.dumps(audit)
    assert "A memory from the lake" not in serialized
    assert token() not in serialized
    assert "Authorization" not in serialized
    assert any(item["operation"] == "memories.create" for item in audit)


async def test_search_visibility_scopes_and_pagination_are_bounded() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    await add_grant(store, "subject-2", "c1", "h1", ["memory.read", "memory.write"], "grant-2")
    await add_grant(store, "subject-3", "c1", "h1", ["memory.read"], "grant-3")
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    for _index, (subject, text, tags, date) in enumerate(
        [
            ("subject-1", "lake summer memory", ["lake"], "2026-01-02"),
            ("subject-1", "bedtime story", ["books"], "2026-01-03"),
            ("subject-2", "baked cookies", ["lake"], "2026-01-04"),
        ]
    ):
        created = await app.handlers.contributor_memories_collection(
            BffHttpRequest(
                "POST",
                "https://api.test/api/v1/chronicles/c1/memories",
                bearer(token(subject)),
                json.dumps({"text": text, "tags": tags, "date": date}).encode(),
            )
        )
        assert created.status_code == 201
    # Full contributor sees only own memories.
    owner_search = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles/c1/memories?q=lake&tag=lake&from=2026-01-01&to=2026-01-31&limit=1",
            bearer(token("subject-2")),
        )
    )
    assert owner_search.status_code == 200
    payload = json.loads(owner_search.text)
    assert payload["total"] == 1
    assert payload["items"][0]["text"] == "baked cookies"
    assert payload["hasMore"] is False
    observer_search = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles/c1/memories?limit=10",
            bearer(token("subject-3")),
        )
    )
    assert observer_search.status_code == 200
    assert json.loads(observer_search.text)["total"] == 3
    invalid = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles/c1/memories?limit=1000",
            bearer(token()),
        )
    )
    assert invalid.status_code == 422
    missing_scope = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token("subject-1", "access_as_user")),
        )
    )
    assert missing_scope.status_code == 403
    cross = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles/c2/memories",
            bearer(token("subject-1")),
        )
    )
    assert cross.status_code == 403
    expired = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token("subject-1", expired=True)),
        )
    )
    assert expired.status_code == 401


async def test_update_requires_etag_checks_conflicts_and_revocation() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    await add_grant(store, "subject-2", "c1", "h1", ["memory.read", "memory.write"], "grant-2")
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    created = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token("subject-2")),
            json.dumps({"text": "Original text"}).encode(),
        )
    )
    memory = json.loads(created.text)
    etag = created.headers["ETag"]
    missing = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}",
            bearer(token("subject-2"), **{"Content-Type": "application/json"}),
            json.dumps({"text": "Updated"}).encode(),
        )
    )
    assert missing.status_code == 428
    stale = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}",
            bearer(token("subject-2"), **{"Content-Type": "application/json", "If-Match": '"old"'}),
            json.dumps({"text": "Updated"}).encode(),
        )
    )
    assert stale.status_code == 412
    updated = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}",
            bearer(
                token("subject-2"),
                **{
                    "Content-Type": "application/json",
                    "If-Match": etag,
                    "Idempotency-Key": "upd-1",
                },
            ),
            json.dumps({"text": "Updated", "tags": ["new"]}).encode(),
        )
    )
    assert updated.status_code == 200
    body = json.loads(updated.text)
    assert body["text"] == "Updated"
    assert body["body"] == "Updated"
    assert body["tags"] == ["new"]
    replay = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}",
            bearer(
                token("subject-2"),
                **{
                    "Content-Type": "application/json",
                    "If-Match": '"stale-on-replay"',
                    "Idempotency-Key": "upd-1",
                },
            ),
            json.dumps({"text": "Updated", "tags": ["new"]}).encode(),
        )
    )
    assert replay.status_code == 200
    assert json.loads(replay.text)["id"] == memory["id"]
    forbidden_private = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}",
            bearer(
                token("subject-2"),
                **{"Content-Type": "application/json", "If-Match": updated.headers["ETag"]},
            ),
            json.dumps({"isPrivate": True}).encode(),
        )
    )
    assert forbidden_private.status_code == 403
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split(), "grant-1")
    revoked = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}",
            bearer(
                token("subject-1"),
                **{"Content-Type": "application/json", "If-Match": updated.headers["ETag"]},
            ),
            json.dumps({"text": "owner edit"}).encode(),
        )
    )
    assert revoked.status_code == 200
    await store.upsert_async(
        "integrationGrants",
        {
            "id": "grant-1",
            "userId": "subject-1",
            "identityProvider": ISSUER,
            "householdId": "h1",
            "chronicleId": "c1",
            "scopes": ALL_API_SCOPES.split(),
            "status": "revoked",
            "revokedAt": "2026-12-29T12:00:00Z",
        },
    )
    denied = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "GET",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}",
            bearer(token("subject-1")),
        )
    )
    assert denied.status_code == 403


async def test_media_and_transcript_endpoints_validate_grants_and_idempotency() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    created = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token()),
            json.dumps({"text": "Media memory"}).encode(),
        )
    )
    memory = json.loads(created.text)
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", memory["id"]),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    uploaded = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/media",
            bearer(token(), **{"Content-Type": content_type, "Idempotency-Key": "media-1"}),
            body,
        )
    )
    assert uploaded.status_code == 200
    upload_payload = json.loads(uploaded.text)
    assert upload_payload["kind"] == "photo"
    assert upload_payload["status"] == "stored"
    replay = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/media",
            bearer(token(), **{"Content-Type": content_type, "Idempotency-Key": "media-1"}),
            body,
        )
    )
    assert replay.status_code == 200
    assert json.loads(replay.text)["blob_name"] == upload_payload["blob_name"]
    downloaded = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "GET",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/media?kind=photo&variant=display",
            bearer(token()),
        )
    )
    assert downloaded.status_code == 200
    assert downloaded.headers["Content-Type"] == "image/jpeg"
    audio_content_type, audio_body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", memory["id"]),
            ("kind", "voice"),
            ("file", ("voice.mp3", "audio/mpeg", b"ID3" + b"\x00" * 32)),
        ]
    )
    audio_uploaded = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/media",
            bearer(token(), **{"Content-Type": audio_content_type}),
            audio_body,
        )
    )
    assert audio_uploaded.status_code == 200
    media_hash = json.loads(audio_uploaded.text)["content_hash"]
    transcript_body = {
        "text": "Optional transcript",
        "language": "en",
        "durationSeconds": 12,
        "mediaContentHash": media_hash,
    }
    transcript = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/transcript",
            bearer(token(), **{"Content-Type": "application/json", "Idempotency-Key": "tr-1"}),
            json.dumps(transcript_body).encode(),
        )
    )
    assert transcript.status_code == 201
    stored_transcript = json.loads(transcript.text)
    assert stored_transcript["memoryId"] == memory["id"]
    assert stored_transcript["contributorId"] == "contrib-1"
    assert stored_transcript["text"] == "Optional transcript"
    duplicate = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/transcript",
            bearer(token(), **{"Content-Type": "application/json"}),
            json.dumps(transcript_body).encode(),
        )
    )
    assert duplicate.status_code == 200
    assert json.loads(duplicate.text)["id"] == stored_transcript["id"]
    export = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/transcript",
            bearer(token(), **{"Content-Type": "application/json"}),
            json.dumps({"text": "x" * 50001, "mediaContentHash": media_hash}).encode(),
        )
    )
    assert export.status_code == 422


async def test_list_chronicles_only_returns_granted_memberships_and_rate_limits() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ["memory.read"])
    await add_grant(store, "subject-other", "c2", "h2", ["memory.read"], "grant-other")
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    listed = await app.handlers.contributor_chronicles(
        BffHttpRequest("GET", "https://api.test/api/v1/chronicles", bearer(token()))
    )
    assert listed.status_code == 200
    payload = json.loads(listed.text)
    assert [item["id"] for item in payload["chronicles"]] == ["c1"]
    assert payload["chronicles"][0]["scopes"] == ["memory.read"]
    other = await app.handlers.contributor_chronicles(
        BffHttpRequest("GET", "https://api.test/api/v1/chronicles", bearer(token("subject-other")))
    )
    assert [item["id"] for item in json.loads(other.text)["chronicles"]] == ["c2"]
    app.contributor.resolve()._rate = __import__(
        "memorywell_bff.contributor_api", fromlist=["ContributorRateLimiter"]
    ).ContributorRateLimiter(1, 60)
    first = await app.handlers.contributor_chronicles(
        BffHttpRequest("GET", "https://api.test/api/v1/chronicles", bearer(token()))
    )
    assert first.status_code == 200
    second = await app.handlers.contributor_chronicles(
        BffHttpRequest("GET", "https://api.test/api/v1/chronicles", bearer(token()))
    )
    assert second.status_code == 429
    assert second.headers.get("Retry-After")


async def test_contributor_route_guards_options_and_malformed_paths() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    routes = [
        ("contributor_chronicles", "GET", "/api/v1/chronicles", 200),
        ("contributor_memories_collection", "GET", "/api/v1/chronicles/c1/memories", 200),
        ("contributor_memory_item", "GET", "/api/v1/chronicles/c1/memories/m1", 404),
        ("contributor_memory_media", "GET", "/api/v1/chronicles/c1/memories/m1/media", 404),
        (
            "contributor_memory_transcript",
            "POST",
            "/api/v1/chronicles/c1/memories/m1/transcript",
            404,
        ),
    ]
    for name, method, path, expected in routes:
        handler = getattr(app.handlers, name)
        assert (
            await handler(BffHttpRequest("OPTIONS", f"https://api.test{path}"))
        ).status_code == 204
        assert (await handler(BffHttpRequest(method, f"https://api.test{path}"))).status_code == 401
        assert (
            await handler(BffHttpRequest(method, f"https://api.test{path}", bearer(token())))
        ).status_code == expected
    app.handlers.contributor = None
    for name, method, path, _expected in routes:
        handler = getattr(app.handlers, name)
        assert (
            await handler(BffHttpRequest(method, f"https://api.test{path}", bearer(token())))
        ).status_code == 503


async def test_contributor_create_validation_errors_and_scope_denials() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    for body, expected in (
        (b"", 400),
        (b"{", 400),
        (b"[]", 400),
        (json.dumps({"date": "2026-01-01"}).encode(), 422),
        (json.dumps({"text": 1}).encode(), 422),
        (json.dumps({"text": "x" * 10001}).encode(), 422),
        (json.dumps({"text": "ok", "date": "bad"}).encode(), 422),
        (json.dumps({"text": "ok", "date": "2026-02-30"}).encode(), 422),
        (json.dumps({"text": "ok", "tags": "no"}).encode(), 422),
        (json.dumps({"text": "ok", "tags": ["x"] * 21}).encode(), 422),
        (json.dumps({"text": "ok", "tags": ["x" * 41]}).encode(), 422),
        (json.dumps({"text": "ok", "topic": 1}).encode(), 422),
        (json.dumps({"text": "ok", "topic": "x" * 101}).encode(), 422),
        (json.dumps({"text": "ok", "isPrivate": "yes"}).encode(), 422),
        (json.dumps({"text": "ok", "unknown": "x"}).encode(), 422),
        (json.dumps({"text": "ok", "id": "caller"}).encode(), 403),
    ):
        result = await app.handlers.contributor_memories_collection(
            BffHttpRequest("POST", path, bearer(token()), body)
        )
        assert result.status_code == expected, (body, result.status_code, result.text)
    invalid_key = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST", path, bearer(token(), **{"Idempotency-Key": "bad key!"}), b'{"text":"ok"}'
        )
    )
    assert invalid_key.status_code == 422
    no_write = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, bearer(token("subject-1", "memory.read")), b'{"text":"ok"}')
    )
    assert no_write.status_code == 403
    missing_chronicle = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/missing/memories",
            bearer(token()),
            b'{"text":"ok"}',
        )
    )
    assert missing_chronicle.status_code == 404
    await store.upsert_async("chronicles", {"id": "c-broken", "householdId": " "})
    broken = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c-broken/memories",
            bearer(token()),
            b'{"text":"ok"}',
        )
    )
    assert broken.status_code == 404


async def test_contributor_memory_persistence_and_audit_failures(monkeypatch) -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    service = app.contributor.resolve()
    original_writer = service._memory_writer

    class FailingWriter:
        async def process_async(self, _request):
            raise RuntimeError("persist failed")

    service._memory_writer = FailingWriter()
    failed = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token(), **{"Idempotency-Key": "fail-1"}),
            b'{"text":"hello"}',
        )
    )
    assert failed.status_code == 500
    service._memory_writer = original_writer

    original_upsert = store.upsert_async

    async def failing_audit(container: str, document: dict[str, Any]) -> None:
        if container == "auditEvents":
            raise RuntimeError("audit down")
        await original_upsert(container, document)

    monkeypatch.setattr(store, "upsert_async", failing_audit)
    audit_failed = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token(), **{"Idempotency-Key": "audit-1"}),
            b'{"text":"hello"}',
        )
    )
    assert audit_failed.status_code == 500


async def test_contributor_idempotency_conflicts_and_missing_resources() -> None:
    from memorywell_bff.contributor_api import ContributorRateLimiter

    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    headers = bearer(token(), **{"Idempotency-Key": "same"})
    first = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"first"}')
    )
    assert first.status_code == 201
    conflict = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"changed"}')
    )
    assert conflict.status_code == 409
    malformed = await store.upsert_async(
        "idempotencyKeys",
        {
            "id": "other-pending",
            "userId": "subject-1",
            "requestDigest": "x",
            "status": "pending",
        },
    )
    assert malformed is None
    pending = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            path,
            bearer(token(), **{"Idempotency-Key": "same-2"}),
            b'{"text":"pending"}',
        )
    )
    assert pending.status_code in {201, 409}
    update = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"{path}/missing",
            bearer(token(), **{"If-Match": 'W/"x"'}),
            b'{"text":"updated"}',
        )
    )
    assert update.status_code == 404
    service = app.contributor.resolve()
    service._rate = ContributorRateLimiter(1, 60)
    first_after_limit = await app.handlers.contributor_memories_collection(
        BffHttpRequest("GET", path, bearer(token()))
    )
    assert first_after_limit.status_code == 200
    limited = await app.handlers.contributor_memories_collection(
        BffHttpRequest("GET", path, bearer(token()))
    )
    assert limited.status_code == 429
    limited_get = await app.handlers.contributor_memory_item(
        BffHttpRequest("GET", f"{path}/missing", bearer(token()))
    )
    assert limited_get.status_code == 429
    limited_media = await app.handlers.contributor_memory_media(
        BffHttpRequest("GET", f"{path}/missing/media", bearer(token()))
    )
    assert limited_media.status_code == 429


async def test_contributor_media_and_transcript_error_branches() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, "subject-1", "c1", "h1", ALL_API_SCOPES.split())
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    created = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            bearer(token()),
            b'{"text":"media target"}',
        )
    )
    memory = json.loads(created.text)
    media_path = f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/media"
    missing_file = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            media_path,
            bearer(token(), **{"Content-Type": "multipart/form-data; boundary=x"}),
            b"--x--\r\n",
        )
    )
    assert missing_file.status_code == 422
    mismatch_content, mismatch_body = await multipart(
        [
            ("chronicle_id", "wrong"),
            ("memory_id", memory["id"]),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    mismatched = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            media_path,
            bearer(token(), **{"Content-Type": mismatch_content}),
            mismatch_body,
        )
    )
    assert mismatched.status_code == 422
    read_media_denied = await app.handlers.contributor_memory_media(
        BffHttpRequest("GET", f"{media_path}?kind=photo", bearer(token("subject-1", "memory.read")))
    )
    assert read_media_denied.status_code == 403
    transcript_path = f"https://api.test/api/v1/chronicles/c1/memories/{memory['id']}/transcript"
    media_hash = "a" * 64
    memory_doc = await store.find_async("memories", memory["id"], "c1")
    assert memory_doc is not None
    memory_doc["audioMedia"] = {
        "container": "voice-notes",
        "blobName": f"{memory['id']}/{media_hash}.mp3",
        "contentType": "audio/mpeg",
        "contentHash": media_hash,
    }
    await store.upsert_async("memories", memory_doc)
    for payload, expected in (
        ({"text": "ok", "mediaContentHash": media_hash, "language": ""}, 422),
        ({"text": "ok", "mediaContentHash": media_hash, "source": ""}, 422),
        ({"text": "ok", "mediaContentHash": media_hash, "durationSeconds": True}, 422),
        ({"text": "ok", "mediaContentHash": media_hash, "durationSeconds": -1}, 422),
        ({"text": "ok", "mediaContentHash": media_hash, "durationSeconds": 999999}, 422),
        ({"text": "ok", "mediaContentHash": media_hash, "unknown": 1}, 422),
    ):
        result = await app.handlers.contributor_memory_transcript(
            BffHttpRequest("POST", transcript_path, bearer(token()), json.dumps(payload).encode())
        )
        assert result.status_code == expected, (payload, result.status_code)
    missing_transcript = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories/missing/transcript",
            bearer(token()),
            json.dumps({"text": "ok", "mediaContentHash": media_hash}).encode(),
        )
    )
    assert missing_transcript.status_code == 404
    missing_media = await app.handlers.contributor_memory_media(
        BffHttpRequest("GET", f"{media_path}?kind=photo", bearer(token()))
    )
    assert missing_media.status_code in {200, 404}


async def test_contributor_list_chronicles_skips_stale_grants_and_deleted_targets() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "integrationGrants",
        {
            "id": "stale-grant",
            "userId": "subject-1",
            "identityProvider": ISSUER,
            "householdId": "",
            "chronicleId": "",
            "scopes": "bad",
            "status": "active",
        },
    )
    await add_grant(store, "subject-1", "c1", "h1", ["memory.write"], "write-only")
    await add_grant(store, "subject-1", "c-deleted", "h1", ["memory.read"], "deleted")
    await store.upsert_async(
        "chronicles",
        {"id": "c-deleted", "householdId": "h1", "name": "Deleted", "isDeleted": True},
    )
    token, verifier = make_token_provider()
    app = make_app(store, token, verifier)
    result = await app.handlers.contributor_chronicles(
        BffHttpRequest("GET", "https://api.test/api/v1/chronicles", bearer(token()))
    )
    assert result.status_code == 200
    assert json.loads(result.text)["chronicles"] == []
