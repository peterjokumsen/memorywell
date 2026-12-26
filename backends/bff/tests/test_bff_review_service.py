import asyncio
import json

import pytest

from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.review import BffReviewService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal


def owner(user_id="user-1"):
    return AuthenticatedPrincipal(user_id, "Owner", "aad")


async def seed_review(store, flag_status="pending", flag_extra=None):
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
            "displayAlias": {"c1": "Granny"},
        },
    )
    flag = {
        "id": "f1",
        "householdId": "h1",
        "chronicleId": "c1",
        "contributorId": "contrib-1",
        "memoryId": "m1",
        "type": "alias",
        "status": flag_status,
        "requestedAlias": "Nana",
        "reason": "alias",
        "score": 0.5,
    }
    if flag_extra:
        flag.update(flag_extra)
    await store.upsert_async("flags", flag)
    return flag


async def test_owner_applies_alias_atomically_and_returns_updated_flag() -> None:
    store = InMemoryBffCosmosStore()
    await seed_review(store)
    service = BffReviewService(store, BffAuthorizationService(store))
    result = await service.apply_alias_async(owner(), "f1")
    assert result.status_code == 200
    body = json.loads(result.body)
    assert body["status"] == "approved"
    contributor = await store.find_async("contributors", "contrib-1", "h1")
    assert contributor["displayAlias"]["c1"] == "Nana"
    history = await store.list_async("aliasHistory", {})
    assert len(history) == 1
    assert history[0]["previousAlias"] == "Granny"
    assert history[0]["newAlias"] == "Nana"
    assert history[0]["sourceFlagId"] == "f1"
    second = await service.apply_alias_async(owner(), "f1")
    assert second.status_code == 200
    assert len(await store.list_async("aliasHistory", {})) == 1


async def test_legacy_string_alias_is_normalised_and_preserved_as_fallback() -> None:
    store = InMemoryBffCosmosStore()
    await seed_review(
        store,
        flag_extra={"householdId": None},
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
            "displayAlias": "Granny",
        },
    )
    service = BffReviewService(store, BffAuthorizationService(store))
    result = await service.apply_alias_async(owner(), "f1")
    assert result.status_code == 200
    contributor = await store.find_async("contributors", "contrib-1", "h1")
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert contributor["displayAlias"]["*"] == "Granny"


async def test_unauthenticated_non_owner_and_invalid_flags_are_rejected() -> None:
    store = InMemoryBffCosmosStore()
    await seed_review(store)
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-2",
            "householdId": "h1",
            "userId": "observer-1",
            "name": "Observer",
            "role": "Observer",
            "identityProvider": "aad",
        },
    )
    service = BffReviewService(store, BffAuthorizationService(store))
    assert (await service.apply_alias_async(None, "f1")).status_code == 401
    assert (
        await service.apply_alias_async(
            AuthenticatedPrincipal("observer-1", "Observer", "aad"), "f1"
        )
    ).status_code == 403
    assert (
        await service.apply_alias_async(AuthenticatedPrincipal("other-owner", "Other", "aad"), "f1")
    ).status_code == 403
    assert (await service.apply_alias_async(owner(), "missing")).status_code == 404
    assert (await service.apply_alias_async(owner(), " ")).status_code == 400

    class UnconfiguredStore(InMemoryBffCosmosStore):
        @property
        def is_configured(self):
            return False

    missing_contributor = await BffReviewService(
        UnconfiguredStore(), BffAuthorizationService(UnconfiguredStore())
    ).apply_alias_async(owner(), "f1")
    assert missing_contributor.status_code == 503

    other = InMemoryBffCosmosStore()
    await seed_review(other)
    await other.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    await other.upsert_async(
        "flags",
        {
            "id": "f2",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "type": "memory",
        },
    )
    not_alias = await BffReviewService(other, BffAuthorizationService(other)).apply_alias_async(
        owner(), "f2"
    )
    assert not_alias.status_code == 400
    await other.upsert_async(
        "flags",
        {
            "id": "f3",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "type": "alias",
            "status": "pending",
        },
    )
    missing_alias = await BffReviewService(other, BffAuthorizationService(other)).apply_alias_async(
        owner(), "f3"
    )
    assert missing_alias.status_code == 400
    await other.upsert_async(
        "flags",
        {
            "id": "f4",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "missing",
            "type": "alias",
            "status": "pending",
            "requestedAlias": "Nana",
        },
    )
    missing_contrib = await BffReviewService(
        other, BffAuthorizationService(other)
    ).apply_alias_async(owner(), "f4")
    assert missing_contrib.status_code == 404


async def test_concurrent_applies_only_write_once() -> None:
    store = InMemoryBffCosmosStore()
    await seed_review(store)
    service = BffReviewService(store, BffAuthorizationService(store))
    results = await asyncio.gather(
        service.apply_alias_async(owner(), "f1"),
        service.apply_alias_async(owner(), "f1"),
    )
    assert all(result.status_code == 200 for result in results)
    assert len(await store.list_async("aliasHistory", {})) == 1


@pytest.mark.parametrize("failure_entity", ["contributors", "aliasHistory", "flags"])
async def test_write_failures_roll_back_atomically(failure_entity) -> None:
    inner = InMemoryBffCosmosStore()
    await seed_review(inner)
    failed = False

    class FailingStore:
        @property
        def is_configured(self):
            return True

        async def list_async(self, entity, filters):
            return await inner.list_async(entity, filters)

        async def find_async(self, entity, document_id, partition_key):
            return await inner.find_async(entity, document_id, partition_key)

        async def upsert_async(self, entity, document):
            nonlocal failed
            if entity == failure_entity and not failed:
                failed = True
                raise RuntimeError("write failed")
            await inner.upsert_async(entity, document)

        async def delete_async(self, entity, document_id, partition_key):
            await inner.delete_async(entity, document_id, partition_key)

    service = BffReviewService(FailingStore(), BffAuthorizationService(FailingStore()))
    result = await service.apply_alias_async(owner(), "f1")
    assert result.status_code == 500
    assert "no changes were kept" in result.body.lower()
    contributor = await inner.find_async("contributors", "contrib-1", "h1")
    assert contributor["displayAlias"]["c1"] == "Granny"
    assert await inner.list_async("aliasHistory", {}) == []
    flag = await inner.find_async("flags", "f1", None)
    assert flag["status"] == "pending"


async def test_missing_household_flag_resolves_from_chronicle() -> None:
    store = InMemoryBffCosmosStore()
    await seed_review(store, flag_extra={"householdId": None})
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    result = await BffReviewService(store, BffAuthorizationService(store)).apply_alias_async(
        owner(), "f1"
    )
    assert result.status_code == 200
