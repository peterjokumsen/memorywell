import asyncio

import pytest

from memorywell_bff.crud import BffCrudService
from memorywell_bff.instance_owner import (
    BffInstanceOwnerService,
    OwnerInitializationStart,
    OwnerInitializationStatus,
)
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal

OWNER = AuthenticatedPrincipal("owner-1", "Owner", "aad")


async def pending_store():
    inner = InMemoryBffCosmosStore()
    await inner.upsert_async(
        "instance",
        {
            "id": "owner",
            "identityProvider": "aad",
            "userId": "owner-1",
            "status": "pending",
        },
    )
    return inner, ScriptedStore(inner)


async def create_household(store):
    return await BffCrudService(store).collection_async(
        OWNER, "households", "POST", {}, {"name": "Family"}
    )


class ScriptedStore:
    def __init__(self, inner):
        self.inner = inner
        self.on_upsert = None
        self.on_replace_version = None
        self.on_find_versioned = None
        self.deleted_versions = []

    @property
    def is_configured(self):
        return True

    async def list_async(self, entity, filters):
        return await self.inner.list_async(entity, filters)

    async def find_async(self, entity, document_id, partition_key):
        return await self.inner.find_async(entity, document_id, partition_key)

    async def upsert_async(self, entity, document):
        if self.on_upsert is not None:
            return await self.on_upsert(entity, document)
        await self.inner.upsert_async(entity, document)

    async def find_versioned_async(self, entity, document_id, partition_key):
        if self.on_find_versioned is not None:
            return await self.on_find_versioned(entity, document_id, partition_key)
        return await self.inner.find_versioned_async(entity, document_id, partition_key)

    async def replace_if_version_async(self, entity, document, expected):
        if self.on_replace_version is not None:
            return await self.on_replace_version(entity, document, expected)
        return await self.inner.replace_if_version_async(entity, document, expected)

    async def delete_async(self, entity, document_id, partition_key):
        self.deleted_versions.append(f"{entity}:{document_id}:unconditional")
        await self.inner.delete_async(entity, document_id, partition_key)

    async def delete_if_version_async(self, entity, document_id, partition_key, expected):
        self.deleted_versions.append(f"{entity}:{document_id}:{expected}")
        return await self.inner.delete_if_version_async(
            entity, document_id, partition_key, expected
        )


async def test_stale_setup_after_recovery_writes_nothing_and_preserves_data() -> None:
    inner, store = await pending_store()
    recovered = False

    async def on_replace(entity, document, expected):
        replaced = await inner.replace_if_version_async(entity, document, expected)
        nonlocal recovered
        if not recovered and entity == "instance" and document.get("status") == "initializing":
            recovered = True
            current = await inner.find_versioned_async("instance", "owner", "owner")
            assert current is not None
            recovered_owner = dict(current.document)
            recovered_owner.update(
                {
                    "userId": "recovered-owner",
                    "status": "initializing",
                    "claimToken": "recovery-claim",
                    "claimStartedAt": "2026-12-24T12:00:00.000000Z",
                    "claimMode": "repair",
                }
            )
            assert await inner.replace_if_version_async(
                "instance", recovered_owner, current.version
            )
            await inner.upsert_async(
                "households",
                {"id": "recovered-household", "name": "Recovered"},
            )
            await inner.upsert_async(
                "contributors",
                {
                    "id": "recovered-contributor",
                    "householdId": "recovered-household",
                    "userId": "recovered-owner",
                    "identityProvider": "aad",
                    "role": "Owner",
                },
            )
        return replaced

    store.on_replace_version = on_replace
    result = await create_household(store)
    assert result.status_code != 201
    assert store.deleted_versions == []
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["userId"] == "recovered-owner"
    assert owner["claimToken"] == "recovery-claim"
    households = await inner.list_async("households", {})
    assert len(households) == 1
    assert households[0]["id"] == "recovered-household"
    contributors = await inner.list_async("contributors", {})
    assert any(item["id"] == "recovered-contributor" for item in contributors)


async def test_start_commit_with_lost_response_reconciles_as_started() -> None:
    inner, store = await pending_store()

    async def on_replace(entity, document, expected):
        replaced = await inner.replace_if_version_async(entity, document, expected)
        if entity == "instance" and document.get("status") == "initializing":
            raise TimeoutError("start response lost")
        return replaced

    store.on_replace_version = on_replace
    owners = BffInstanceOwnerService(store)
    start = await owners.try_start_initialization_async(OWNER)
    assert start.started
    assert start.owner_version
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "initializing"
    assert owner["claimToken"] == start.claim_token


async def test_committed_completion_with_lost_response_returns_success_without_compensation() -> (
    None
):
    inner, store = await pending_store()

    async def on_replace(entity, document, expected):
        replaced = await inner.replace_if_version_async(entity, document, expected)
        if entity == "instance" and document.get("status") == "claimed":
            raise TimeoutError("response lost after commit")
        return replaced

    store.on_replace_version = on_replace
    result = await create_household(store)
    assert result.status_code == 201
    assert store.deleted_versions == []
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "claimed"
    households = await inner.list_async("households", {})
    assert len(households) == 1


@pytest.mark.parametrize("ambiguous_entity", ["households", "contributors"])
async def test_ambiguous_household_or_contributor_commit_converges(ambiguous_entity) -> None:
    inner, store = await pending_store()
    injected = False

    async def on_upsert(entity, document):
        nonlocal injected
        await inner.upsert_async(entity, document)
        if not injected and entity == ambiguous_entity:
            injected = True
            raise TimeoutError("response lost after upsert")

    store.on_upsert = on_upsert
    result = await create_household(store)
    assert result.status_code == 201
    assert store.deleted_versions == []
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "claimed"
    assert len(await inner.list_async("households", {})) == 1
    assert len(await inner.list_async("contributors", {})) == 1


async def test_uncommitted_contributor_write_rolls_back_owned_resources() -> None:
    inner, store = await pending_store()

    async def on_upsert(entity, document):
        if entity == "contributors":
            raise TimeoutError("write rejected")
        await inner.upsert_async(entity, document)

    store.on_upsert = on_upsert
    result = await create_household(store)
    assert result.status_code == 500
    assert "No changes were kept" in result.body
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "pending"
    assert await inner.list_async("households", {}) == []
    assert await inner.list_async("contributors", {}) == []
    assert any(entry.startswith("households:") for entry in store.deleted_versions)


async def test_read_failure_during_ambiguous_write_preserves_state_without_cleanup() -> None:
    inner, store = await pending_store()
    fail_household_read = False

    async def on_upsert(entity, document):
        nonlocal fail_household_read
        await inner.upsert_async(entity, document)
        if entity == "households":
            fail_household_read = True
            raise TimeoutError("response lost after household commit")

    async def on_find(entity, document_id, partition_key):
        nonlocal fail_household_read
        if fail_household_read and entity == "households":
            fail_household_read = False
            raise OSError("read unavailable")
        return await inner.find_versioned_async(entity, document_id, partition_key)

    store.on_upsert = on_upsert
    store.on_find_versioned = on_find
    result = await create_household(store)
    assert result.status_code == 500
    assert "operator repair" in result.body.lower()
    assert store.deleted_versions == []
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "initializing"
    assert len(await inner.list_async("households", {})) == 1


async def test_edited_household_is_preserved_when_cleanup_follows_uncommitted_contributor() -> None:
    inner, store = await pending_store()

    async def on_upsert(entity, document):
        if entity == "contributors":
            households = await inner.list_async("households", {})
            assert len(households) == 1
            household_id = households[0]["id"]
            current = await inner.find_versioned_async("households", household_id, household_id)
            assert current is not None
            edited = dict(current.document)
            edited["name"] = "Edited by operator"
            assert await inner.replace_if_version_async("households", edited, current.version)
            raise TimeoutError("contributor write failed")
        await inner.upsert_async(entity, document)

    store.on_upsert = on_upsert
    result = await create_household(store)
    assert result.status_code == 500
    assert "operator repair" in result.body.lower()
    assert store.deleted_versions == []
    households = await inner.list_async("households", {})
    assert len(households) == 1
    assert households[0]["name"] == "Edited by operator"
    assert await inner.list_async("contributors", {}) == []


async def test_owner_service_reports_uncertain_and_lost_states_on_read_failures() -> None:
    inner, store = await pending_store()
    owners = BffInstanceOwnerService(store)
    invalid = OwnerInitializationStart(True)
    assert (
        await owners.inspect_claim_async(OWNER, invalid, None, None)
        is OwnerInitializationStatus.CLAIM_LOST
    )
    assert (
        await owners.try_complete_initialization_async(OWNER, invalid, "h1", "c1")
        is OwnerInitializationStatus.CLAIM_LOST
    )
    assert (
        await owners.try_rollback_initialization_async(OWNER, invalid, None, None)
        is OwnerInitializationStatus.CLAIM_LOST
    )
    start = await owners.try_start_initialization_async(OWNER)
    assert start.started

    async def fail_read(entity, document_id, partition_key):
        raise OSError("owner read unavailable")

    store.on_find_versioned = fail_read
    assert (
        await owners.inspect_claim_async(OWNER, start, None, None)
        is OwnerInitializationStatus.UNCERTAIN
    )
    assert (
        await owners.try_complete_initialization_async(OWNER, start, "h1", "c1")
        is OwnerInitializationStatus.UNCERTAIN
    )
    assert (
        await owners.try_rollback_initialization_async(OWNER, start, None, None)
        is OwnerInitializationStatus.UNCERTAIN
    )
    store.on_find_versioned = None
    wrong = OwnerInitializationStart(
        start.started, claim_token="wrong", owner_version=start.owner_version
    )
    assert (
        await owners.inspect_claim_async(OWNER, wrong, None, None)
        is OwnerInitializationStatus.CLAIM_LOST
    )
    await inner.delete_async("instance", "owner", "owner")
    assert (
        await owners.inspect_claim_async(OWNER, start, None, None)
        is OwnerInitializationStatus.CLAIM_LOST
    )


async def test_setup_claim_read_failure_and_contributor_conflict_fail_closed() -> None:
    inner, store = await pending_store()
    reads = 0

    async def fail_second_instance_read(entity, document_id, partition_key):
        nonlocal reads
        if entity == "instance":
            reads += 1
            if reads == 2:
                raise OSError("claim read failed")
        return await inner.find_versioned_async(entity, document_id, partition_key)

    store.on_find_versioned = fail_second_instance_read
    result = await create_household(store)
    assert result.status_code == 500
    assert "operator repair" in result.body.lower()
    assert store.deleted_versions == []
    assert await inner.list_async("households", {}) == []

    conflict_inner, conflict_store = await pending_store()

    async def foreign_contributor(entity, document):
        if entity == "contributors":
            foreign = dict(document)
            foreign["setupOperationId"] = "foreign-operation"
            await conflict_inner.upsert_async(entity, foreign)
            return
        await conflict_inner.upsert_async(entity, document)

    conflict_store.on_upsert = foreign_contributor
    conflict = await create_household(conflict_store)
    assert conflict.status_code == 409
    assert conflict_store.deleted_versions == []
    owner = await conflict_inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "initializing"


async def test_cancellation_during_setup_rolls_back_owned_writes_and_rethrows() -> None:
    inner, store = await pending_store()

    async def cancel_on_contributor(entity, document):
        await inner.upsert_async(entity, document)
        if entity == "contributors":
            raise asyncio.CancelledError()

    store.on_upsert = cancel_on_contributor
    with pytest.raises(asyncio.CancelledError):
        await create_household(store)
    assert any(entry.startswith("contributors:") for entry in store.deleted_versions)
    assert any(entry.startswith("households:") for entry in store.deleted_versions)
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "pending"
    assert await inner.list_async("households", {}) == []
    assert await inner.list_async("contributors", {}) == []


async def test_version_lookup_failure_still_completes_and_lost_owner_preserved() -> None:
    inner, store = await pending_store()
    fail_household_read = False

    async def on_upsert(entity, document):
        nonlocal fail_household_read
        await inner.upsert_async(entity, document)
        if entity == "households":
            fail_household_read = True

    async def on_find(entity, document_id, partition_key):
        nonlocal fail_household_read
        if fail_household_read and entity == "households":
            fail_household_read = False
            raise OSError("household version unavailable")
        return await inner.find_versioned_async(entity, document_id, partition_key)

    store.on_upsert = on_upsert
    store.on_find_versioned = on_find
    assert (await create_household(store)).status_code == 201

    ambiguous_inner, ambiguous_store = await pending_store()
    fail_completion_read = False

    async def on_replace(entity, document, expected):
        nonlocal fail_completion_read
        replaced = await ambiguous_inner.replace_if_version_async(entity, document, expected)
        if entity == "instance" and document.get("status") == "claimed":
            fail_completion_read = True
            raise TimeoutError("completion response lost")
        return replaced

    async def on_find_amb(entity, document_id, partition_key):
        nonlocal fail_completion_read
        if fail_completion_read and entity == "instance":
            fail_completion_read = False
            raise OSError("completion read unavailable")
        return await ambiguous_inner.find_versioned_async(entity, document_id, partition_key)

    ambiguous_store.on_replace_version = on_replace
    ambiguous_store.on_find_versioned = on_find_amb
    ambiguous = await create_household(ambiguous_store)
    assert ambiguous.status_code == 500
    assert ambiguous_store.deleted_versions == []
    owner = await ambiguous_inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "claimed"


async def test_rollback_with_unverified_household_version_preserves_data_for_repair() -> None:
    inner, store = await pending_store()
    skip_household_version = False

    async def on_upsert(entity, document):
        nonlocal skip_household_version
        if entity == "contributors":
            raise TimeoutError("contributor write rejected")
        await inner.upsert_async(entity, document)
        if entity == "households":
            skip_household_version = True

    async def on_find(entity, document_id, partition_key):
        nonlocal skip_household_version
        if skip_household_version and entity == "households":
            skip_household_version = False
            return None
        return await inner.find_versioned_async(entity, document_id, partition_key)

    store.on_upsert = on_upsert
    store.on_find_versioned = on_find
    result = await create_household(store)
    assert result.status_code == 500
    assert "operator repair" in result.body.lower()
    assert store.deleted_versions == []
    owner = await inner.find_async("instance", "owner", "owner")
    assert owner is not None
    assert owner["status"] == "pending"
    assert len(await inner.list_async("households", {})) == 1
