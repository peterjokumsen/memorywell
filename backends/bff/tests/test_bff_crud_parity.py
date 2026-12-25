import json
from pathlib import Path

from memorywell_bff.crud import BffCrudService
from memorywell_bff.openapi import OpenApiContract
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal

OWNER = AuthenticatedPrincipal("user-1", "Nana")
OBSERVER = AuthenticatedPrincipal("observer-1", "Observer")


async def seed_membership(store, household_id, user_id, role, contributor_id=None, provider="aad"):
    document = {
        "id": contributor_id or f"contrib-{household_id}-{user_id}",
        "householdId": household_id,
        "userId": user_id,
        "name": user_id,
        "role": role,
    }
    if provider is not None:
        document["identityProvider"] = provider
    await store.upsert_async("contributors", document)
    return document


async def test_collection_create_requires_fields_and_uses_server_owned_identity() -> None:
    store = InMemoryBffCosmosStore()
    await store.upsert_async(
        "instance",
        {
            "id": "owner",
            "identityProvider": "aad",
            "userId": "user-1",
            "status": "pending",
        },
    )
    service = BffCrudService(store)
    missing = await service.collection_async(OWNER, "households", "POST", {}, {"name": " "})
    assert missing.status_code == 400
    assert missing.body == "Missing name"
    created = await service.collection_async(
        OWNER,
        "households",
        "POST",
        {},
        {"id": "caller-id", "createdAt": "caller-time", "name": "Family"},
    )
    assert created.status_code == 201
    document = json.loads(created.body)
    assert document["id"] != "caller-id"
    assert document["createdAt"] != "caller-time"
    assert document["name"] == "Family"


async def test_list_filters_deleted_and_can_include_them() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h1", "name": "Theo"})
    await store.upsert_async("memories", {"id": "active", "householdId": "h1", "chronicleId": "c1"})
    await store.upsert_async(
        "memories",
        {
            "id": "deleted",
            "householdId": "h1",
            "chronicleId": "c1",
            "isDeleted": True,
            "deletedAt": "now",
        },
    )
    await store.upsert_async("memories", {"id": "other", "householdId": "h1", "chronicleId": "c2"})
    service = BffCrudService(store)
    visible = await service.collection_async(OWNER, "memories", "GET", {"chronicleId": "c1"}, None)
    all_docs = await service.collection_async(
        OWNER, "memories", "GET", {"householdId": "h1", "includeDeleted": "true"}, None
    )
    assert len(json.loads(visible.body)) == 1
    assert len(json.loads(all_docs.body)) == 3


async def test_item_update_delete_and_read_preserve_soft_delete_behavior() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    await store.upsert_async(
        "chronicles",
        {
            "id": "c1",
            "householdId": "h1",
            "name": "Before",
            "createdAt": "then",
        },
    )
    service = BffCrudService(store)
    patched = await service.item_async(
        OWNER,
        "chronicles",
        "c1",
        "PATCH",
        {},
        {"name": "After", "createdAt": "overwritten"},
    )
    assert patched.status_code == 200
    patched_doc = json.loads(patched.body)
    assert patched_doc["name"] == "After"
    assert patched_doc["createdAt"] == "then"
    deleted = await service.item_async(OWNER, "chronicles", "c1", "DELETE", {}, None)
    assert deleted.status_code == 204
    assert deleted.body == ""
    hidden = await service.item_async(OWNER, "chronicles", "c1", "GET", {}, None)
    included = await service.item_async(
        OWNER, "chronicles", "c1", "GET", {"includeDeleted": "true"}, None
    )
    assert hidden.status_code == 404
    assert included.status_code == 200
    assert json.loads(included.body)["isDeleted"] is True


async def test_put_replaces_fields_and_retains_creation_and_partition_data() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    await store.upsert_async(
        "chronicles",
        {
            "id": "c1",
            "householdId": "h1",
            "name": "Old",
            "extra": "gone",
            "createdAt": "then",
        },
    )
    service = BffCrudService(store)
    result = await service.item_async(OWNER, "chronicles", "c1", "PUT", {}, {"name": "New"})
    assert result.status_code == 200
    document = json.loads(result.body)
    assert document == {
        "id": "c1",
        "createdAt": "then",
        "name": "New",
        "householdId": "h1",
    }


async def test_missing_item_and_unknown_filter_and_authorize_before_not_found() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    await seed_membership(store, "h1", "observer-1", "Observer")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    service = BffCrudService(store)
    empty = await service.collection_async(OWNER, "chronicles", "GET", {"householdId": "h2"}, None)
    other = await service.collection_async(OWNER, "chronicles", "GET", {"householdId": "h2"}, None)
    missing = await service.item_async(
        OWNER, "chronicles", "missing", "PATCH", {"householdId": "h1"}, {"name": "Updated"}
    )
    forbidden = await service.item_async(
        OBSERVER, "chronicles", "missing", "PATCH", {"householdId": "h1"}, {"name": "Updated"}
    )
    assert other.status_code == 403
    assert missing.status_code == 404
    assert missing.body == "Not found"
    assert forbidden.status_code == 403
    assert forbidden.body == "Forbidden"
    assert empty.status_code == 403


async def test_options_succeeds_without_cosmos_configuration() -> None:
    class UnconfiguredStore(InMemoryBffCosmosStore):
        @property
        def is_configured(self) -> bool:
            return False

    service = BffCrudService(UnconfiguredStore())
    result = await service.collection_async(OWNER, "households", "OPTIONS", {}, None)
    assert result.status_code == 204


def test_openapi_contract_matches_repository_spec_and_has_routes() -> None:
    spec = json.loads(OpenApiContract.build())
    assert spec["openapi"] == "3.0.0"
    path = Path(__file__).resolve().parents[1] / "openapi.json"
    assert spec == json.loads(path.read_text(encoding="utf-8"))
    assert spec["paths"]["/api/alias-history"]["get"]
    assert spec["paths"]["/api/households/{id}"]["patch"]
    assert spec["paths"]["/api/review/alias/{flagId}/apply"]["post"]
    assert spec["paths"]["/api/invites/claim"]["post"]
    assert spec["paths"]["/api/session"]["get"]
    assert (
        spec["paths"]["/api/session"]["get"]["responses"]["200"]["content"]["application/json"][
            "schema"
        ]["$ref"]
        == "#/components/schemas/Session"
    )
    assert "Session" in spec["components"]["schemas"]
    assert (
        spec["paths"]["/api/households"]["post"]["requestBody"]["content"]["application/json"][
            "schema"
        ]["$ref"]
        == "#/components/schemas/Households"
    )
