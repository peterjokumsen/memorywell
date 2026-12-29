from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from memorywell_core.config import Settings
from memorywell_core.integrations import (
    CONTRIBUTOR_SCOPES,
    GRANT_CONTAINER,
    MAX_GRANT_DAYS,
    IntegrationGrantService,
    configured_contributor_scopes,
    grant_is_active,
    grant_matches_principal,
    parse_expiry,
    validate_scope_subset,
)
from memorywell_core.persistence.documents import InMemoryDocumentStore
from memorywell_core.security import AuthenticatedPrincipal, MemoryWellRole

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
NOW = datetime(2026, 1, 15, 10, 30, tzinfo=UTC)


def principal(
    user_id: str = "subject-1",
    provider: str = ISSUER,
    client_id: str | None = "client-1",
) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id,
        "Nana",
        provider,
        scopes=("access_as_user", "memory.read", "memory.write", "media.write"),
        client_id=client_id,
    )


def test_configured_contributor_scopes_defaults_custom_and_rejects_invalid() -> None:
    assert configured_contributor_scopes(None) == CONTRIBUTOR_SCOPES
    settings = Settings({"INTEGRATION_ALLOWED_SCOPES": " memory.read, media.read,memory.read "})
    assert configured_contributor_scopes(settings) == ("memory.read", "media.read")
    blank = Settings({"INTEGRATION_ALLOWED_SCOPES": "  "})
    assert configured_contributor_scopes(blank) == CONTRIBUTOR_SCOPES
    with pytest.raises(ValueError, match="Unsupported integration scope"):
        configured_contributor_scopes(Settings({"INTEGRATION_ALLOWED_SCOPES": "memory.read,admin"}))


def test_validate_scope_subset_enforces_non_empty_unique_supported_scopes() -> None:
    assert validate_scope_subset(
        [" memory.write ", "media.read", "memory.write"], CONTRIBUTOR_SCOPES
    ) == (
        "media.read",
        "memory.write",
    )
    for invalid in (None, [], "memory.read", [1], ["  "], ["admin"], ["something.admin"]):
        with pytest.raises(ValueError):
            validate_scope_subset(invalid, CONTRIBUTOR_SCOPES)
    with pytest.raises(ValueError, match="Unsupported scope"):
        validate_scope_subset(["unknown.scope"], CONTRIBUTOR_SCOPES)


def test_parse_expiry_accepts_future_and_rejects_invalid_or_excessive() -> None:
    assert parse_expiry(None, NOW) is None
    assert parse_expiry("2026-02-01T12:00:00Z", NOW) == "2026-02-01T12:00:00Z"
    for raw in (1, "", "not-a-date", "2026-01-01T00:00:00Z", "2026-01-15T10:30:00Z"):
        with pytest.raises(ValueError):
            parse_expiry(raw, NOW)
    too_far = (NOW + timedelta(days=MAX_GRANT_DAYS, seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with pytest.raises(ValueError, match="maximum grant lifetime"):
        parse_expiry(too_far, NOW)


def test_grant_is_active_and_principal_matching() -> None:
    base = {"status": "active", "userId": "subject-1", "identityProvider": ISSUER}
    assert grant_is_active(base, NOW)
    assert not grant_is_active({**base, "status": "revoked"}, NOW)
    assert not grant_is_active({**base, "revokedAt": "2026-01-01T00:00:00Z"}, NOW)
    assert not grant_is_active({**base, "expiresAt": "2026-01-01T00:00:00Z"}, NOW)
    assert not grant_is_active({**base, "expiresAt": "bad"}, NOW)
    assert grant_is_active({**base, "expiresAt": "2026-02-01T00:00:00Z"}, NOW)
    assert grant_matches_principal(base, principal())
    assert not grant_matches_principal({**base, "userId": "other"}, principal())
    assert not grant_matches_principal({**base, "identityProvider": "other"}, principal())
    assert not grant_matches_principal({"userId": "subject-1"}, principal())
    assert not grant_matches_principal(base, principal(provider="other"))


async def test_grant_service_create_list_revoke_and_authorize() -> None:
    store = InMemoryDocumentStore()
    service = IntegrationGrantService(store, CONTRIBUTOR_SCOPES)
    owner = principal()
    created = await service.create_async(
        owner,
        "h1",
        "c1",
        ["media.write", "memory.read", "memory.read"],
        client_id="  ai-client  ",
        expires_at="2026-02-01T00:00:00Z",
        role=MemoryWellRole.OWNER,
        now=NOW,
    )
    assert created["userId"] == "subject-1"
    assert created["identityProvider"] == ISSUER
    assert created["householdId"] == "h1"
    assert created["chronicleId"] == "c1"
    assert created["clientId"] == "ai-client"
    assert created["scopes"] == ["media.write", "memory.read"]
    assert created["status"] == "active"
    assert created["createdAt"] == "2026-01-15T10:30:00Z"
    assert service.allowed_scopes == CONTRIBUTOR_SCOPES

    second = await service.create_async(
        owner,
        "h1",
        "c2",
        ["memory.write"],
        client_id="client-1",
        role=MemoryWellRole.FULL_CONTRIBUTOR,
        now=NOW + timedelta(seconds=1),
    )
    assert second["clientId"] == "client-1"
    assert second["expiresAt"] is None
    with pytest.raises(ValueError, match="verified OAuth client identifier"):
        await service.create_async(
            principal(client_id=None),
            "h1",
            "c3",
            ["memory.read"],
            role=MemoryWellRole.OWNER,
            now=NOW,
        )

    with pytest.raises(ValueError, match="Only contributors who can write"):
        await service.create_async(
            owner,
            "h1",
            "c1",
            ["memory.read"],
            role=MemoryWellRole.OBSERVER,
            now=NOW,
        )
    with pytest.raises(ValueError):
        await service.create_async(owner, "h1", "c1", ["admin"], role=MemoryWellRole.OWNER)


async def test_grant_service_listing_and_authorize_boundaries() -> None:
    store = InMemoryDocumentStore()
    service = IntegrationGrantService(store, CONTRIBUTOR_SCOPES)
    owner = principal()
    created = await service.create_async(
        owner,
        "h1",
        "c1",
        ["memory.read"],
        client_id="client-1",
        role=MemoryWellRole.OWNER,
        now=NOW,
    )
    second = await service.create_async(
        owner,
        "h2",
        "c2",
        ["memory.write"],
        client_id="client-1",
        role=MemoryWellRole.OWNER,
        now=NOW + timedelta(seconds=1),
    )

    # A grant belonging to another user/provider must never be listed or revoked.
    await store.upsert_async(
        GRANT_CONTAINER,
        {
            "id": "other-grant",
            "userId": "subject-1",
            "identityProvider": "other-provider",
            "householdId": "h1",
            "chronicleId": "c1",
            "scopes": ["memory.read"],
            "status": "active",
            "createdAt": "2026-01-15T10:32:00Z",
        },
    )
    listed = await service.list_async(owner, now=NOW)
    assert [item["id"] for item in listed] == [second["id"], created["id"]]
    assert len(await service.list_async(owner, include_revoked=True, now=NOW)) == 2

    authorization = await service.authorize_async(owner, "h1", "c1", "memory.read", now=NOW)
    assert authorization is not None
    assert authorization.household_id == "h1"
    assert authorization.chronicle_id == "c1"
    assert authorization.scope == "memory.read"
    assert await service.authorize_async(owner, "other", "c1", "memory.read", now=NOW) is None
    assert await service.authorize_async(owner, "h1", "other", "memory.read", now=NOW) is None
    assert await service.authorize_async(owner, "h1", "c1", "media.read", now=NOW) is None
    assert (
        await service.authorize_async(
            principal(client_id="other-client"), "h1", "c1", "memory.read", now=NOW
        )
        is None
    )
    assert (
        await service.authorize_async(principal(client_id=None), "h1", "c1", "memory.read", now=NOW)
        is None
    )

    assert await service.revoke_async(owner, "  ", now=NOW) is None
    assert await service.revoke_async(owner, "missing", now=NOW) is None
    assert await service.revoke_async(owner, "other-grant", now=NOW) is None
    revoked = await service.revoke_async(owner, created["id"], now=NOW)
    assert revoked is not None and revoked["status"] == "revoked"
    assert revoked["revokedAt"] == "2026-01-15T10:30:00Z"
    again = await service.revoke_async(owner, created["id"], now=NOW)
    assert again == revoked
    assert [item["id"] for item in await service.list_async(owner, now=NOW)] == [second["id"]]


async def test_grant_client_binding_and_independent_revocation() -> None:
    store = InMemoryDocumentStore()
    service = IntegrationGrantService(
        store,
        CONTRIBUTOR_SCOPES,
        allowed_clients=("client-a", "client-b"),
    )
    owner = principal(client_id="client-a")
    grant_a = await service.create_async(
        owner, "h1", "c1", ["memory.read"], client_id="client-a", role=MemoryWellRole.OWNER, now=NOW
    )
    grant_b = await service.create_async(
        owner, "h1", "c1", ["memory.read"], client_id="client-b", role=MemoryWellRole.OWNER, now=NOW
    )
    with pytest.raises(ValueError, match="not allowed"):
        await service.create_async(
            owner,
            "h1",
            "c1",
            ["memory.read"],
            client_id="other",
            role=MemoryWellRole.OWNER,
            now=NOW,
        )
    client_a = principal(client_id="client-a")
    client_b = principal(client_id="client-b")
    assert await service.authorize_async(client_a, "h1", "c1", "memory.read", now=NOW)
    assert await service.authorize_async(client_b, "h1", "c1", "memory.read", now=NOW)
    assert (
        await service.authorize_async(
            principal(client_id="other"), "h1", "c1", "memory.read", now=NOW
        )
        is None
    )
    assert await service.revoke_async(client_a, grant_a["id"], now=NOW)
    assert await service.authorize_async(client_a, "h1", "c1", "memory.read", now=NOW) is None
    assert await service.authorize_async(client_b, "h1", "c1", "memory.read", now=NOW)
    assert await service.revoke_async(client_b, grant_b["id"], now=NOW)
    assert await service.authorize_async(client_b, "h1", "c1", "memory.read", now=NOW) is None


async def test_unbound_or_legacy_grants_never_authorize() -> None:
    store = InMemoryDocumentStore()
    service = IntegrationGrantService(store, CONTRIBUTOR_SCOPES)
    await store.upsert_async(
        GRANT_CONTAINER,
        {
            "id": "legacy-unbound",
            "userId": "subject-1",
            "identityProvider": ISSUER,
            "householdId": "h1",
            "chronicleId": "c1",
            "scopes": ["memory.read"],
            "status": "active",
            "createdAt": "2026-01-01T00:00:00Z",
        },
    )
    assert (
        await service.authorize_async(
            principal(client_id="client-1"), "h1", "c1", "memory.read", now=NOW
        )
        is None
    )
    await store.upsert_async(
        GRANT_CONTAINER,
        {
            "id": "legacy-no-provider",
            "userId": "subject-1",
            "householdId": "h1",
            "chronicleId": "c1",
            "clientId": "client-1",
            "scopes": ["memory.read"],
            "status": "active",
        },
    )
    assert (
        await service.authorize_async(
            principal(client_id="client-1"), "h1", "c1", "memory.read", now=NOW
        )
        is None
    )


async def test_authorize_requires_configured_and_token_scope() -> None:
    store = InMemoryDocumentStore()
    service = IntegrationGrantService(store, ("memory.read",))
    owner = principal(client_id="client-1")
    await service.create_async(
        owner,
        "h1",
        "c1",
        ["memory.read"],
        role=MemoryWellRole.OWNER,
        now=NOW,
    )
    assert (
        await service.authorize_async(
            principal(client_id="client-1"), "h1", "c1", "memory.write", now=NOW
        )
        is None
    )
    no_scope = AuthenticatedPrincipal(
        "subject-1",
        "Nana",
        ISSUER,
        scopes=("access_as_user",),
        client_id="client-1",
    )
    assert await service.authorize_async(no_scope, "h1", "c1", "memory.read", now=NOW) is None
