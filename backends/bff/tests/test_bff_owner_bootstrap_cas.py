from memorywell_bff.instance_owner import (
    BffInstanceOwnerService,
    OwnerInitializationStatus,
)
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal


def principal(user_id="user-1", provider="aad"):
    return AuthenticatedPrincipal(user_id, "Nana", provider)


async def seed_owner(store, user_id="user-1", status="pending"):
    await store.upsert_async(
        "instance",
        {
            "id": "owner",
            "identityProvider": "aad",
            "userId": user_id,
            "status": status,
        },
    )


async def test_successful_completion_requires_current_claim_and_persists_link() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    owners = BffInstanceOwnerService(store)
    start = await owners.try_start_initialization_async(principal())
    assert start.started
    assert start.claim_token
    assert start.owner_version
    assert (
        await owners.inspect_claim_async(principal(), start, "h1", "contrib-1")
        is OwnerInitializationStatus.ACTIVE
    )
    assert await owners.complete_initialization_async(principal(), start, "h1", "contrib-1")
    doc = await owners.find_async()
    assert doc is not None
    assert doc["status"] == "claimed"
    assert doc["householdId"] == "h1"
    assert doc["contributorId"] == "contrib-1"
    assert "claimToken" not in doc
    assert (
        await owners.inspect_claim_async(principal(), start, "h1", "contrib-1")
        is OwnerInitializationStatus.COMPLETED
    )


async def test_wrong_claim_token_or_version_cannot_complete_or_rollback() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    owners = BffInstanceOwnerService(store)
    start = await owners.try_start_initialization_async(principal())
    stale = type(start)(
        start.started,
        claim_token="wrong-token",
        owner_version=start.owner_version,
    )
    assert (
        await owners.try_complete_initialization_async(principal(), stale, "h1", "contrib-1")
        is OwnerInitializationStatus.CLAIM_LOST
    )
    assert (
        await owners.try_rollback_initialization_async(principal(), stale, None, None)
        is OwnerInitializationStatus.CLAIM_LOST
    )


async def test_pending_identity_change_between_read_and_claim_prevents_stale_init() -> None:
    store = InMemoryBffCosmosStore()
    await seed_owner(store)
    owners = BffInstanceOwnerService(store)
    assert not (await owners.try_start_initialization_async(principal("other"))).started
    start = await owners.try_start_initialization_async(principal("user-1"))
    assert start.started
    assert (
        await owners.inspect_claim_async(principal("other"), start, None, None)
        is OwnerInitializationStatus.CLAIM_LOST
    )


async def test_versioned_store_cas_rejects_stale_snapshots_and_advances_on_writes() -> None:
    store = InMemoryBffCosmosStore()
    await store.upsert_async("instance", {"id": "doc", "value": 1})
    versioned = await store.find_versioned_async("instance", "doc", "doc")
    assert versioned is not None
    old_version = versioned.version
    updated = await store.replace_if_version_async(
        "instance", {"id": "doc", "value": 2}, old_version
    )
    assert updated is not None
    assert updated.version != old_version
    stale = await store.replace_if_version_async("instance", {"id": "doc", "value": 3}, old_version)
    assert stale is None
    assert (await store.find_async("instance", "doc", "doc"))["value"] == 2
    assert not await store.delete_if_version_async("instance", "doc", "doc", old_version)
    assert await store.delete_if_version_async("instance", "doc", "doc", updated.version)
    assert await store.find_async("instance", "doc", "doc") is None
