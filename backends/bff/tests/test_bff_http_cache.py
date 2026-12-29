from memorywell_bff.application import create_bff_application
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore


async def test_api_responses_default_to_no_store_cache_control() -> None:
    app = create_bff_application(
        {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"},
        store=InMemoryBffCosmosStore(),
    )

    session = await app.handlers.session_handler(
        BffHttpRequest("GET", "https://example.test/api/session")
    )
    assert session.status_code == 401
    assert session.headers["Cache-Control"] == "no-store"

    health = await app.handlers.health(BffHttpRequest("GET", "https://example.test/api/health"))
    assert health.status_code == 200
    assert health.headers["Cache-Control"] == "no-store"

    openapi = await app.handlers.openapi(
        BffHttpRequest("GET", "https://example.test/api/openapi.json")
    )
    assert openapi.status_code == 200
    assert openapi.headers["Cache-Control"] == "no-store"
