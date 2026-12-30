from __future__ import annotations

import io
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from PIL import Image

from memorywell_core.auth import (
    AccessTokenVerifier,
    AuthenticationError,
    EntraAuthSettings,
    JwksKeyProvider,
)
from memorywell_core.config import Settings
from memorywell_core.integrations import (
    CONTRIBUTOR_SCOPES,
    IntegrationGrantService,
    configured_integration_clients,
)
from memorywell_core.media import InMemoryMediaBlobStore, MediaStorageService
from memorywell_core.persistence import (
    InMemoryDocumentStore,
    MemoryDocument,
    MemoryRepository,
)
from memorywell_core.security import AuthenticatedPrincipal, MemoryWellRole

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
AUDIENCE = "api-client-123"
NOW = datetime(2026, 1, 15, 10, 30, tzinfo=UTC)


def test_configured_integration_clients_normalizes_and_validates() -> None:
    assert configured_integration_clients(Settings({})) == ()
    assert configured_integration_clients(
        Settings({"INTEGRATION_ALLOWED_CLIENT_IDS": " client-a, ,client-b,client-a "})
    ) == ("client-a", "client-b")
    with pytest.raises(ValueError, match="Invalid integration client"):
        configured_integration_clients(Settings({"INTEGRATION_ALLOWED_CLIENT_IDS": "bad client"}))


async def test_grant_service_rejects_malformed_client_and_exposes_allowed_clients() -> None:
    store = InMemoryDocumentStore()
    service = IntegrationGrantService(store, CONTRIBUTOR_SCOPES, ("client-1",))
    assert service.allowed_clients == ("client-1",)
    principal = AuthenticatedPrincipal(
        "subject-1", "Nana", ISSUER, scopes=("access_as_user",), client_id="client-1"
    )
    with pytest.raises(ValueError, match="Invalid integration client identifier"):
        await service.create_async(
            principal,
            "h1",
            "c1",
            ["memory.read"],
            client_id="bad client",
            role=MemoryWellRole.OWNER,
            now=NOW,
        )


def test_token_client_id_fallback_and_missing_identifier_rejection() -> None:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk.update({"kid": "key-1", "use": "sig", "alg": "RS256"})
    verifier = AccessTokenVerifier(
        EntraAuthSettings(issuer=ISSUER, audience=AUDIENCE, tenant_id="tenant-123"),
        key_provider=JwksKeyProvider(
            "https://issuer.test/keys", fetcher=lambda _uri: {"keys": [jwk]}
        ),
    )
    base = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "subject-1",
        "tid": "tenant-123",
        "iat": int(datetime.now(UTC).timestamp()),
        "exp": int(datetime.now(UTC).timestamp()) + 300,
        "scp": "memory.read",
    }
    with pytest.raises(AuthenticationError, match="client identifier"):
        verifier.verify(
            jwt.encode(
                {**base, "azp": None},
                private,
                algorithm="RS256",
                headers={"kid": "key-1"},
            )
        )
    verified = verifier.verify(
        jwt.encode(
            {**base, "azp": None, "appid": "app-client-1"},
            private,
            algorithm="RS256",
            headers={"kid": "key-1"},
        )
    )
    assert verified.principal.client_id == "app-client-1"


async def test_memory_repository_create_only_fallback_uses_existing_or_upsert() -> None:
    class LegacyStore:
        def __init__(self) -> None:
            self.items: dict[str, MemoryDocument] = {}
            self.upserts = 0

        async def get_async(self, memory_id: str, chronicle_id: str | None):
            del chronicle_id
            return self.items.get(memory_id)

        async def upsert_async(self, memory: MemoryDocument):
            self.upserts += 1
            self.items[memory.id] = memory
            return memory

    store = LegacyStore()
    repository = MemoryRepository(store, attempts=1, retry_delay=0)
    memory = MemoryDocument(
        id="m1",
        chronicle_id="c1",
        contributor_id="u1",
        text="Original",
        body="Original",
    )
    first = await repository.save_async(memory)
    assert first.id == "m1"
    assert store.upserts == 1
    changed = MemoryDocument(
        id="m1",
        chronicle_id="c1",
        contributor_id="u1",
        text="Changed",
        body="Changed",
    )
    duplicate = await repository.save_async(changed)
    assert duplicate.text == "Original"
    assert store.upserts == 1


async def test_media_storage_delete_stored_media_removes_original_and_derivatives() -> None:
    blobs = InMemoryMediaBlobStore()
    service = MediaStorageService(blobs)
    image = Image.new("RGB", (40, 30), (20, 120, 200))
    output = io.BytesIO()
    image.save(output, format="PNG")
    stored = await service.store_media_async("m1", "photo.png", "image/png", output.getvalue())
    await service.delete_stored_media_async(stored)
    assert (
        await blobs.get_blob_async(stored.descriptor.container, stored.descriptor.blob_name) is None
    )
    for blob_name in stored.derived_blobs.values():
        assert await blobs.get_blob_async("media-derived", blob_name) is None
