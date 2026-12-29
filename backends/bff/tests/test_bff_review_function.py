import base64
import json

from memorywell_bff.application import create_bff_application
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore


def auth_header(user_id="owner-1"):
    payload = {
        "identityProvider": "aad",
        "userId": user_id,
        "userDetails": "Owner",
    }
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


async def seed(store):
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "owner-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
            "displayAlias": {"c1": "Granny"},
        },
    )
    await store.upsert_async(
        "flags",
        {
            "id": "f1",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "type": "alias",
            "status": "pending",
            "requestedAlias": "Nana",
        },
    )


async def test_review_alias_apply_route_post_options_and_unauthenticated() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    handlers = create_bff_application(
        {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}, store=store
    ).handlers
    posted = await handlers.review_alias_apply(
        BffHttpRequest(
            "POST",
            "http://localhost/api/review/alias/f1/apply",
            {**auth_header(), "Origin": "https://family.example"},
        )
    )
    assert posted.status_code == 200
    assert json.loads(posted.text)["status"] == "approved"
    options = await handlers.review_alias_apply(
        BffHttpRequest(
            "OPTIONS",
            "http://localhost/api/review/alias/f1/apply",
            {"Origin": "https://family.example"},
        )
    )
    assert options.status_code == 204
    unauth = await handlers.review_alias_apply(
        BffHttpRequest("POST", "http://localhost/api/review/alias/f1/apply")
    )
    assert unauth.status_code == 401


async def test_human_report_route_creates_redacted_review_flag_without_ai() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    await store.upsert_async(
        "memories",
        {
            "id": "m1",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "text": "A private detail " * 20,
            "aliasAtWriteTime": "Granny",
        },
    )
    handlers = create_bff_application(
        {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}, store=store
    ).handlers
    report = await handlers.review_report(
        BffHttpRequest(
            "POST",
            "http://localhost/api/review/report",
            auth_header(),
            json.dumps(
                {"memoryId": "m1", "reason": "Please review this memory for privacy"}
            ).encode(),
        )
    )
    assert report.status_code == 201
    flag = json.loads(report.text)
    assert flag["type"] == "memory"
    assert flag["status"] == "pending"
    assert flag["memoryId"] == "m1"
    assert flag["reportedBy"] == "owner-1"
    assert flag["reason"].startswith("Human report:")
    assert len(flag["contentPreview"]) == 160
    repeated = await handlers.review_report(
        BffHttpRequest(
            "POST",
            "http://localhost/api/review/report",
            auth_header(),
            json.dumps({"memoryId": "m1", "reason": "again"}).encode(),
        )
    )
    assert repeated.status_code == 200
    assert json.loads(repeated.text)["id"] == flag["id"]
    invalid = await handlers.review_report(
        BffHttpRequest(
            "POST",
            "http://localhost/api/review/report",
            auth_header(),
            json.dumps({"memoryId": "m1", "reason": ""}).encode(),
        )
    )
    assert invalid.status_code == 422
    malformed = await handlers.review_report(
        BffHttpRequest("POST", "http://localhost/api/review/report", auth_header(), b"{")
    )
    assert malformed.status_code == 400
    missing = await handlers.review_report(
        BffHttpRequest(
            "POST",
            "http://localhost/api/review/report",
            auth_header(),
            json.dumps({"memoryId": "missing", "reason": "check"}).encode(),
        )
    )
    assert missing.status_code == 404
    unauth = await handlers.review_report(
        BffHttpRequest(
            "POST",
            "http://localhost/api/review/report",
            {},
            json.dumps({"memoryId": "m1", "reason": "check"}).encode(),
        )
    )
    assert unauth.status_code == 401
