import asyncio
import json

from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.instance_owner import BffInstanceOwnerService
from memorywell_bff.session import BffSessionService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal


def principal(user_id="user-1", details="Nana", provider="aad"):
    return AuthenticatedPrincipal(user_id, details, provider)


async def seed_owner(store, user_id="user-1", provider="aad", status="pending"):
    await store.upsert_async(
        "instance",
        {
            "id": "owner",
            "identityProvider": provider,
            "userId": user_id,
            "status": status,
        },
    )


def make_service(store):
    auth = BffAuthorizationService(store)
    owners = BffInstanceOwnerService(store)
    return BffSessionService(auth, owners, store), BffCrudService(store, auth, None, owners)


async def test_fresh_authenticated_identity_without_bootstrap_is_unassigned() -> None:
    store = InMemoryBffCosmosStore()
    session, _crud = make_service(store)
    result = await session.get_async(principal("stranger"))
    assert result.status_code == 200
    body = json.loads(result.body)
    assert body["status"] == "unassigned"
    assert body["canInitializeHousehold"] is False
    assert body["memberships"] == []


async def test_pending_bootstrap_for_verified_identity_reports_setup_required() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store, "user-1")
    session, _crud = make_service(store)
    result = await session.get_async(principal("user-1"))
    body = json.loads(result.body)
    assert body["status"] == "setup_required"
    assert body["canInitializeHousehold"] is True
    assert body["memberships"] == []


async def test_first_household_creation_consumes_bootstrap_and_creates_owner() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store, "user-1")
    session, crud = make_service(store)
    created = await crud.collection_async(
        principal("user-1"), "households", "POST", {}, {"name": "Family"}
    )
    assert created.status_code == 201
    household = json.loads(created.body)
    assert "setupOperationId" not in household
    assert "setupOwnerVersion" not in household
    owner_doc = await store.find_async("instance", "owner", "owner")
    assert owner_doc is not None
    assert owner_doc["status"] == "claimed"
    assert owner_doc["householdId"] == household["id"]
    assert "claimToken" not in owner_doc
    after = await session.get_async(principal("user-1"))
    body = json.loads(after.body)
    assert body["status"] == "ready"
    assert body["canInitializeHousehold"] is False
    assert len(body["memberships"]) == 1
    assert body["memberships"][0]["householdId"] == household["id"]
    assert body["memberships"][0]["role"] == "Owner"


async def test_wrong_identity_cannot_consume_bootstrap_or_create_household() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store, "user-1")
    _session, crud = make_service(store)
    result = await crud.collection_async(
        principal("intruder"), "households", "POST", {}, {"name": "Nope"}
    )
    assert result.status_code == 403
    assert await store.list_async("households", {}) == []
    owner_doc = await store.find_async("instance", "owner", "owner")
    assert owner_doc is not None
    assert owner_doc["status"] == "pending"


async def test_existing_household_state_is_preserved_and_never_overwritten() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store, "user-1")
    await store.upsert_async("households", {"id": "existing", "name": "Existing"})
    _session, crud = make_service(store)
    result = await crud.collection_async(
        principal("user-1"), "households", "POST", {}, {"name": "New"}
    )
    assert result.status_code == 409
    households = await store.list_async("households", {})
    assert len(households) == 1
    assert households[0]["name"] == "Existing"


async def test_concurrent_bootstrap_attempts_create_only_one_household() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store, "user-1")
    _session, crud = make_service(store)
    results = await asyncio.gather(
        crud.collection_async(principal("user-1"), "households", "POST", {}, {"name": "One"}),
        crud.collection_async(principal("user-1"), "households", "POST", {}, {"name": "Two"}),
    )
    assert sum(1 for result in results if result.status_code == 201) == 1
    assert sum(1 for result in results if result.status_code == 409) == 1
    assert len(await store.list_async("households", {})) == 1
    contributors = await store.list_async("contributors", {})
    assert len(contributors) == 1


async def test_failed_household_write_rolls_back_and_restores_pending_bootstrap() -> None:
    inner = InMemoryBffCosmosStore()
    await seed_owner(inner, "user-1")

    class FailingHouseholdStore:
        @property
        def is_configured(self):
            return True

        async def list_async(self, entity, filters):
            return await inner.list_async(entity, filters)

        async def find_async(self, entity, document_id, partition_key):
            return await inner.find_async(entity, document_id, partition_key)

        async def upsert_async(self, entity, document):
            if entity == "households":
                raise RuntimeError("household write failed")
            await inner.upsert_async(entity, document)

        async def find_versioned_async(self, entity, document_id, partition_key):
            return await inner.find_versioned_async(entity, document_id, partition_key)

        async def replace_if_version_async(self, entity, document, expected):
            return await inner.replace_if_version_async(entity, document, expected)

        async def delete_async(self, entity, document_id, partition_key):
            await inner.delete_async(entity, document_id, partition_key)

        async def delete_if_version_async(self, entity, document_id, pk, expected):
            return await inner.delete_if_version_async(entity, document_id, pk, expected)

    store = FailingHouseholdStore()
    _session, crud = make_service(store)
    result = await crud.collection_async(
        principal("user-1"), "households", "POST", {}, {"name": "Family"}
    )
    assert result.status_code == 500
    assert result.body == "We could not create the initial household. No changes were kept."
    assert await inner.list_async("households", {}) == []
    owner_doc = await inner.find_async("instance", "owner", "owner")
    assert owner_doc is not None
    assert owner_doc["status"] == "pending"


async def test_ambiguous_memberships_are_excluded_from_session() -> None:
    store = InMemoryBffCosmosStore()
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-a",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Nana",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-b",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Nana",
            "role": "Observer",
            "identityProvider": "aad",
        },
    )
    session, _crud = make_service(store)
    body = json.loads((await session.get_async(principal("user-1"))).body)
    assert body["status"] == "unassigned"
    assert body["memberships"] == []


async def test_session_rejects_unauthenticated_principal() -> None:
    store = InMemoryBffCosmosStore()
    session, _crud = make_service(store)
    result = await session.get_async(None)
    assert result.status_code == 401
    assert json.loads(result.body) == {"detail": "Unauthorized"}
