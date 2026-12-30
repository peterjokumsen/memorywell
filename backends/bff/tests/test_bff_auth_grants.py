import base64
import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from memorywell_bff.application import create_bff_application
from memorywell_bff.auth import BffAuthentication
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.auth import AccessTokenVerifier, EntraAuthSettings, JwksKeyProvider
from memorywell_core.security import AuthenticatedPrincipal

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
AUDIENCE = "api-client-123"
DEV = {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}
PROD = {"DEPLOYMENT_ENVIRONMENT": "prod", "DEV_SYNTHETIC_USERS_ENABLED": "false"}


def synthetic_header(user_id: str = "user-1", provider: str = "aad") -> dict[str, str]:
    payload = {"identityProvider": provider, "userId": user_id, "userDetails": "Nana"}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def token_fixture(scopes: str = "access_as_user"):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk.update({"kid": "key-1", "use": "sig", "alg": "RS256"})

    def fetcher(_uri: str) -> dict[str, Any]:
        return {"keys": [jwk]}

    provider = JwksKeyProvider("https://issuer.test/keys", fetcher=fetcher)
    settings = EntraAuthSettings(issuer=ISSUER, audience=AUDIENCE, tenant_id="tenant-123")
    verifier = AccessTokenVerifier(settings, key_provider=provider)

    def token(override_scopes: str | None = None) -> str:
        return jwt.encode(
            {
                "iss": ISSUER,
                "aud": AUDIENCE,
                "sub": "subject-1",
                "tid": "tenant-123",
                "iat": int(time.time()),
                "exp": int(time.time()) + 300,
                "scp": override_scopes or scopes,
                "name": "Nana",
                "azp": "client-1",
            },
            private,
            algorithm="RS256",
            headers={"kid": "key-1"},
        )

    return token, verifier


async def seed(store: InMemoryBffCosmosStore, role: str = "Owner") -> None:
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "subject-1",
            "name": "Nana",
            "role": role,
            "identityProvider": ISSUER,
        },
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})


async def test_spoofed_principal_header_is_rejected_in_production_and_dev_requires_opt_in() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    prod_app = create_bff_application(PROD, store=store)
    spoof = await prod_app.handlers.session_handler(
        BffHttpRequest("GET", "https://api.test/api/session", synthetic_header())
    )
    assert spoof.status_code == 401
    dev_no_opt_in = create_bff_application({"DEPLOYMENT_ENVIRONMENT": "dev"}, store=store)
    header = synthetic_header()
    header["Authorization"] = "Bearer invalid"
    rejected = await dev_no_opt_in.handlers.session_handler(
        BffHttpRequest("GET", "https://api.test/api/session", header)
    )
    assert rejected.status_code == 401
    dev_app = create_bff_application(DEV, store=store)
    accepted = await dev_app.handlers.session_handler(
        BffHttpRequest("GET", "https://api.test/api/session", synthetic_header())
    )
    assert accepted.status_code == 200


async def test_bearer_authentication_requires_browser_scope_for_browser_routes() -> None:
    store = InMemoryBffCosmosStore()
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "subject-1",
            "name": "Nana",
            "role": "Owner",
            "identityProvider": ISSUER,
        },
    )
    token, verifier = token_fixture("access_as_user")
    auth = BffAuthentication(verifier=verifier)
    app = create_bff_application(PROD, store=store, authentication=auth)
    ok = await app.handlers.session_handler(
        BffHttpRequest(
            "GET", "https://api.test/api/session", {"Authorization": f"Bearer {token()}"}
        )
    )
    assert ok.status_code == 200
    denied = await app.handlers.session_handler(
        BffHttpRequest(
            "GET",
            "https://api.test/api/session",
            {"Authorization": f"Bearer {token('memory.read')}"},
        )
    )
    assert denied.status_code == 403


async def test_grants_are_scoped_revocable_and_reject_privilege_escalation() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture("access_as_user")
    app = create_bff_application(
        PROD,
        store=store,
        authentication=BffAuthentication(verifier=verifier),
    )
    headers = {"Authorization": f"Bearer {token()}"}
    created = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps(
                {
                    "chronicleId": "c1",
                    "scopes": ["memory.read", "media.read"],
                    "clientId": "ai-client-1",
                }
            ).encode(),
        )
    )
    assert created.status_code == 201
    grant = json.loads(created.text)
    assert grant["userId"] == "subject-1"
    assert grant["householdId"] == "h1"
    assert grant["chronicleId"] == "c1"
    assert grant["scopes"] == ["media.read", "memory.read"]
    assert grant["status"] == "active"
    assert "token" not in json.dumps(grant)
    listed = await app.handlers.integration_grants_collection(
        BffHttpRequest("GET", "https://api.test/api/v1/grants", headers)
    )
    assert listed.status_code == 200
    assert len(json.loads(listed.text)["grants"]) == 1
    escalated = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps({"chronicleId": "c1", "scopes": ["admin"]}).encode(),
        )
    )
    assert escalated.status_code == 422
    forged = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps(
                {
                    "chronicleId": "c1",
                    "scopes": ["memory.read"],
                    "userId": "someone-else",
                }
            ).encode(),
        )
    )
    assert forged.status_code == 403
    revoked = await app.handlers.integration_grant_revoke(
        BffHttpRequest(
            "POST",
            f"https://api.test/api/v1/grants/{grant['id']}/revoke",
            headers,
        )
    )
    assert revoked.status_code == 200
    assert json.loads(revoked.text)["status"] == "revoked"
    listed_after = await app.handlers.integration_grants_collection(
        BffHttpRequest("GET", "https://api.test/api/v1/grants", headers)
    )
    assert json.loads(listed_after.text)["grants"] == []
    with_revoked = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/grants?includeRevoked=true",
            headers,
        )
    )
    assert len(json.loads(with_revoked.text)["grants"]) == 1


async def test_grant_consent_respects_configured_integration_client_allowlist() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture("access_as_user")
    settings = {
        **PROD,
        "INTEGRATION_ALLOWED_CLIENT_IDS": "client-allowed,client-other",
        "ENTRA_EXTERNAL_ID_ISSUER": ISSUER,
        "ENTRA_API_CLIENT_ID": AUDIENCE,
    }
    app = create_bff_application(
        settings,
        store=store,
        authentication=BffAuthentication(verifier=verifier),
    )
    headers = {"Authorization": f"Bearer {token()}"}
    listed = await app.handlers.integration_grants_collection(
        BffHttpRequest("GET", "https://api.test/api/v1/grants", headers)
    )
    assert listed.status_code == 200
    assert json.loads(listed.text)["availableClients"] == ["client-allowed", "client-other"]
    denied = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps(
                {
                    "chronicleId": "c1",
                    "scopes": ["memory.read"],
                    "clientId": "client-not-allowed",
                }
            ).encode(),
        )
    )
    assert denied.status_code == 422
    assert "not allowed" in json.loads(denied.text)["detail"]
    allowed = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps(
                {
                    "chronicleId": "c1",
                    "scopes": ["memory.read"],
                    "clientId": "client-allowed",
                }
            ).encode(),
        )
    )
    assert allowed.status_code == 201
    assert json.loads(allowed.text)["clientId"] == "client-allowed"


async def test_grants_deny_cross_household_observer_and_external_tokens() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store, role="Observer")
    token, verifier = token_fixture("access_as_user")
    app = create_bff_application(
        PROD,
        store=store,
        authentication=BffAuthentication(verifier=verifier),
    )
    headers = {"Authorization": f"Bearer {token()}"}
    observer = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps({"chronicleId": "c1", "scopes": ["memory.read"]}).encode(),
        )
    )
    assert observer.status_code == 422
    external = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "GET",
            "https://api.test/api/v1/grants",
            {"Authorization": f"Bearer {token('memory.read')}"},
        )
    )
    assert external.status_code == 403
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
        },
    )
    cross = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps({"chronicleId": "c2", "scopes": ["memory.read"]}).encode(),
        )
    )
    assert cross.status_code == 403
    principal = AuthenticatedPrincipal("subject-1", "Nana", ISSUER, scopes=("access_as_user",))
    assert principal.has_scope("access_as_user")


def test_bff_auth_from_settings_variants_and_scope_helper() -> None:
    from memorywell_bff.auth import BffAuthentication, has_required_scope

    for environment, flag, expected in (
        ("dev", "1", True),
        ("development", "yes", True),
        ("DEV", "on", True),
        ("staging", "true", False),
        ("dev", "false", False),
    ):
        auth = BffAuthentication.from_settings(
            {"DEPLOYMENT_ENVIRONMENT": environment, "DEV_SYNTHETIC_USERS_ENABLED": flag}
        )
        assert auth.synthetic_enabled is expected
    azure_env = BffAuthentication.from_settings(
        {"AZURE_FUNCTIONS_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}
    )
    assert azure_env.synthetic_enabled is True
    assert has_required_scope(
        AuthenticatedPrincipal("subject-1", "Nana", ISSUER, scopes=("memory.read",)),
        "memory.read",
    )
    assert not has_required_scope(
        AuthenticatedPrincipal("subject-1", "Nana", ISSUER, scopes=("memory.read",)),
        "memory.write",
    )
    assert (
        BffAuthentication().authenticate(BffHttpRequest("GET", "https://api.test/api/session"))
        is None
    )
    assert (
        BffAuthentication().authenticate(
            BffHttpRequest("GET", "https://api.test/api/session", {"Authorization": "Basic abc"})
        )
        is None
    )


async def test_integration_grant_handler_edge_cases() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    token, verifier = token_fixture("access_as_user")
    app = create_bff_application(
        {**PROD, "INTEGRATION_ALLOWED_SCOPES": "memory.read,media.read"},
        store=store,
        authentication=BffAuthentication(verifier=verifier),
    )
    headers = {"Authorization": f"Bearer {token()}"}

    preflight = await app.handlers.integration_grants_collection(
        BffHttpRequest("OPTIONS", "https://api.test/api/v1/grants", headers)
    )
    assert preflight.status_code == 204
    assert (
        await app.handlers.integration_grant_revoke(
            BffHttpRequest("OPTIONS", "https://api.test/api/v1/grants/x/revoke", headers)
        )
    ).status_code == 204
    unauth_list = await app.handlers.integration_grants_collection(
        BffHttpRequest("GET", "https://api.test/api/v1/grants")
    )
    assert unauth_list.status_code == 401
    unauth_create = await app.handlers.integration_grants_collection(
        BffHttpRequest("POST", "https://api.test/api/v1/grants", {})
    )
    assert unauth_create.status_code == 401
    unauth_revoke = await app.handlers.integration_grant_revoke(
        BffHttpRequest("POST", "https://api.test/api/v1/grants/x/revoke")
    )
    assert unauth_revoke.status_code == 401

    malformed = await app.handlers.integration_grants_collection(
        BffHttpRequest("POST", "https://api.test/api/v1/grants", headers, b"{")
    )
    assert malformed.status_code == 400
    non_object = await app.handlers.integration_grants_collection(
        BffHttpRequest("POST", "https://api.test/api/v1/grants", headers, b"[]")
    )
    assert non_object.status_code == 400
    missing_chronicle = await app.handlers.integration_grants_collection(
        BffHttpRequest("POST", "https://api.test/api/v1/grants", headers, b"{}")
    )
    assert missing_chronicle.status_code == 422
    missing_target = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps({"chronicleId": "missing", "scopes": ["memory.read"]}).encode(),
        )
    )
    assert missing_target.status_code == 404
    await store.upsert_async("chronicles", {"id": "c-broken", "householdId": " "})
    broken_target = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps({"chronicleId": "c-broken", "scopes": ["memory.read"]}).encode(),
        )
    )
    assert broken_target.status_code == 404
    disallowed_scope = await app.handlers.integration_grants_collection(
        BffHttpRequest(
            "POST",
            "https://api.test/api/v1/grants",
            headers,
            json.dumps({"chronicleId": "c1", "scopes": ["memory.write"]}).encode(),
        )
    )
    assert disallowed_scope.status_code == 422
    unknown_revoke = await app.handlers.integration_grant_revoke(
        BffHttpRequest("POST", "https://api.test/api/v1/grants/missing/revoke", headers)
    )
    assert unknown_revoke.status_code == 404
    empty_revoke = await app.handlers.integration_grant_revoke(
        BffHttpRequest("POST", "https://api.test/api/v1/grants//revoke", headers)
    )
    assert empty_revoke.status_code == 400

    app.handlers.integrations = None
    assert (
        await app.handlers.integration_grants_collection(
            BffHttpRequest("GET", "https://api.test/api/v1/grants", headers)
        )
    ).status_code == 503
    assert (
        await app.handlers.integration_grant_revoke(
            BffHttpRequest("POST", "https://api.test/api/v1/grants/x/revoke", headers)
        )
    ).status_code == 503


async def test_integration_service_unconfigured_and_scope_edges() -> None:
    from memorywell_bff.authorization import BffAuthorizationService
    from memorywell_bff.integrations import BffIntegrationService

    class UnconfiguredStore:
        is_configured = False

    service = BffIntegrationService(
        UnconfiguredStore(),
        BffAuthorizationService(InMemoryBffCosmosStore()),
        allowed_scopes=("memory.read",),
    )
    browser = AuthenticatedPrincipal("subject-1", "Nana", ISSUER, scopes=("access_as_user",))
    assert (await service.list_async(None)).status_code == 401
    assert (await service.list_async(AuthenticatedPrincipal("s", "N", ISSUER))).status_code == 403
    assert (await service.list_async(browser)).status_code == 503
    assert (await service.create_async(browser, "{}")).status_code == 503
    assert (await service.revoke_async(browser, "x")).status_code == 503

    store = InMemoryBffCosmosStore()
    await seed(store)
    service = BffIntegrationService(
        store, BffAuthorizationService(store), allowed_scopes=("memory.read",)
    )
    forbidden = await service.create_async(
        browser,
        json.dumps({"chronicleId": "c1", "scopes": ["memory.read"], "userId": "other"}),
    )
    assert forbidden.status_code == 403


async def test_direct_api_cors_allows_only_configured_origin_and_rejects_spoofed_identity() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    settings = {**PROD, "CORS_ALLOWED_ORIGINS": "https://web.example"}
    app = create_bff_application(settings, store=store)

    preflight = await app.handlers.session_handler(
        BffHttpRequest(
            "OPTIONS",
            "https://api.test/api/session",
            {
                "Origin": "https://web.example",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            },
        )
    )
    assert preflight.status_code == 204
    assert preflight.headers["Access-Control-Allow-Origin"] == "https://web.example"
    assert preflight.headers["Access-Control-Allow-Headers"] == "Authorization, Content-Type"

    denied = await app.handlers.session_handler(
        BffHttpRequest(
            "OPTIONS",
            "https://api.test/api/session",
            {"Origin": "https://evil.example", "Access-Control-Request-Headers": "Authorization"},
        )
    )
    assert denied.status_code == 204
    assert "Access-Control-Allow-Origin" not in denied.headers

    spoofed = await app.handlers.session_handler(
        BffHttpRequest(
            "GET",
            "https://api.test/api/session",
            {"Origin": "https://web.example", **synthetic_header()},
        )
    )
    assert spoofed.status_code == 401
    assert "Set-Cookie" not in spoofed.headers
    assert "memberships" not in spoofed.text
    assert (
        "Access-Control-Allow-Origin" not in spoofed.headers
        or spoofed.headers["Access-Control-Allow-Origin"] == "https://web.example"
    )
