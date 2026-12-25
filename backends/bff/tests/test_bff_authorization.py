from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.security import AuthenticatedPrincipal


def principal(user_id="user-1", details="Nana", provider="aad"):
    return AuthenticatedPrincipal(user_id, details, provider)


async def seed_membership(
    store, household_id="h1", user_id="user-1", role="Owner", contributor_id=None, provider="aad"
):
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


class FakeMemoryWriter:
    def __init__(self, store):
        self.store = store

    async def process_async(self, request):
        from memorywell_core.persistence import MemoryDocument, Uuid5

        memory = MemoryDocument(
            id=request.id or str(Uuid5.create(f"memory|{request.chronicle_id}|{request.text}")),
            household_id=request.household_id,
            chronicle_id=request.chronicle_id,
            contributor_id=request.contributor_id,
            alias_at_write_time=request.alias,
            author_alias=request.alias,
            text=request.text,
            body=request.text,
            topic=request.topic or "",
            is_private=request.is_private,
        )
        await self.store.upsert_async("memories", memory.to_dict())
        return memory


async def test_missing_principal_is_rejected() -> None:
    service = BffCrudService(InMemoryBffCosmosStore())
    result = await service.collection_async(None, "households", "GET", {}, None)
    assert result.status_code == 401


async def test_observer_can_read_but_cannot_write() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, role="Observer")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    service = BffCrudService(store)
    observer = principal()
    read = await service.collection_async(
        observer, "chronicles", "GET", {"householdId": "h1"}, None
    )
    write = await service.collection_async(
        observer,
        "chronicles",
        "POST",
        {},
        {"householdId": "h1", "name": "No"},
    )
    assert read.status_code == 200
    assert write.status_code == 403


async def test_contributor_can_create_memories_but_not_manage_circle_or_flags() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, role="Full Contributor")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    service = BffCrudService(store, BffAuthorizationService(store), FakeMemoryWriter(store))
    contributor = principal()
    memory = await service.collection_async(
        contributor,
        "memories",
        "POST",
        {},
        {"chronicleId": "c1", "contributorId": "user-1", "text": "A memory"},
    )
    contributor_create = await service.collection_async(
        contributor,
        "contributors",
        "POST",
        {},
        {"householdId": "h1", "name": "Someone"},
    )
    flags = await service.collection_async(contributor, "flags", "GET", {"householdId": "h1"}, None)
    assert memory.status_code == 201
    assert contributor_create.status_code == 403
    assert flags.status_code == 403


async def test_household_membership_prevents_cross_household_access() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "owner-1", "Owner")
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h2", "name": "Other"})
    service = BffCrudService(store)
    owner = principal("owner-1")
    read_other = await service.collection_async(
        owner, "chronicles", "GET", {"householdId": "h2"}, None
    )
    create_other = await service.collection_async(
        owner, "chronicles", "POST", {}, {"householdId": "h2", "name": "No"}
    )
    assert read_other.status_code == 403
    assert create_other.status_code == 403


async def test_membership_scope_prevents_cross_household_chronicle_memory_access() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "owner-1", "Owner")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async("chronicles", {"id": "c2", "householdId": "h2", "name": "Other"})
    service = BffCrudService(store, BffAuthorizationService(store), FakeMemoryWriter(store))
    owner = principal("owner-1")
    allowed = await service.collection_async(
        owner,
        "memories",
        "POST",
        {},
        {"chronicleId": "c1", "contributorId": "owner-1", "text": "Allowed"},
    )
    wrong_chronicle = await service.collection_async(
        owner,
        "memories",
        "POST",
        {},
        {"chronicleId": "c2", "contributorId": "owner-1", "text": "Denied"},
    )
    wrong_read = await service.collection_async(
        owner, "memories", "GET", {"chronicleId": "c2"}, None
    )
    assert allowed.status_code == 201
    assert wrong_chronicle.status_code == 403
    assert wrong_read.status_code == 403


async def test_memory_create_fails_closed_without_configured_writer() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store)
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    service = BffCrudService(store, BffAuthorizationService(store))
    result = await service.collection_async(
        principal(),
        "memories",
        "POST",
        {},
        {"chronicleId": "c1", "contributorId": "user-1", "text": "No writer"},
    )
    assert result.status_code == 503
    assert await store.list_async("memories", {}) == []


async def test_membership_lookup_cannot_span_households_when_target_unknown() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h2", "user-1", "Full Contributor")
    service = BffCrudService(store)
    result = await service.collection_async(
        principal(),
        "memories",
        "POST",
        {},
        {"chronicleId": "missing-chronicle", "text": "Hi"},
    )
    assert result.status_code == 403


async def test_contributor_membership_resolves_role_for_bound_household() -> None:
    store = InMemoryBffCosmosStore()
    await seed_membership(store, role="Full Contributor")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    service = BffCrudService(store, BffAuthorizationService(store), FakeMemoryWriter(store))
    memory = await service.collection_async(
        principal(),
        "memories",
        "POST",
        {},
        {"chronicleId": "c1", "contributorId": "user-1", "text": "Hi"},
    )
    household_write = await service.collection_async(
        principal(), "households", "POST", {}, {"name": "Not allowed"}
    )
    assert memory.status_code == 201
    assert household_write.status_code == 403


async def test_membership_matches_only_stored_verified_user_and_provider() -> None:
    store = InMemoryBffCosmosStore()
    await store.upsert_async(
        "contributors",
        {
            "id": "legacy-email-only",
            "householdId": "h1",
            "email": "nana@example.com",
            "role": "Owner",
        },
    )
    await seed_membership(store, "h1", "user-1", "Observer", "provider-mismatch", "github")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    service = BffCrudService(store)
    caller = principal("user-1", "nana@example.com", "aad")
    read = await service.collection_async(caller, "chronicles", "GET", {"householdId": "h1"}, None)
    assert read.status_code == 403
    await store.delete_async("contributors", "provider-mismatch", "h1")
    await seed_membership(store, "h1", "user-1", "Observer", "provider-match", "aad")
    allowed = await service.collection_async(
        caller, "chronicles", "GET", {"householdId": "h1"}, None
    )
    assert allowed.status_code == 200


async def test_legacy_principal_claims_and_scopes_do_not_grant_access() -> None:
    import base64
    import json

    from memorywell_core.security import PrincipalParser

    store = InMemoryBffCosmosStore()
    await seed_membership(store, "h1", "owner-2", "Owner")
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    encoded = base64.b64encode(
        json.dumps(
            {
                "identityProvider": "aad",
                "userId": "user-1",
                "userDetails": "Nana",
                "userRoles": ["Owner"],
                "claims": [
                    {"typ": "roles", "val": "Owner"},
                    {"typ": "householdId", "val": "h1"},
                ],
            }
        ).encode()
    ).decode()
    claimed = PrincipalParser.parse_encoded(encoded)
    assert claimed is not None
    service = BffCrudService(store)
    households = await service.collection_async(claimed, "households", "GET", {}, None)
    chronicles = await service.collection_async(
        claimed, "chronicles", "GET", {"householdId": "h1"}, None
    )
    assert households.status_code == 200
    assert json.loads(households.body) == []
    assert chronicles.status_code == 403
