import json

from memorywell_bff.adapters import BffDocumentStore
from memorywell_bff.auth import BffAuthentication
from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.http import BffCorsPolicy, BffHandlers, BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.invites import InviteClaimService
from memorywell_core.security import AuthenticatedPrincipal, CorsPolicySettings


def owner():
    return AuthenticatedPrincipal("user-1", "Owner", "aad")


def invitee():
    return AuthenticatedPrincipal("user-invitee", "Invitee", "aad")


async def seed_household(store):
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})


async def test_creating_invite_issues_one_time_token_and_claim_uses_it_once() -> None:
    store = InMemoryBffCosmosStore()
    await seed_household(store)
    crud = BffCrudService(store)
    created = await crud.collection_async(
        owner(),
        "invites",
        "POST",
        {},
        {
            "householdId": "h1",
            "role": "Full Contributor",
            "canonicalRelation": "Cousin",
            "displayAlias": "",
        },
    )
    assert created.status_code == 201
    body = json.loads(created.body)
    token = body["token"]
    assert token
    assert "tokenHash" not in body
    assert "code" not in body
    documents = BffDocumentStore(store)
    claims = InviteClaimService(documents)
    result = await claims.claim_async(invitee(), token, "Nana")
    assert result.succeeded
    assert result.status_code == 200
    assert "token" not in json.dumps(result.document)
    again = await claims.claim_async(invitee(), token, "Nana")
    assert again.status_code == 409
    contributors = await store.list_async("contributors", {"householdId": "h1"})
    assert len(contributors) == 2
    invitee_doc = next(item for item in contributors if item["userId"] == "user-invitee")
    assert invitee_doc["role"] == "Full Contributor"
    assert invitee_doc["displayAlias"]["c1"] == "Nana"
    invite = await store.find_async("invites", body["id"], "h1")
    assert invite["status"] == "claimed"
    assert "code" not in invite
    assert "token" not in invite
    listed = await crud.collection_async(owner(), "invites", "GET", {"householdId": "h1"}, None)
    assert "token" not in listed.body
    assert "tokenHash" not in listed.body


async def test_claim_route_accepts_query_token_with_body_alias_and_handles_errors() -> None:
    store = InMemoryBffCosmosStore()
    await seed_household(store)
    crud = BffCrudService(store)
    created = await crud.collection_async(owner(), "invites", "POST", {}, {"householdId": "h1"})
    token = json.loads(created.body)["token"]
    documents = BffDocumentStore(store)
    claims = InviteClaimService(documents)
    auth = BffAuthorizationService(store)
    from memorywell_bff.instance_owner import BffInstanceOwnerService
    from memorywell_bff.review import BffReviewService
    from memorywell_bff.session import BffSessionService

    handlers = BffHandlers(
        authentication=BffAuthentication.from_settings(
            {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}
        ),
        crud=crud,
        review=BffReviewService(store, auth),
        cors=BffCorsPolicy(CorsPolicySettings.from_value("https://family.example")),
        invite_claims=claims,
        session=BffSessionService(auth, BffInstanceOwnerService(store), store),
        uploads=None,
        legacy=None,
        store=store,
    )
    import base64

    header = base64.b64encode(
        json.dumps(
            {"identityProvider": "aad", "userId": "user-invitee", "userDetails": "I"}
        ).encode()
    ).decode()
    request = BffHttpRequest(
        "POST",
        f"http://localhost/api/invites/claim?token={token}",
        {"x-ms-client-principal": header, "Origin": "https://family.example"},
        json.dumps({"displayAlias": "Nana"}).encode(),
    )
    response = await handlers.invite_claim(request)
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "https://family.example"

    unauth = await handlers.invite_claim(
        BffHttpRequest("POST", "http://localhost/api/invites/claim", {}, b"{}")
    )
    assert unauth.status_code == 400
    malformed = await handlers.invite_claim(
        BffHttpRequest(
            "POST",
            "http://localhost/api/invites/claim",
            {"x-ms-client-principal": header},
            b"not-json",
        )
    )
    assert malformed.status_code == 400
    missing = await handlers.invite_claim(
        BffHttpRequest(
            "POST",
            "http://localhost/api/invites/claim",
            {"x-ms-client-principal": header},
            b"{}",
        )
    )
    assert missing.status_code == 400
    preflight = await handlers.invite_claim(
        BffHttpRequest(
            "OPTIONS",
            "http://localhost/api/invites/claim",
            {"Origin": "https://family.example"},
        )
    )
    assert preflight.status_code == 204
    assert "Access-Control-Allow-Methods" in preflight.headers


async def test_session_route_returns_server_authoritative_state_and_crud_bad_json() -> None:
    store = InMemoryBffCosmosStore()
    await seed_household(store)
    auth = BffAuthorizationService(store)
    from memorywell_bff.instance_owner import BffInstanceOwnerService
    from memorywell_bff.review import BffReviewService
    from memorywell_bff.session import BffSessionService

    session = BffSessionService(auth, BffInstanceOwnerService(store), store)
    handlers = BffHandlers(
        authentication=BffAuthentication.from_settings(
            {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}
        ),
        crud=BffCrudService(store),
        review=BffReviewService(store, auth),
        cors=BffCorsPolicy(CorsPolicySettings.from_value("https://family.example")),
        invite_claims=InviteClaimService(BffDocumentStore(store)),
        session=session,
        uploads=None,
        legacy=None,
        store=store,
    )
    import base64

    header = base64.b64encode(
        json.dumps({"identityProvider": "aad", "userId": "user-1", "userDetails": "Owner"}).encode()
    ).decode()
    result = await handlers.session_handler(
        BffHttpRequest("GET", "http://localhost/api/session", {"x-ms-client-principal": header})
    )
    assert result.status_code == 200
    body = json.loads(result.text)
    assert body["status"] == "ready"
    assert body["memberships"][0]["householdId"] == "h1"
    malformed = await handlers.collection(
        "chronicles",
        BffHttpRequest(
            "POST",
            "http://localhost/api/chronicles?householdId=h1",
            {"x-ms-client-principal": header},
            b"{",
        ),
    )
    assert malformed.status_code == 400
