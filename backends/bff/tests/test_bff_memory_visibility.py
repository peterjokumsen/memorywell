import base64
import json

from memorywell_bff.application import create_bff_application
from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.media import InMemoryMediaBlobStore
from memorywell_core.security import AuthenticatedPrincipal, MemoryVisibility, MemoryWellRole


def headers_for(user_id):
    payload = {"identityProvider": "aad", "userId": user_id, "userDetails": user_id}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


def caller(user_id):
    return AuthenticatedPrincipal(user_id, "User", "aad")


async def seed(store):
    for contributor_id, user_id, role in [
        ("owner-1", "owner-1", "Owner"),
        ("owner-2", "owner-2", "Owner"),
        ("contrib-1", "contrib-1", "Full Contributor"),
        ("observer-1", "observer-1", "Observer"),
    ]:
        await store.upsert_async(
            "contributors",
            {
                "id": contributor_id,
                "householdId": "h1",
                "userId": user_id,
                "name": user_id,
                "role": role,
                "identityProvider": "aad",
            },
        )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    memories = [
        ("public", "contrib-1", False),
        ("private-contrib", "contrib-1", True),
        ("private-owner", "owner-1", True),
        ("owner-private-other", "owner-2", True),
        ("owner-public", "owner-1", False),
    ]
    for memory_id, contributor_id, is_private in memories:
        await store.upsert_async(
            "memories",
            {
                "id": memory_id,
                "householdId": "h1",
                "chronicleId": "c1",
                "contributorId": contributor_id,
                "isPrivate": is_private,
                "text": memory_id,
                "audioMedia": {
                    "container": "voice-notes",
                    "blobName": f"{memory_id}.mp3",
                    "contentType": "audio/mpeg",
                },
            },
        )
    return BffCrudService(store, BffAuthorizationService(store))


async def read_ids(service, user_id):
    result = await service.collection_async(
        caller(user_id), "memories", "GET", {"householdId": "h1"}, None
    )
    assert result.status_code == 200
    return sorted(item["id"] for item in json.loads(result.body))


async def test_visibility_by_role() -> None:
    store = InMemoryBffCosmosStore()
    service = await seed(store)
    owner1 = await read_ids(service, "owner-1")
    assert "public" in owner1
    assert "private-contrib" in owner1
    assert "owner-private-other" not in owner1
    contributor = await read_ids(service, "contrib-1")
    assert contributor == ["private-contrib", "public"]
    observer = await read_ids(service, "observer-1")
    assert observer == ["owner-public", "public"]
    assert MemoryVisibility.can_view(True, MemoryWellRole.OWNER, False, False)
    assert not MemoryVisibility.can_view(True, MemoryWellRole.OWNER, False, True)


async def test_only_owners_can_mark_memories_private_and_patch_authorizes() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    from memorywell_bff.application import create_bff_application

    app = create_bff_application(
        {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"}, store=store
    )
    contributor = caller("contrib-1")
    forbidden = await app.crud.item_async(
        contributor,
        "memories",
        "private-contrib",
        "PATCH",
        {"chronicleId": "c1"},
        {"is_private": False},
    )
    assert forbidden.status_code == 403
    owner = caller("owner-1")
    allowed = await app.crud.item_async(
        owner,
        "memories",
        "public",
        "PATCH",
        {"chronicleId": "c1"},
        {"is_private": True},
    )
    assert allowed.status_code == 200
    assert json.loads(allowed.body)["isPrivate"] is True
    other_household = await app.crud.item_async(
        caller("owner-2"),
        "memories",
        "public",
        "PATCH",
        {"chronicleId": "c1"},
        {"householdId": "h2"},
    )
    assert other_household.status_code == 403


async def test_item_and_media_reads_match_collection_visibility() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    for memory_id in ("public", "owner-public", "private-contrib", "owner-private-other"):
        await blobs.upload_blob_async(
            "voice-notes", f"{memory_id}.mp3", f"audio-{memory_id}".encode(), "audio/mpeg"
        )
    app = create_bff_application(
        {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"},
        store=store,
        media_store=blobs,
    )

    async def item(user_id: str, memory_id: str) -> int:
        response = await app.crud.item_async(
            caller(user_id), "memories", memory_id, "GET", {"chronicleId": "c1"}, None
        )
        return response.status_code

    async def media(user_id: str, memory_id: str) -> int:
        response = await app.handlers.media_handler(
            BffHttpRequest(
                "GET",
                f"https://example.test/api/media/{memory_id}?kind=voice&chronicleId=c1",
                headers_for(user_id),
            )
        )
        return response.status_code

    # Full Contributors see only their own contributions, including by item id
    # and media streaming; another contributor's public memory stays denied.
    assert await item("contrib-1", "public") == 200
    assert await item("contrib-1", "private-contrib") == 200
    assert await item("contrib-1", "owner-public") == 403
    assert await item("contrib-1", "private-owner") == 403
    assert await media("contrib-1", "public") == 200
    assert await media("contrib-1", "owner-public") == 403

    # Observers may read non-private memories but never private ones.
    assert await item("observer-1", "public") == 200
    assert await item("observer-1", "owner-public") == 200
    assert await item("observer-1", "private-contrib") == 403
    assert await media("observer-1", "owner-public") == 200
    assert await media("observer-1", "private-contrib") == 403

    # Owners see public memories and non-Owner private memories, but not
    # another Owner's private memory.
    assert await item("owner-1", "public") == 200
    assert await item("owner-1", "private-contrib") == 200
    assert await item("owner-1", "owner-public") == 200
    assert await item("owner-1", "owner-private-other") == 403
    assert await media("owner-1", "public") == 200
    assert await media("owner-1", "owner-private-other") == 403


async def test_household_memory_query_scopes_supports_paging_and_rejects_invalid() -> None:
    store = InMemoryBffCosmosStore()
    service = await seed(store)
    owner = caller("owner-1")
    paged = await service.collection_async(
        owner,
        "memories",
        "GET",
        {"householdId": "h1", "limit": "2", "offset": "1"},
        None,
    )
    assert paged.status_code == 200
    assert len(json.loads(paged.body)) == 2
    since = await service.collection_async(
        owner,
        "memories",
        "GET",
        {"householdId": "h1", "since": "not-a-date"},
        None,
    )
    assert since.status_code == 400
    assert since.body == "Invalid since"
    limit = await service.collection_async(
        owner, "memories", "GET", {"householdId": "h1", "limit": "0"}, None
    )
    assert limit.status_code == 400
    assert limit.body == "Invalid limit"
    offset = await service.collection_async(
        owner, "memories", "GET", {"householdId": "h1", "offset": "-1"}, None
    )
    assert offset.status_code == 400
    assert offset.body == "Invalid offset"
    forbidden = await service.collection_async(
        caller("contrib-1"),
        "memories",
        "GET",
        {"householdId": "h1", "contributorId": "contrib-2"},
        None,
    )
    assert forbidden.status_code == 200
