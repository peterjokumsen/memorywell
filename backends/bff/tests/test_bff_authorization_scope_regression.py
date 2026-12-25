import json

from memorywell_bff.crud import BffCrudService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal


async def seed_membership(store, household_id, user_id, role):
    document = {
        "id": f"contrib-{household_id}-{user_id}",
        "householdId": household_id,
        "userId": user_id,
        "name": user_id,
        "role": role,
        "identityProvider": "aad",
    }
    await store.upsert_async("contributors", document)


async def test_query_scope_cannot_authorize_cross_household_item_reads_or_mutations() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    await seed_membership(store, "h2", "user-2", "Owner")
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h2", "name": "Other"})
    service = BffCrudService(store)
    caller = AuthenticatedPrincipal("user-1", "Nana", "aad")
    read = await service.item_async(caller, "chronicles", "c2", "GET", {"householdId": "h1"}, None)
    patch = await service.item_async(
        caller,
        "chronicles",
        "c2",
        "PATCH",
        {"householdId": "h1"},
        {"name": "Changed"},
    )
    assert read.status_code == 403
    assert patch.status_code == 403
    stored = await store.find_async("chronicles", "c2", "h2")
    assert stored is not None
    assert stored["name"] == "Other"


async def test_collection_creation_cannot_use_caller_scope_to_write_another_household() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    service = BffCrudService(store)
    caller = AuthenticatedPrincipal("user-1", "Nana", "aad")
    result = await service.collection_async(
        caller,
        "chronicles",
        "POST",
        {"householdId": "h1"},
        {"householdId": "h1", "name": "Legit", "unknown": "value"},
    )
    assert result.status_code == 201
    doc = json.loads(result.body)
    assert doc["householdId"] == "h1"
    forged = await service.collection_async(
        caller,
        "chronicles",
        "POST",
        {"householdId": "h2"},
        {"householdId": "h2", "name": "Forged"},
    )
    assert forged.status_code == 403


async def test_body_scope_changes_are_rejected_even_with_both_memberships() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    await seed_membership(store, "h2", "user-1", "Owner")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    service = BffCrudService(store)
    caller = AuthenticatedPrincipal("user-1", "Nana", "aad")
    result = await service.item_async(
        caller,
        "chronicles",
        "c1",
        "PATCH",
        {},
        {"householdId": "h2", "name": "Moved"},
    )
    assert result.status_code == 403
    stored = await store.find_async("chronicles", "c1", "h1")
    assert stored is not None
    assert stored["name"] == "Mila"


async def test_verified_multi_household_membership_keeps_per_household_permissions() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "user-1", "Owner")
    await seed_membership(store, "h2", "user-1", "Observer")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h2", "name": "Other"})
    service = BffCrudService(store)
    caller = AuthenticatedPrincipal("user-1", "Nana", "aad")
    assert (
        await service.collection_async(caller, "chronicles", "GET", {"householdId": "h1"}, None)
    ).status_code == 200
    assert (
        await service.collection_async(caller, "chronicles", "GET", {"householdId": "h2"}, None)
    ).status_code == 200
    assert (
        await service.collection_async(
            caller,
            "chronicles",
            "POST",
            {},
            {"householdId": "h2", "name": "No"},
        )
    ).status_code == 403
