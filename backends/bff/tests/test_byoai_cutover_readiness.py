"""Integrated offline readiness checks for the single-cutover BYOAI architecture."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from memorywell_bff.application import create_bff_application
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore

ROOT = Path(__file__).resolve().parents[3]
DEV = {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}


def synthetic_headers(user_id: str = "owner-1") -> dict[str, str]:
    payload = {"identityProvider": "aad", "userId": user_id, "userDetails": "Owner"}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


async def seed(store: InMemoryBffCosmosStore) -> None:
    await store.upsert_async("households", {"id": "h1", "name": "Synthetic Family"})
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
            "displayAlias": {"c1": "Nana"},
        },
    )


async def test_manual_capture_report_and_review_work_without_ai_or_messaging() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    app = create_bff_application(DEV, store=store)
    headers = synthetic_headers()
    created = await app.handlers.collection(
        "memories",
        BffHttpRequest(
            "POST",
            "https://api.test/api/memories",
            headers,
            json.dumps(
                {
                    "chronicleId": "c1",
                    "contributorId": "contrib-1",
                    "text": "A manual memory without AI or queues",
                    "date": "2026-12-29",
                    "tags": ["synthetic", "manual"],
                }
            ).encode(),
        ),
    )
    assert created.status_code == 201
    memory = json.loads(created.text)
    for retired in ("embedding", "promptId", "guardianStatus", "changeFeedProcessed"):
        assert retired not in memory

    report = await app.handlers.review_report(
        BffHttpRequest(
            "POST",
            "https://api.test/api/review/report",
            headers,
            json.dumps(
                {"memoryId": memory["id"], "reason": "Please review this manual memory"}
            ).encode(),
        )
    )
    assert report.status_code == 201
    flag = json.loads(report.text)
    assert flag["reason"].startswith("Human report:")
    assert flag["status"] == "pending"
    assert flag["type"] == "memory"

    listed = await app.handlers.collection(
        "flags",
        BffHttpRequest("GET", "https://api.test/api/flags?chronicleId=c1", headers),
    )
    assert listed.status_code == 200
    assert any(item["id"] == flag["id"] for item in json.loads(listed.text))

    # No provider/event/queue settings are configured; the app must still be healthy/ready.
    health = await app.handlers.health(BffHttpRequest("GET", "https://api.test/api/health"))
    assert health.status_code == 200
    assert json.loads(health.text)["status"] == "ok"


async def test_openapi_exposes_target_surfaces_and_no_retired_ai_routes() -> None:
    app = create_bff_application(DEV, store=InMemoryBffCosmosStore())
    response = await app.handlers.openapi(
        BffHttpRequest("GET", "https://api.test/api/openapi.json")
    )
    assert response.status_code == 200
    paths = json.loads(response.text)["paths"]
    for path in (
        "/api/session",
        "/api/households",
        "/api/memories",
        "/api/review/report",
        "/api/review/alias/{flagId}/apply",
        "/api/v1/chronicles",
        "/api/v1/chronicles/{chronicleId}/memories",
        "/api/v1/chronicles/{chronicleId}/memories/{id}/media",
        "/api/v1/chronicles/{chronicleId}/memories/{id}/transcript",
        "/api/v1/grants",
        "/api/mcp",
        "/api/.well-known/oauth-protected-resource",
    ):
        assert path in paths, path
    for retired in paths:
        assert "prompts" not in retired
        assert "events" not in retired
        assert "digests" not in retired
        assert "transcription" not in retired


def test_release_documents_reconcile_remediation_and_owner_gates() -> None:
    adr = (ROOT / "docs/adr/0008-byoai-cutover.md").read_text(encoding="utf-8").lower()
    readiness = (ROOT / "docs/BYOAI_RELEASE_READINESS.md").read_text(encoding="utf-8").lower()
    for phrase in (
        "verified oauth client",
        "legacy/unbound grants",
        "blob:",
        "media hash",
        "request id",
        "swa free",
        "rollback",
    ):
        assert phrase in adr, phrase
    for phrase in (
        "237",
        "owner",
        "restore drill",
        "swa free",
        "required",
        "sonarcloud",
        "#522",
        "re-consent",
        "no live",
    ):
        assert phrase in readiness, phrase
    assert "remote verification pending" not in readiness
    assert "remote-verification-pending" not in readiness


def test_source_workspace_has_no_retired_runtime_or_ai_dependency() -> None:
    for retired_path in (
        "backends/workers",
        "apps/web-chat",
        "infra/eventgrid.bicep",
        "infra/modules/eventgrid.bicep",
        "infra/modules/dlqalert.bicep",
        "infra/modules/functions.bicep",
        "infra/modules/postgres.bicep",
        "infra/modules/postgres-stack.bicep",
    ):
        assert not (ROOT / retired_path).exists(), retired_path

    for pyproject in ("backends/core/pyproject.toml", "backends/bff/pyproject.toml"):
        text = (ROOT / pyproject).read_text(encoding="utf-8")
        for retired_dependency in ("azure-eventgrid", "azure-storage-queue", "psycopg", "openai"):
            assert retired_dependency not in text, (pyproject, retired_dependency)
    cosmos = (ROOT / "infra/modules/cosmos.bicep").read_text(encoding="utf-8")
    for retired_container in (
        "name: 'prompts'",
        "name: 'digests'",
        "name: 'leases'",
        "name: 'consumerEvents'",
    ):
        assert retired_container not in cosmos
    for expected_container in (
        "name: 'integrationGrants'",
        "name: 'auditEvents'",
        "name: 'idempotencyKeys'",
        "name: 'rateLimits'",
    ):
        assert expected_container in cosmos
    assert "vectorEmbeddingPolicy" not in cosmos
    swa = (ROOT / "infra/modules/swa.bicep").read_text(encoding="utf-8")
    assert "param sku string = 'Free'" in swa
    assert "staticSites/config" not in swa
    web_config = (ROOT / "apps/web-shell/public/staticwebapp.config.json").read_text(
        encoding="utf-8"
    )
    assert ".auth" not in web_config
    assert '"statusCode": 404' in web_config
    assert (ROOT / "apps/web-shell/public/memorywell-config.js").is_file()
