"""Regression tests for the post-#581 BYOAI residual findings."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import time
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from PIL import Image

from memorywell_bff.application import create_bff_application
from memorywell_bff.auth import BffAuthentication
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.auth import AccessTokenVerifier, EntraAuthSettings, JwksKeyProvider
from memorywell_core.media import InMemoryMediaBlobStore, MediaStorageService
from memorywell_core.persistence import Uuid5
from memorywell_core.security import AuthenticatedPrincipal

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
AUDIENCE = "api-client-123"
ALL_SCOPES = ["memory.read", "memory.write", "media.read", "media.write", "transcript.write"]
ALL_SCOPE_LIST = ",".join(ALL_SCOPES)
ALL_TOKEN_SCOPES = " ".join(ALL_SCOPES)
PROD = {
    "DEPLOYMENT_ENVIRONMENT": "prod",
    "DEV_SYNTHETIC_USERS_ENABLED": "false",
    "INTEGRATION_ALLOWED_SCOPES": ALL_SCOPE_LIST,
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

    def token(
        subject: str = "subject-1",
        client_id: str = "ai-client-1",
        scopes: str = ALL_TOKEN_SCOPES,
    ) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": ISSUER,
                "aud": AUDIENCE,
                "sub": subject,
                "tid": "tenant-123",
                "iat": now - 10,
                "exp": now + 300,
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


async def seed(store: InMemoryBffCosmosStore) -> None:
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h1", "name": "Second"})
    await store.upsert_async("chronicles", {"id": "c3", "householdId": "h2", "name": "Other"})
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "subject-1",
            "name": "Nana",
            "role": "Owner",
            "identityProvider": ISSUER,
            "displayAlias": {"c1": "Nana", "c2": "Nana"},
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
    *,
    client_id: str = "ai-client-1",
    chronicle_id: str = "c1",
    household_id: str = "h1",
    scopes: list[str] | None = None,
    grant_id: str | None = None,
    status: str = "active",
    subject: str = "subject-1",
) -> str:
    identifier = grant_id or f"grant-{client_id}-{chronicle_id}"
    await store.upsert_async(
        "integrationGrants",
        {
            "id": identifier,
            "userId": subject,
            "identityProvider": ISSUER,
            "householdId": household_id,
            "chronicleId": chronicle_id,
            "scopes": list(scopes or ALL_SCOPES),
            "clientId": client_id,
            "status": status,
            "createdAt": "2026-12-29T10:00:00Z",
            "revokedAt": "2026-12-30T10:00:00Z" if status == "revoked" else None,
            "expiresAt": None,
        },
    )
    return identifier


def make_app(store: InMemoryBffCosmosStore, verifier, blobs: Any | None = None):
    return create_bff_application(
        PROD,
        store=store,
        media_store=blobs or InMemoryMediaBlobStore(),
        authentication=BffAuthentication(verifier=verifier),
    )


def image_bytes(color: tuple[int, int, int] = (20, 140, 200)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(output, format="PNG")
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


def rpc_request(token: str, method: str, params: Any = None) -> BffHttpRequest:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        payload["params"] = params
    return BffHttpRequest(
        "POST",
        "https://api.test/api/mcp",
        bearer(token, **{"Content-Type": "application/json"}),
        json.dumps(payload).encode(),
    )


async def test_chronicle_discovery_is_client_bound_scoped_and_membership_checked() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(
        store,
        client_id="client-a",
        chronicle_id="c1",
        scopes=["memory.read", "media.read"],
        grant_id="grant-a",
    )
    await add_grant(
        store,
        client_id="client-b",
        chronicle_id="c2",
        scopes=["memory.read", "media.read"],
        grant_id="grant-b",
    )
    await add_grant(
        store,
        client_id="client-b",
        chronicle_id="c3",
        household_id="h1",
        scopes=["memory.read"],
        grant_id="grant-b-wrong-household",
    )
    token, verifier = token_fixture()
    app = make_app(store, verifier)

    rest_a = await app.handlers.contributor_chronicles(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles",
            bearer(token("subject-1", "client-a", "memory.read media.read")),
        )
    )
    assert rest_a.status_code == 200
    payload_a = json.loads(rest_a.text)
    assert payload_a["chronicles"] == [
        {"id": "c1", "name": "Mila", "householdId": "h1", "scopes": ["media.read", "memory.read"]}
    ]

    limited_a = await app.handlers.contributor_chronicles(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles",
            bearer(token("subject-1", "client-a", "memory.read")),
        )
    )
    assert json.loads(limited_a.text)["chronicles"][0]["scopes"] == ["memory.read"]

    mcp_a = await app.handlers.mcp_handler(
        rpc_request(
            token("subject-1", "client-a", "memory.read media.read"),
            "tools/call",
            {"name": "get_my_chronicles", "arguments": {}},
        )
    )
    mcp_payload = json.loads(mcp_a.text)["result"]["structuredContent"]["chronicles"]
    assert [item["id"] for item in mcp_payload] == ["c1"]
    assert mcp_payload[0]["scopes"] == ["media.read", "memory.read"]

    mcp_b = await app.handlers.mcp_handler(
        rpc_request(
            token("subject-1", "client-b", "memory.read media.read"),
            "tools/call",
            {"name": "get_my_chronicles", "arguments": {}},
        )
    )
    assert [
        item["id"] for item in json.loads(mcp_b.text)["result"]["structuredContent"]["chronicles"]
    ] == ["c2"]

    rest_b = await app.handlers.contributor_chronicles(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles",
            bearer(token("subject-1", "client-b", "memory.read media.read")),
        )
    )
    assert [item["id"] for item in json.loads(rest_b.text)["chronicles"]] == ["c2"]

    await add_grant(
        store,
        client_id="client-b",
        chronicle_id="c2",
        scopes=["memory.read", "media.read"],
        grant_id="grant-b",
        status="revoked",
    )
    revoked_rest = await app.handlers.contributor_chronicles(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles",
            bearer(token("subject-1", "client-b", "memory.read media.read")),
        )
    )
    assert json.loads(revoked_rest.text)["chronicles"] == []
    revoked_mcp = await app.handlers.mcp_handler(
        rpc_request(
            token("subject-1", "client-b", "memory.read media.read"),
            "tools/call",
            {"name": "get_my_chronicles", "arguments": {}},
        )
    )
    assert json.loads(revoked_mcp.text)["result"]["structuredContent"]["chronicles"] == []
    still_a = await app.handlers.contributor_chronicles(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/chronicles",
            bearer(token("subject-1", "client-a", "memory.read media.read")),
        )
    )
    assert [item["id"] for item in json.loads(still_a.text)["chronicles"]] == ["c1"]


class LinkFailingStore(InMemoryBffCosmosStore):
    def __init__(self) -> None:
        super().__init__()
        self.fail_memory_links = 0

    async def replace_if_version_async(self, entity, document, expected_version):
        if entity == "memories" and self.fail_memory_links > 0:
            self.fail_memory_links -= 1
            return None
        return await super().replace_if_version_async(entity, document, expected_version)


class FlakyIdempotencyStore(InMemoryBffCosmosStore):
    def __init__(self) -> None:
        super().__init__()
        self.fail_idempotency_completion = True
        self.stale_claim_owners: list[str] = []

    async def replace_if_version_async(self, entity, document, expected_version):
        if (
            entity == "idempotencyKeys"
            and document.get("status") == "pending"
            and document.get("recoveredAt")
            and isinstance(document.get("leaseOwner"), str)
        ):
            self.stale_claim_owners.append(document["leaseOwner"])
        if (
            entity == "idempotencyKeys"
            and document.get("status") == "completed"
            and self.fail_idempotency_completion
        ):
            self.fail_idempotency_completion = False
            raise RuntimeError("journal unavailable")
        return await super().replace_if_version_async(entity, document, expected_version)


async def create_memory(app, token: str, *, key: str | None = None) -> tuple[dict[str, Any], str]:
    headers = bearer(token, **{"Content-Type": "application/json"})
    if key:
        headers["Idempotency-Key"] = key
    response = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/chronicles/c1/memories",
            headers,
            b'{"text":"Seed memory"}',
        )
    )
    assert response.status_code == 201, response.text
    return json.loads(response.text), response.headers["ETag"]


async def patch_memory(
    app,
    token: str,
    path: str,
    body: bytes,
    *,
    if_match: str,
    idempotency_key: str | None = None,
):
    headers = {"Content-Type": "application/json", "If-Match": if_match}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return await app.handlers.contributor_memory_item(
        BffHttpRequest("PATCH", path, bearer(token, **headers), body)
    )


async def test_media_failure_cleanup_preserves_linked_and_concurrent_content() -> None:
    store = LinkFailingStore()
    await seed(store)
    await add_grant(store)
    blobs = InMemoryMediaBlobStore()
    token, verifier = token_fixture()
    app = make_app(store, verifier, blobs)
    memory, _ = await create_memory(app, token())
    memory_id = memory["id"]
    media_path = f"https://api.test/api/v1/chronicles/c1/memories/{memory_id}/media"
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", memory_id),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )

    first = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            media_path,
            bearer(token(), **{"Content-Type": content_type}),
            body,
        )
    )
    assert first.status_code == 200, first.text
    original_payload = json.loads(first.text)
    original_blobs = dict(blobs._blobs)
    assert len(original_blobs) == 3

    store.fail_memory_links = 5
    duplicate_failure = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            media_path,
            bearer(token(), **{"Content-Type": content_type}),
            body,
        )
    )
    assert duplicate_failure.status_code == 409
    assert dict(blobs._blobs) == original_blobs
    retrieved = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "GET",
            f"{media_path}?kind=photo&variant=display",
            bearer(token()),
        )
    )
    assert retrieved.status_code == 200
    assert original_payload["blob_name"].startswith(f"{memory_id}/")

    second_memory, _ = await create_memory(app, token())
    second_path = f"https://api.test/api/v1/chronicles/c1/memories/{second_memory['id']}/media"
    second_type, second_body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", second_memory["id"]),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    store.fail_memory_links = 5
    failed_new = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "POST",
            second_path,
            bearer(token(), **{"Content-Type": second_type}),
            second_body,
        )
    )
    assert failed_new.status_code == 409
    assert [name for name in blobs._blobs if name[1].startswith(second_memory["id"])]
    stored_second = await store.find_async("memories", second_memory["id"], "c1")
    assert stored_second is not None and stored_second.get("photoMedia") is None
    inaccessible = await app.handlers.contributor_memory_media(
        BffHttpRequest("GET", f"{second_path}?kind=photo", bearer(token()))
    )
    assert inaccessible.status_code == 404


async def test_media_concurrent_identical_uploads_one_succeeds_one_fails() -> None:
    store = LinkFailingStore()
    await seed(store)
    await add_grant(store)
    blobs = InMemoryMediaBlobStore()
    token, verifier = token_fixture()
    app = make_app(store, verifier, blobs)
    memory, _ = await create_memory(app, token())
    memory_id = memory["id"]
    media_path = f"https://api.test/api/v1/chronicles/c1/memories/{memory_id}/media"
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", memory_id),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    responses = await asyncio.gather(
        *(
            app.handlers.contributor_memory_media(
                BffHttpRequest(
                    "POST",
                    media_path,
                    bearer(token(), **{"Content-Type": content_type}),
                    body,
                )
            )
            for _ in range(2)
        )
    )
    assert [response.status_code for response in responses] == [200, 200]
    stored = await store.find_async("memories", memory_id, "c1")
    assert stored is not None
    assert stored.get("photoMedia", {}).get("blobName", "").startswith(f"{memory_id}/")
    assert len(blobs._blobs) == 3
    retrieved = await app.handlers.contributor_memory_media(
        BffHttpRequest(
            "GET",
            f"{media_path}?kind=photo&variant=original",
            bearer(token()),
        )
    )
    assert retrieved.status_code == 200


async def test_media_partial_derivative_failure_defers_cleanup_without_deleting() -> None:
    class PartialFailureBlobStore(InMemoryMediaBlobStore):
        def __init__(self) -> None:
            super().__init__()
            self.fail_thumbnail = True

        async def upload_blob_async(
            self,
            container,
            blob_name,
            data,
            content_type,
            metadata=None,
            overwrite=False,
        ):
            if self.fail_thumbnail and blob_name.endswith("thumbnail.jpg"):
                raise RuntimeError("thumbnail storage failed")
            return await super().upload_blob_async(
                container, blob_name, data, content_type, metadata, overwrite
            )

    blobs = PartialFailureBlobStore()
    service = MediaStorageService(blobs)
    photo = image_bytes()
    try:
        await service.store_media_async("m-partial", "photo.png", "image/png", photo)
    except RuntimeError:
        pass
    else:
        raise AssertionError("partial failure was not raised")
    assert ("photos", "m-partial/" + hashlib.sha256(photo).hexdigest() + ".png") in blobs._blobs
    assert len(blobs._blobs) == 2

    blobs.fail_thumbnail = False
    existing = await service.store_media_async("m-existing", "photo.png", "image/png", photo)
    thumbnail = existing.derived_blobs["thumbnail"]
    del blobs._blobs[("media-derived", thumbnail)]
    snapshot = dict(blobs._blobs)
    blobs.fail_thumbnail = True
    try:
        await service.store_media_async("m-existing", "photo.png", "image/png", photo)
    except RuntimeError:
        pass
    else:
        raise AssertionError("partial derivative failure was not raised")
    assert dict(blobs._blobs) == snapshot
    assert ("photos", existing.descriptor.blob_name) in blobs._blobs
    assert ("media-derived", existing.derived_blobs["display"]) in blobs._blobs


async def test_idempotency_stale_takeover_is_exclusive_and_worker_cannot_overwrite() -> None:
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    digest = hashlib.sha256(
        json.dumps(
            {"operation": "memories.create", "body": {"chronicleId": "c1", "text": "Takeover"}},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    doc_id = str(Uuid5.create(f"idempotency|{ISSUER.lower()}|subject-1|ai-client-1|stale-takeover"))
    await store.upsert_async(
        "idempotencyKeys",
        {
            "id": doc_id,
            "userId": "subject-1",
            "key": "stale-takeover",
            "operation": "memories.create",
            "requestDigest": digest,
            "status": "pending",
            "createdAt": "2020-01-01T00:00:00+00:00",
        },
    )
    responses = await asyncio.gather(
        *(
            app.handlers.contributor_memories_collection(
                BffHttpRequest(
                    "POST",
                    path,
                    bearer(token(), **{"Idempotency-Key": "stale-takeover"}),
                    b'{"text":"Takeover"}',
                )
            )
            for _ in range(2)
        )
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    assert len(store.stale_claim_owners) == 1
    assert len(await store.list_async("memories", {"chronicleId": "c1"})) == 1
    completed = await store.find_async("idempotencyKeys", doc_id, "subject-1")
    assert completed is not None and completed["status"] == "completed"

    service = app.contributor.resolve()
    principal = AuthenticatedPrincipal(
        "subject-1", "Nana", ISSUER, client_id="ai-client-1", scopes=tuple(ALL_SCOPES)
    )
    assert not await service._complete_idempotency(
        principal,
        doc_id,
        digest,
        lease_owner="stale-worker",
        operation="memories.create",
        resource_type="memory",
        resource_id="wrong-resource",
        status_code=201,
    )
    assert not await service._cancel_idempotency(doc_id, "subject-1", "stale-worker")
    unchanged = await store.find_async("idempotencyKeys", doc_id, "subject-1")
    assert unchanged is not None and unchanged["resourceId"] == completed["resourceId"]

    await store.upsert_async(
        "idempotencyKeys",
        {
            "id": "pending-new-owner",
            "userId": "subject-1",
            "key": "new",
            "operation": "memories.create",
            "requestDigest": "digest",
            "status": "pending",
            "createdAt": "2026-12-30T10:00:00+00:00",
            "leaseOwner": "new-owner",
            "leaseExpiresAt": "2099-01-01T00:00:00+00:00",
        },
    )
    assert not await service._complete_idempotency(
        principal,
        "pending-new-owner",
        "digest",
        lease_owner="old-owner",
        operation="memories.create",
        resource_type="memory",
        resource_id="memory-1",
        status_code=201,
    )
    assert not await service._cancel_idempotency("pending-new-owner", "subject-1", "old-owner")
    protected = await store.find_async("idempotencyKeys", "pending-new-owner", "subject-1")
    assert protected is not None and protected["leaseOwner"] == "new-owner"


async def test_update_recovers_after_completion_failure_and_preserves_intervening_edit() -> None:
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    memory, original_etag = await create_memory(app, token())
    memory_id = memory["id"]
    store.fail_idempotency_completion = True
    headers = bearer(
        token(),
        **{
            "Content-Type": "application/json",
            "If-Match": original_etag,
            "Idempotency-Key": "update-recover",
        },
    )
    body = json.dumps({"text": "Committed update", "tags": ["new"]}).encode()
    path = f"https://api.test/api/v1/chronicles/c1/memories/{memory_id}"
    failed = await app.handlers.contributor_memory_item(
        BffHttpRequest("PATCH", path, headers, body)
    )
    assert failed.status_code == 500
    committed = await store.find_async("memories", memory_id, "c1")
    assert committed is not None
    assert committed["text"] == "Committed update"
    assert committed["tags"] == ["new"]
    assert committed.get("idempotencyEvidence")
    pending = await store.list_async("idempotencyKeys", {"userId": "subject-1"})
    assert pending and pending[0]["status"] == "pending"

    def concurrent_edit(document: dict[str, Any]) -> dict[str, Any]:
        document["tags"] = ["concurrent"]
        return document

    await store.mutate_entity_async("memories", memory_id, "c1", concurrent_edit)
    retried = await app.handlers.contributor_memory_item(
        BffHttpRequest("PATCH", path, headers, body)
    )
    assert retried.status_code == 200, retried.text
    recovered = json.loads(retried.text)
    assert recovered["text"] == "Committed update"
    assert recovered["tags"] == ["concurrent"]
    assert retried.headers["ETag"]
    current = await store.find_versioned_async("memories", memory_id, "c1")
    assert current is not None and retried.headers["ETag"] == f'"{current.version}"'
    audit = await store.list_async("auditEvents", {"householdId": "h1"})
    serialized = json.dumps(audit)
    assert "Committed update" not in serialized
    assert any(
        item["operation"] == "memories.update" and item["statusCode"] == 200 for item in audit
    )
    keys = await store.list_async("idempotencyKeys", {"userId": "subject-1"})
    assert len(keys) == 1 and keys[0]["status"] == "completed"
    conflict = await app.handlers.contributor_memory_item(
        BffHttpRequest(
            "PATCH",
            path,
            bearer(
                token(),
                **{
                    "Content-Type": "application/json",
                    "If-Match": original_etag,
                    "Idempotency-Key": "update-recover",
                },
            ),
            b'{"text":"Different payload"}',
        )
    )
    assert conflict.status_code == 409


async def test_create_recovers_after_completion_failure() -> None:
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    store.fail_idempotency_completion = True
    headers = bearer(
        token(),
        **{"Content-Type": "application/json", "Idempotency-Key": "create-recover"},
    )
    failed_create = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"Durable create"}')
    )
    assert failed_create.status_code == 500
    created_memories = await store.list_async("memories", {"chronicleId": "c1"})
    assert len(created_memories) == 1
    retried_create = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", path, headers, b'{"text":"Durable create"}')
    )
    assert retried_create.status_code == 201
    assert json.loads(retried_create.text)["id"] == created_memories[0]["id"]
    assert len(await store.list_async("memories", {"chronicleId": "c1"})) == 1


async def test_create_recovery_evidence_survives_subsequent_keyed_update() -> None:
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    collection_path = "https://api.test/api/v1/chronicles/c1/memories"
    headers = bearer(
        token(),
        **{"Content-Type": "application/json", "Idempotency-Key": "delayed-create"},
    )
    store.fail_idempotency_completion = True
    failed = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", collection_path, headers, b'{"text":"Initial create"}')
    )
    assert failed.status_code == 500
    created = await store.find_versioned_async(
        "memories", (await store.list_async("memories", {"chronicleId": "c1"}))[0]["id"], "c1"
    )
    assert created is not None
    update = await patch_memory(
        app,
        token(),
        f"{collection_path}/{created.document['id']}",
        b'{"text":"Updated after create"}',
        if_match=f'"{created.version}"',
        idempotency_key="after-create",
    )
    assert update.status_code == 200
    delayed = await app.handlers.contributor_memories_collection(
        BffHttpRequest("POST", collection_path, headers, b'{"text":"Initial create"}')
    )
    assert delayed.status_code == 201, delayed.text
    assert json.loads(delayed.text)["text"] == "Updated after create"
    assert json.loads(delayed.text)["id"] == created.document["id"]
    memories = await store.list_async("memories", {"chronicleId": "c1"})
    assert len(memories) == 1
    assert len(memories[0]["idempotencyEvidence"]) == 2


async def test_media_recovers_after_completion_failure() -> None:
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store)
    blobs = InMemoryMediaBlobStore()
    token, verifier = token_fixture()
    app = make_app(store, verifier, blobs)
    memory, _ = await create_memory(app, token())
    memory_id = memory["id"]
    media_path = f"https://api.test/api/v1/chronicles/c1/memories/{memory_id}/media"
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", memory_id),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    headers = bearer(token(), **{"Content-Type": content_type, "Idempotency-Key": "media-recover"})
    store.fail_idempotency_completion = True
    failed_media = await app.handlers.contributor_memory_media(
        BffHttpRequest("POST", media_path, headers, body)
    )
    assert failed_media.status_code == 500
    retried_media = await app.handlers.contributor_memory_media(
        BffHttpRequest("POST", media_path, headers, body)
    )
    assert retried_media.status_code == 200, retried_media.text
    assert len(blobs._blobs) == 3
    assert json.loads(retried_media.text)["kind"] == "photo"


def _kind_payload(kind: str, marker: int) -> tuple[str, str, str, bytes]:
    if kind == "photo":
        return (
            "photo",
            "photo.png",
            "image/png",
            image_bytes((40 * marker, 140, 200)),
        )
    return ("voice", "voice.mp3", "audio/mpeg", b"ID3" + bytes([marker]) + b"\x00" * 64)


async def _media_upload(memory_id: str, kind: str, marker: int) -> tuple[str, bytes, bytes]:
    form_kind, filename, file_type, data = _kind_payload(kind, marker)
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", memory_id),
            ("kind", form_kind),
            ("file", (filename, file_type, data)),
        ]
    )
    return content_type, body, data


@dataclass
class _DelayedMediaFixture:
    store: FlakyIdempotencyStore
    blobs: InMemoryMediaBlobStore
    token: Any
    app: Any
    memory_id: str
    media_path: str
    old_type: str
    old_body: bytes
    new_type: str
    new_body: bytes
    new_data: bytes
    old_hash: str
    new_hash: str
    media_field: str
    old_doc_id: str
    new_doc_id: str


async def _create_delayed_media_fixture(kind: str) -> _DelayedMediaFixture:
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store, client_id="client-a", scopes=ALL_SCOPES)
    await add_grant(store, client_id="client-b", scopes=ALL_SCOPES)
    blobs = InMemoryMediaBlobStore()
    token, verifier = token_fixture()
    app = make_app(store, verifier, blobs)
    memory, _ = await create_memory(app, token("subject-1", "client-a"))
    memory_id = memory["id"]
    media_path = f"https://api.test/api/v1/chronicles/c1/memories/{memory_id}/media"
    old_type, old_body, old_data = await _media_upload(memory_id, kind, 1)
    new_type, new_body, new_data = await _media_upload(memory_id, kind, 2)
    return _DelayedMediaFixture(
        store=store,
        blobs=blobs,
        token=token,
        app=app,
        memory_id=memory_id,
        media_path=media_path,
        old_type=old_type,
        old_body=old_body,
        new_type=new_type,
        new_body=new_body,
        new_data=new_data,
        old_hash=hashlib.sha256(old_data).hexdigest(),
        new_hash=hashlib.sha256(new_data).hexdigest(),
        media_field="photoMedia" if kind == "photo" else "audioMedia",
        old_doc_id=str(
            Uuid5.create(f"idempotency|{ISSUER.lower()}|subject-1|client-a|delayed-old")
        ),
        new_doc_id=str(
            Uuid5.create(f"idempotency|{ISSUER.lower()}|subject-1|client-b|replacement-new")
        ),
    )


async def _simulate_delayed_replacement(
    fixture: _DelayedMediaFixture,
) -> dict[tuple[str, str], Any]:
    old_headers = bearer(
        fixture.token("subject-1", "client-a"),
        **{
            "Content-Type": fixture.old_type,
            "Idempotency-Key": "delayed-old",
            "X-Request-Id": "req-old-attach",
        },
    )
    fixture.store.fail_idempotency_completion = True
    failed_old = await fixture.app.handlers.contributor_memory_media(
        BffHttpRequest("POST", fixture.media_path, old_headers, fixture.old_body)
    )
    assert failed_old.status_code == 500
    old_doc = await fixture.store.find_async("memories", fixture.memory_id, "c1")
    assert old_doc is not None
    assert old_doc[fixture.media_field]["contentHash"] == fixture.old_hash
    pending = await fixture.store.find_async("idempotencyKeys", fixture.old_doc_id, "subject-1")
    assert pending is not None and pending["status"] == "pending"
    new_headers = bearer(
        fixture.token("subject-1", "client-b"),
        **{
            "Content-Type": fixture.new_type,
            "Idempotency-Key": "replacement-new",
            "X-Request-Id": "req-new-attach",
        },
    )
    replaced = await fixture.app.handlers.contributor_memory_media(
        BffHttpRequest("POST", fixture.media_path, new_headers, fixture.new_body)
    )
    assert replaced.status_code == 200, replaced.text
    current = await fixture.store.find_async("memories", fixture.memory_id, "c1")
    assert current is not None
    assert current[fixture.media_field]["contentHash"] == fixture.new_hash
    assert current.get("idempotencyEvidence", {}).get(fixture.old_doc_id)
    assert fixture.new_doc_id in current["idempotencyEvidence"]
    snapshot = dict(fixture.blobs._blobs)
    prefix = f"{fixture.memory_id}/"
    assert any(name.startswith(prefix + fixture.old_hash) for _, name in snapshot)
    assert any(name.startswith(prefix + fixture.new_hash) for _, name in snapshot)
    return snapshot


async def _expire_pending_lease(store: FlakyIdempotencyStore, doc_id: str) -> None:
    def expire_lease(document: dict[str, Any]) -> dict[str, Any]:
        document["leaseExpiresAt"] = "2020-01-01T00:00:00+00:00"
        return document

    updated = await store.mutate_entity_async("idempotencyKeys", doc_id, "subject-1", expire_lease)
    assert updated is not None


async def _assert_delayed_conflict_retry(
    fixture: _DelayedMediaFixture, snapshot: dict[tuple[str, str], Any]
) -> None:
    await _expire_pending_lease(fixture.store, fixture.old_doc_id)
    delayed_headers = bearer(
        fixture.token("subject-1", "client-a"),
        **{
            "Content-Type": fixture.old_type,
            "Idempotency-Key": "delayed-old",
            "X-Request-Id": "req-delayed-retry",
        },
    )
    delayed = await fixture.app.handlers.contributor_memory_media(
        BffHttpRequest("POST", fixture.media_path, delayed_headers, fixture.old_body)
    )
    assert delayed.status_code == 409, delayed.text
    conflict_detail = json.loads(delayed.text)["detail"]
    assert "superseded" in conflict_detail.lower()
    current = await fixture.store.find_async("memories", fixture.memory_id, "c1")
    assert current is not None
    assert current[fixture.media_field]["contentHash"] == fixture.new_hash
    assert current.get("idempotencyEvidence", {}).get(fixture.old_doc_id)
    assert dict(fixture.blobs._blobs) == snapshot
    completed = await fixture.store.find_async("idempotencyKeys", fixture.old_doc_id, "subject-1")
    assert completed is not None
    assert completed["status"] == "completed" and completed["statusCode"] == 409

    replay_headers = {**delayed_headers, "X-Request-Id": "req-delayed-replay"}
    replayed = await fixture.app.handlers.contributor_memory_media(
        BffHttpRequest("POST", fixture.media_path, replay_headers, fixture.old_body)
    )
    assert replayed.status_code == 409
    assert json.loads(replayed.text)["detail"] == conflict_detail
    assert dict(fixture.blobs._blobs) == snapshot
    after_replay = await fixture.store.find_async("memories", fixture.memory_id, "c1")
    assert after_replay is not None
    assert after_replay[fixture.media_field]["contentHash"] == fixture.new_hash
    query = "photo&variant=original" if fixture.media_field == "photoMedia" else "voice"
    retrieved = await fixture.app.handlers.contributor_memory_media(
        BffHttpRequest(
            "GET",
            f"{fixture.media_path}?kind={query}",
            bearer(fixture.token("subject-1", "client-b")),
        )
    )
    assert retrieved.status_code == 200
    assert retrieved.body == fixture.new_data


async def _assert_delayed_audit(store: FlakyIdempotencyStore, old_hash: str, new_hash: str) -> None:
    audit = await store.list_async("auditEvents", {"householdId": "h1"})
    retried_audit = [event for event in audit if event["requestId"] == "req-delayed-retry"]
    assert len(retried_audit) == 1
    assert retried_audit[0]["operation"] == "media.attach"
    assert retried_audit[0]["statusCode"] == 409
    assert retried_audit[0]["result"] == "error"
    assert any(
        event["requestId"] == "req-new-attach"
        and event["operation"] == "media.attach"
        and event["statusCode"] == 200
        and event["result"] == "success"
        for event in audit
    )
    serialized_audit = json.dumps(audit)
    assert old_hash not in serialized_audit and new_hash not in serialized_audit


async def _assert_delayed_retry_after_replacement(kind: str) -> None:
    fixture = await _create_delayed_media_fixture(kind)
    snapshot = await _simulate_delayed_replacement(fixture)
    await _assert_delayed_conflict_retry(fixture, snapshot)
    await _assert_delayed_audit(fixture.store, fixture.old_hash, fixture.new_hash)


async def test_delayed_photo_retry_after_replacement_is_audited_conflict() -> None:
    await _assert_delayed_retry_after_replacement("photo")


async def test_delayed_audio_retry_after_replacement_is_audited_conflict() -> None:
    await _assert_delayed_retry_after_replacement("voice")


async def test_transcript_recovers_after_completion_failure() -> None:
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    memory, _ = await create_memory(app, token())
    memory_id = memory["id"]
    audio_hash = "a" * 64
    audio_doc = await store.find_async("memories", memory_id, "c1")
    assert audio_doc is not None
    audio_doc["audioMedia"] = {
        "container": "voice-notes",
        "blobName": f"{memory_id}/{audio_hash}.mp3",
        "contentType": "audio/mpeg",
        "contentHash": audio_hash,
    }
    await store.upsert_async("memories", audio_doc)
    transcript_path = f"https://api.test/api/v1/chronicles/c1/memories/{memory_id}/transcript"
    transcript_body = json.dumps(
        {"text": "Authorized transcript", "mediaContentHash": audio_hash}
    ).encode()
    headers = bearer(
        token(),
        **{"Content-Type": "application/json", "Idempotency-Key": "transcript-recover"},
    )
    store.fail_idempotency_completion = True
    failed_transcript = await app.handlers.contributor_memory_transcript(
        BffHttpRequest("POST", transcript_path, headers, transcript_body)
    )
    assert failed_transcript.status_code == 500
    retried_transcript = await app.handlers.contributor_memory_transcript(
        BffHttpRequest("POST", transcript_path, headers, transcript_body)
    )
    assert retried_transcript.status_code == 201, retried_transcript.text
    transcript_id = json.loads(retried_transcript.text)["id"]
    transcripts = await store.list_async("transcripts", {"chronicleId": "c1"})
    assert len(transcripts) == 1 and transcripts[0]["id"] == transcript_id
    audit = await store.list_async("auditEvents", {"householdId": "h1"})
    assert any(
        item["operation"] == "transcript.submit" and item["statusCode"] == 201 for item in audit
    )
    assert "Authorized transcript" not in json.dumps(audit)


async def test_historical_date_filters_use_effective_date_and_consistent_paging() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store)
    base = {
        "householdId": "h1",
        "chronicleId": "c1",
        "contributorId": "contrib-1",
        "text": "memory",
        "body": "memory",
    }
    documents = [
        {
            **base,
            "id": "historical-old",
            "date": "1995-04-18",
            "createdAt": "2026-01-15T12:00:00+00:00",
        },
        {
            **base,
            "id": "created-old",
            "date": "2026-01-15",
            "createdAt": "1995-04-18T12:00:00+00:00",
        },
        {**base, "id": "missing-date", "createdAt": "2026-01-20T12:00:00+00:00"},
        {
            **base,
            "id": "invalid-date",
            "date": "not-a-date",
            "createdAt": "2026-01-21T12:00:00+00:00",
        },
        {**base, "id": "no-date-at-all"},
        {
            **base,
            "id": "boundary-start",
            "date": "2026-01-01",
            "createdAt": "2026-12-01T12:00:00+00:00",
        },
        {
            **base,
            "id": "boundary-end",
            "date": "2026-01-31",
            "createdAt": "2025-01-01T12:00:00+00:00",
        },
        {
            **base,
            "id": "nonleap-callback",
            "date": "2025-02-29",
            "createdAt": "2026-01-22T12:00:00+00:00",
        },
        {
            **base,
            "id": "century-callback",
            "date": "1900-02-29",
            "createdAt": "2026-01-23T12:00:00+00:00",
        },
        {
            **base,
            "id": "april-callback",
            "date": "2026-04-31",
            "createdAt": "2026-01-24T12:00:00+00:00",
        },
        {
            **base,
            "id": "malformed-short",
            "date": "2026-1-5",
            "createdAt": "2026-01-25T12:00:00+00:00",
        },
        {
            **base,
            "id": "malformed-day",
            "date": "2026-02-30",
            "createdAt": "2026-01-26T12:00:00+00:00",
        },
        {
            **base,
            "id": "date-timestamp-legacy",
            "date": "2026-01-15T00:00:00Z",
            "createdAt": "2026-01-27T12:00:00+00:00",
        },
        {
            **base,
            "id": "leap-valid",
            "date": "2024-02-29",
            "createdAt": "2025-01-01T12:00:00+00:00",
        },
        {
            **base,
            "id": "leap-century-valid",
            "date": "2000-02-29",
            "createdAt": "2019-01-01T12:00:00+00:00",
        },
        {
            **base,
            "id": "valid-date-bad-created",
            "date": "2026-01-30",
            "createdAt": "2026-02-30T12:00:00+00:00",
        },
        {
            **base,
            "id": "missing-date-bad-created",
            "createdAt": "2026-02-30T12:00:00+00:00",
        },
    ]
    for document in documents:
        await store.upsert_async("memories", document)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    first_page = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2026-01-01&to=2026-01-31&limit=3&offset=0",
            bearer(token()),
        )
    )
    assert first_page.status_code == 200
    payload = json.loads(first_page.text)
    assert payload["total"] == 12
    assert payload["hasMore"] is True
    assert [item["id"] for item in payload["items"]] == [
        "boundary-start",
        "valid-date-bad-created",
        "date-timestamp-legacy",
    ]
    second_page = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2026-01-01&to=2026-01-31&limit=3&offset=3",
            bearer(token()),
        )
    )
    second_payload = json.loads(second_page.text)
    assert [item["id"] for item in second_payload["items"]] == [
        "malformed-day",
        "malformed-short",
        "april-callback",
    ]
    assert second_payload["hasMore"] is True
    final_page = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2026-01-01&to=2026-01-31&limit=3&offset=9",
            bearer(token()),
        )
    )
    final_payload = json.loads(final_page.text)
    assert [item["id"] for item in final_payload["items"]] == [
        "missing-date",
        "boundary-end",
        "created-old",
    ]
    assert final_payload["hasMore"] is False
    historical = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=1995-04-01&to=1995-04-30",
            bearer(token()),
        )
    )
    assert [item["id"] for item in json.loads(historical.text)["items"]] == ["historical-old"]
    assert json.loads(historical.text)["total"] == 1
    boundary = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2026-01-01&to=2026-01-01",
            bearer(token()),
        )
    )
    assert [item["id"] for item in json.loads(boundary.text)["items"]] == ["boundary-start"]
    leap = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2024-02-29&to=2024-02-29",
            bearer(token()),
        )
    )
    assert [item["id"] for item in json.loads(leap.text)["items"]] == ["leap-valid"]
    assert json.loads(leap.text)["total"] == 1
    century_leap = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2000-02-29&to=2000-02-29",
            bearer(token()),
        )
    )
    assert [item["id"] for item in json.loads(century_leap.text)["items"]] == ["leap-century-valid"]
    assert json.loads(century_leap.text)["total"] == 1


async def test_late_day_timestamp_fallback_filters_counts_and_pages_consistently() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store)
    base = {
        "householdId": "h1",
        "chronicleId": "c1",
        "contributorId": "contrib-1",
        "text": "memory",
        "body": "memory",
    }
    documents = [
        {
            **base,
            "id": "late-valid",
            "createdAt": "2026-01-31T22:30:00Z",
        },
        {
            **base,
            "id": "late-valid-invalid-date",
            "date": "2026-02-30",
            "createdAt": "2026-01-31T23:59:58Z",
        },
        {
            **base,
            "id": "late-valid-offset",
            "createdAt": "2026-01-31T23:30:00+02:00",
        },
        {
            **base,
            "id": "invalid-hour",
            "createdAt": "2026-01-31T24:00:00Z",
        },
        {
            **base,
            "id": "invalid-minute",
            "createdAt": "2026-01-31T22:60:00Z",
        },
        {
            **base,
            "id": "invalid-second",
            "createdAt": "2026-01-31T22:00:60Z",
        },
        {
            **base,
            "id": "invalid-created-date",
            "createdAt": "2026-02-30T22:00:00Z",
        },
        {
            **base,
            "id": "valid-date-invalid-created",
            "date": "2026-01-30",
            "createdAt": "2026-01-31T24:00:00Z",
        },
        {
            **base,
            "id": "before-range",
            "createdAt": "2026-01-31T19:59:59Z",
        },
        {
            **base,
            "id": "after-range",
            "createdAt": "2026-02-01T00:00:01Z",
        },
    ]
    for document in documents:
        await store.upsert_async("memories", document)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    late_page = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2026-01-31T20:00:00Z&to=2026-01-31T23:59:59Z&limit=2&offset=0",
            bearer(token()),
        )
    )
    assert late_page.status_code == 200
    payload = json.loads(late_page.text)
    assert payload["total"] == 3
    assert payload["hasMore"] is True
    assert [item["id"] for item in payload["items"]] == [
        "late-valid-invalid-date",
        "late-valid",
    ]
    late_next = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2026-01-31T20:00:00Z&to=2026-01-31T23:59:59Z&limit=2&offset=2",
            bearer(token()),
        )
    )
    next_payload = json.loads(late_next.text)
    assert [item["id"] for item in next_payload["items"]] == ["late-valid-offset"]
    assert next_payload["hasMore"] is False
    assert next_payload["total"] == 3
    date_precedence = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "GET",
            f"{path}?from=2026-01-30&to=2026-01-30",
            bearer(token()),
        )
    )
    precedence_payload = json.loads(date_precedence.text)
    assert precedence_payload["total"] == 1
    assert [item["id"] for item in precedence_payload["items"]] == ["valid-date-invalid-created"]


async def test_two_clients_same_key_have_distinct_memory_ids_and_journals() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await add_grant(store, client_id="client-a", scopes=ALL_SCOPES, grant_id="grant-a")
    await add_grant(store, client_id="client-b", scopes=ALL_SCOPES, grant_id="grant-b")
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    path = "https://api.test/api/v1/chronicles/c1/memories"
    body = b'{"text":"Shared key across clients"}'
    client_a = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            path,
            bearer(token("subject-1", "client-a"), **{"Idempotency-Key": "shared-key"}),
            body,
        )
    )
    client_b = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            path,
            bearer(token("subject-1", "client-b"), **{"Idempotency-Key": "shared-key"}),
            body,
        )
    )
    assert client_a.status_code == 201 and client_b.status_code == 201
    id_a = json.loads(client_a.text)["id"]
    id_b = json.loads(client_b.text)["id"]
    assert id_a != id_b
    memories = await store.list_async("memories", {"chronicleId": "c1"})
    assert {item["id"] for item in memories} == {id_a, id_b}
    journals = await store.list_async("idempotencyKeys", {"userId": "subject-1"})
    assert len(journals) == 2
    assert len({item["id"] for item in journals}) == 2
    replay_a = await app.handlers.contributor_memories_collection(
        BffHttpRequest(
            "POST",
            path,
            bearer(token("subject-1", "client-a"), **{"Idempotency-Key": "shared-key"}),
            body,
        )
    )
    assert replay_a.status_code == 201
    assert json.loads(replay_a.text)["id"] == id_a


async def _journal_for(store: FlakyIdempotencyStore, key: str) -> dict[str, Any]:
    journals = await store.list_async("idempotencyKeys", {"userId": "subject-1"})
    return next(item for item in journals if item["key"] == key)


async def _prepare_keyed_recovery_scenario():
    store = FlakyIdempotencyStore()
    store.fail_idempotency_completion = False
    await seed(store)
    await add_grant(store)
    token, verifier = token_fixture()
    app = make_app(store, verifier)
    memory, original_etag = await create_memory(app, token())
    memory_id = memory["id"]
    path = f"https://api.test/api/v1/chronicles/c1/memories/{memory_id}"
    first_body = b'{"text":"First keyed","tags":["first"]}'
    store.fail_idempotency_completion = True
    failed_first = await patch_memory(
        app, token(), path, first_body, if_match=original_etag, idempotency_key="keyed-one"
    )
    assert failed_first.status_code == 500
    committed = await store.find_async("memories", memory_id, "c1")
    assert committed is not None
    journal_one = await _journal_for(store, "keyed-one")
    evidence = committed.get("idempotencyEvidence")
    assert isinstance(evidence, dict)
    assert evidence[journal_one["id"]] == journal_one["requestDigest"]
    after_first = await store.find_versioned_async("memories", memory_id, "c1")
    assert after_first is not None
    second = await patch_memory(
        app,
        token(),
        path,
        b'{"text":"Second keyed","tags":["second"]}',
        if_match=f'"{after_first.version}"',
        idempotency_key="keyed-two",
    )
    assert second.status_code == 200, second.text
    journal_two = await _journal_for(store, "keyed-two")
    intervening = await patch_memory(
        app, token(), path, b'{"topic":"intervening"}', if_match=second.headers["ETag"]
    )
    assert intervening.status_code == 200
    return store, app, token, memory_id, path, first_body, original_etag, journal_one, journal_two


async def test_keyed_updates_append_recovery_evidence_without_overwriting() -> None:
    (
        store,
        _app,
        _token,
        memory_id,
        _path,
        _first_body,
        _original_etag,
        journal_one,
        journal_two,
    ) = await _prepare_keyed_recovery_scenario()
    committed = await store.find_async("memories", memory_id, "c1")
    assert committed is not None
    evidence = committed["idempotencyEvidence"]
    assert evidence[journal_one["id"]] == journal_one["requestDigest"]
    assert evidence[journal_two["id"]] == journal_two["requestDigest"]
    assert committed["text"] == "Second keyed"
    assert committed["topic"] == "intervening"


async def test_delayed_retry_recovers_using_retained_recovery_evidence() -> None:
    (
        store,
        app,
        token,
        memory_id,
        path,
        first_body,
        original_etag,
        journal_one,
        _journal_two,
    ) = await _prepare_keyed_recovery_scenario()
    delayed = await patch_memory(
        app, token(), path, first_body, if_match=original_etag, idempotency_key="keyed-one"
    )
    assert delayed.status_code == 200, delayed.text
    recovered = json.loads(delayed.text)
    assert recovered["text"] == "Second keyed"
    assert recovered["tags"] == ["second"]
    assert recovered["topic"] == "intervening"
    current = await store.find_versioned_async("memories", memory_id, "c1")
    assert current is not None and delayed.headers["ETag"] == f'"{current.version}"'
    recovered_journal = await _journal_for(store, "keyed-one")
    assert recovered_journal["status"] == "completed"
    assert recovered_journal["resourceVersion"] == current.version
    assert recovered_journal["requestDigest"] == journal_one["requestDigest"]
    audit = await store.list_async("auditEvents", {"householdId": "h1"})
    serialized = json.dumps(audit)
    assert "First keyed" not in serialized and "Second keyed" not in serialized
    assert any(
        item["operation"] == "memories.update" and item["statusCode"] == 200 for item in audit
    )
