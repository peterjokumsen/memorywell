"""Regression tests for BYOAI authorization and data-integrity remediation."""

from __future__ import annotations

import asyncio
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
from memorywell_core.media import InMemoryMediaBlobStore
from memorywell_core.persistence import MemoryDocument, Uuid5

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
AUDIENCE = "api-client-123"
PROD = {"DEPLOYMENT_ENVIRONMENT": "prod", "DEV_SYNTHETIC_USERS_ENABLED": "false"}
ALL_API_SCOPES = [
    "memory.read",
    "memory.write",
    "media.read",
    "media.write",
    "transcript.write",
]
ALL_SCOPES = ",".join(ALL_API_SCOPES)
ALL_TOKEN_SCOPES = " ".join(ALL_API_SCOPES)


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

    def token(
        subject: str = "subject-1",
        scopes: str = ALL_TOKEN_SCOPES,
        client_id: str = "ai-client-1",
        *,
        issuer: str = ISSUER,
        expired: bool = False,
    ) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": issuer,
                "aud": AUDIENCE,
                "sub": subject,
                "tid": "tenant-123",
                "iat": now - 10,
                "exp": now - 60 if expired else now + 300,
                "scp": scopes,
                "name": "Nana",
                "azp": client_id,
            },
            private,
            algorithm="RS256",
            headers={"kid": "key-1"},
        )

    return token, verifier


def bearer(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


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


def image_bytes() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), (20, 140, 200)).save(output, format="PNG")
    return output.getvalue()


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
            "id": "contrib-observer",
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
    subject: str = "subject-1",
    client_id: str = "ai-client-1",
    scopes: list[str] | None = None,
    *,
    chronicle_id: str = "c1",
    household_id: str = "h1",
    grant_id: str | None = None,
    status: str = "active",
    expires_at: str | None = None,
    provider: str = ISSUER,
) -> dict[str, Any]:
    identifier = grant_id or f"grant-{subject}-{client_id}"
    grant = {
        "id": identifier,
        "userId": subject,
        "identityProvider": provider,
        "householdId": household_id,
        "chronicleId": chronicle_id,
        "scopes": list(scopes or ALL_API_SCOPES),
        "clientId": client_id,
        "status": status,
        "createdAt": "2026-12-29T10:00:00Z",
        "revokedAt": None,
        "expiresAt": expires_at,
    }
    await store.upsert_async("integrationGrants", grant)
    return grant


def make_app(store: InMemoryBffCosmosStore, verifier):
    return create_bff_application(
        {**PROD, "INTEGRATION_ALLOWED_SCOPES": ALL_SCOPES},
        store=store,
        authentication=BffAuthentication(verifier=verifier),
    )


async def test_client_bound_grants_isolate_consent_revocation_expiry_and_downgrade() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, client_id="client-a", grant_id="grant-a")
    await add_grant(store, client_id="client-b", grant_id="grant-b")
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"

    client_a = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, bearer(token(client_id="client-a")), b'{"text":"A"}')
    )
    assert client_a.status_code == 201
    wrong_client = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, bearer(token(client_id="client-c")), b'{"text":"C"}')
    )
    assert wrong_client.status_code == 403
    wrong_scope = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            path,
            bearer(token(scopes="memory.write", client_id="client-a")),
        )
    )
    assert wrong_scope.status_code == 403
    wrong_provider = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            path,
            bearer(token(issuer="https://other.example/v2.0", client_id="client-a")),
        )
    )
    assert wrong_provider.status_code == 401
    expired = await app.handlers.contributor_memories_collection(
        BffHttpRequest("GET", path, bearer(token(client_id="client-a", expired=True)))
    )
    assert expired.status_code == 401

    grant_a = await store.find_async("integrationGrants", "grant-a", "subject-1")
    assert grant_a is not None
    await store.upsert_async(
        "integrationGrants",
        {
            **grant_a,
            "status": "revoked",
            "revokedAt": "2026-12-29T12:00:00Z",
        },
    )
    revoked = await app.handlers.contributor_memories_collection(
        BffHttpRequest("GET", path, bearer(token(client_id="client-a")))
    )
    assert revoked.status_code == 403
    still_allowed = await app.handlers.contributor_memories_collection(
        BffHttpRequest("GET", path, bearer(token(client_id="client-b")))
    )
    assert still_allowed.status_code == 200

    await add_grant(
        store,
        subject="subject-2",
        client_id="client-b",
        scopes=["memory.read", "memory.write"],
        grant_id="grant-2b",
    )
    created_sam = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            path,
            bearer(token("subject-2", client_id="client-b")),
            b'{"text":"Sam memory"}',
        )
    )
    assert created_sam.status_code == 201
    memory = json.loads(created_sam.text)
    contributor = await store.find_async("contributors", "contrib-2", "h1")
    assert contributor is not None
    contributor["role"] = "Observer"
    await store.upsert_async("contributors", contributor)
    downgraded = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            f"{path}/{memory['id']}",
            bearer(
                token("subject-2", client_id="client-b"),
                **{"If-Match": created_sam.headers["ETag"], "Idempotency-Key": "downgrade-1"},
            ),
            b'{"text":"Denied"}',
        )
    )
    assert downgraded.status_code == 403

    await add_grant(
        store,
        subject="subject-2",
        client_id="client-b",
        scopes=["memory.read", "memory.write"],
        grant_id="grant-2b",
        expires_at="2020-01-01T00:00:00Z",
    )
    expired_grant = await app.handlers.contributor_memories_collection(
        BffHttpRequest("GET", path, bearer(token("subject-2", client_id="client-b")))
    )
    assert expired_grant.status_code == 403


async def test_replay_reauthorizes_and_transcript_replay_finds_transcript() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    headers = bearer(token(), **{"Idempotency-Key": "create-replay-1"})
    created = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"Replay target"}')
    )
    assert created.status_code == 201
    memory = json.loads(created.text)
    transcript_path = f"{path}/{memory['id']}/transcript"
    transcript = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token(), **{"Idempotency-Key": "transcript-replay-1"}),
            b'{"text":"Optional transcript"}',
        )
    )
    assert transcript.status_code == 201
    transcript_id = json.loads(transcript.text)["id"]
    transcript_replay = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token(), **{"Idempotency-Key": "transcript-replay-1"}),
            b'{"text":"Optional transcript"}',
        )
    )
    assert transcript_replay.status_code == 201
    assert json.loads(transcript_replay.text)["id"] == transcript_id
    assert transcript_replay.headers["ETag"]

    memory_doc = await store.find_async("memories", memory["id"], "c1")
    assert memory_doc is not None
    memory_doc["isDeleted"] = True
    memory_doc["deletedAt"] = "2026-12-29T12:00:00Z"
    await store.upsert_async("memories", memory_doc)
    deleted_replay = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"Replay target"}')
    )
    assert deleted_replay.status_code == 404

    grant = await store.find_async("integrationGrants", "grant-subject-1-ai-client-1", "subject-1")
    assert grant is not None
    grant["status"] = "revoked"
    grant["revokedAt"] = "2026-12-29T12:00:00Z"
    await store.upsert_async("integrationGrants", grant)
    revoked_replay = await app.handlers.contributor_memory_transcript(
        BffHttpRequest(
            "POST",
            transcript_path,
            bearer(token(), **{"Idempotency-Key": "transcript-replay-1"}),
            b'{"text":"Optional transcript"}',
        )
    )
    assert revoked_replay.status_code == 403


async def test_audit_failure_keeps_durable_idempotency_and_retry_recovers() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    original_upsert = store.upsert_async
    fail_audit = {"value": True}

    async def flaky_upsert(container: str, document: dict[str, Any]) -> None:
        if container == "auditEvents" and fail_audit["value"]:
            fail_audit["value"] = False
            raise RuntimeError("audit unavailable")
        await original_upsert(container, document)

    store.upsert_async = flaky_upsert  # type: ignore[method-assign]
    path = "https://api.test/api/v1/chronicles/c1/memories"
    headers = bearer(token(), **{"Idempotency-Key": "audit-recovery"})
    first = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"Durable memory"}')
    )
    assert first.status_code == 500
    memories = await store.list_async("memories", {"chronicleId": "c1"})
    assert len(memories) == 1
    completed = await store.find_async("idempotencyKeys", "missing", "subject-1")
    assert completed is None
    all_keys = await store.list_async("idempotencyKeys", {"userId": "subject-1"})
    assert len(all_keys) == 1 and all_keys[0]["status"] == "completed"

    retry = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"Durable memory"}')
    )
    assert retry.status_code == 201
    assert json.loads(retry.text)["id"] == memories[0]["id"]
    assert len(await store.list_async("memories", {"chronicleId": "c1"})) == 1
    audit = await store.list_async("auditEvents", {"householdId": "h1"})
    assert any(item["operation"] == "memories.create.replay" for item in audit)


async def test_stale_pending_idempotency_recovery_and_concurrent_duplicate_requests() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    first = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            path,
            bearer(token(), **{"Idempotency-Key": "concurrent-key"}),
            b'{"text":"One"}',
        )
    )
    assert first.status_code == 201
    concurrent = await asyncio.gather(
        *(
            app.handlers.contributor_memories_collection(
                BffHttpRequest(
                    "POST",
                    path,
                    bearer(token(), **{"Idempotency-Key": "concurrent-key"}),
                    b'{"text":"One"}',
                )
            )
            for _ in range(3)
        )
    )
    assert all(response.status_code in {201, 409} for response in concurrent)
    assert len(await store.list_async("memories", {"chronicleId": "c1"})) == 1

    stale_doc_id = str(
        Uuid5.create(f"idempotency|{ISSUER.lower()}|subject-1|ai-client-1|stale-key")
    )
    import hashlib

    stale_digest = hashlib.sha256(
        json.dumps(
            {
                "operation": "memories.create",
                "body": {"chronicleId": "c1", "text": "Recovered"},
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    await store.upsert_async(
        "idempotencyKeys",
        {
            "id": stale_doc_id,
            "userId": "subject-1",
            "key": "stale-key",
            "operation": "memories.create",
            "requestDigest": stale_digest,
            "status": "pending",
            "createdAt": "2026-01-01T00:00:00.0000000+00:00",
        },
    )
    recovered = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            path,
            bearer(token(), **{"Idempotency-Key": "stale-key"}),
            b'{"text":"Recovered"}',
        )
    )
    assert recovered.status_code == 201


async def test_media_requires_both_scopes_grants_and_target_authorization_without_orphans() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    await store.upsert_async(
        "memories",
        MemoryDocument(
            id="m1",
            household_id="h1",
            chronicle_id="c1",
            contributor_id="contrib-1",
            text="Original",
            body="Original",
        ).to_dict(),
    )
    token, verifier = token_fixture()
    from memorywell_bff.application import create_bff_application as _create

    app = _create(
        {**PROD, "INTEGRATION_ALLOWED_SCOPES": ALL_SCOPES},
        store=store,
        media_store=blobs,
        authentication=BffAuthentication(verifier=verifier),
    )
    await add_grant(store, scopes=["media.write"], grant_id="media-only")
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    media_path = "https://api.test/api/v1/chronicles/c1/memories/m1/media"
    denied = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            media_path,
            bearer(token(), **{"Content-Type": content_type}),
            body,
        )
    )
    assert denied.status_code == 403
    assert blobs._blobs == {}

    await add_grant(store, scopes=ALL_API_SCOPES, grant_id="full-grant")
    no_memory_scope = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            media_path,
            bearer(token(scopes="media.write"), **{"Content-Type": content_type}),
            body,
        )
    )
    assert no_memory_scope.status_code == 403
    assert blobs._blobs == {}

    downgrade_store = InMemoryBffCosmosStore()
    await seed(downgrade_store)
    await add_grant(downgrade_store)
    await downgrade_store.upsert_async(
        "memories",
        MemoryDocument(
            id="m1",
            household_id="h1",
            chronicle_id="c1",
            contributor_id="contrib-1",
            text="Original",
            body="Original",
        ).to_dict(),
    )

    async def replace_conflict(store_self, entity, document, expected_version):
        if entity == "memories":
            current = await store_self.find_async("contributors", "contrib-1", "h1")
            assert current is not None
            current["role"] = "Observer"
            await store_self.upsert_async("contributors", current)
            return None
        return await InMemoryBffCosmosStore.replace_if_version_async(
            store_self, entity, document, expected_version
        )

    downgrade_store.replace_if_version_async = replace_conflict.__get__(  # type: ignore[method-assign]
        downgrade_store, InMemoryBffCosmosStore
    )
    downgrade_blobs = InMemoryMediaBlobStore()
    downgrade_app = _create(
        {**PROD, "INTEGRATION_ALLOWED_SCOPES": ALL_SCOPES},
        store=downgrade_store,
        media_store=downgrade_blobs,
        authentication=BffAuthentication(verifier=verifier),
    )
    downgraded = await downgrade_app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            media_path,
            bearer(token(), **{"Content-Type": content_type}),
            body,
        )
    )
    assert downgraded.status_code == 403
    assert downgrade_blobs._blobs == {}
    stored = await downgrade_store.find_async("memories", "m1", "c1")
    assert stored is not None
    assert stored.get("photoMedia") is None


async def test_manual_upload_denied_without_writing_blob() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    app = create_bff_application(
        {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"},
        store=store,
        media_store=blobs,
    )
    await store.upsert_async(
        "memories",
        MemoryDocument(
            id="m1",
            household_id="h1",
            chronicle_id="c1",
            contributor_id="contrib-1",
            text="Original",
            body="Original",
        ).to_dict(),
    )
    import base64

    observer = {
        "x-ms-client-principal": base64.b64encode(
            json.dumps(
                {"identityProvider": ISSUER, "userId": "subject-3", "userDetails": "Olive"}
            ).encode()
        ).decode()
    }
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    denied = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "https://api.test/api/uploads",
            {"Content-Type": content_type, **observer},
            body,
        )
    )
    assert denied.status_code == 403
    assert blobs._blobs == {}
