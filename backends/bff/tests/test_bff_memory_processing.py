import json

from memorywell_bff.adapters import BffDocumentStore, BffMemoryStore
from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.domain import MemoryWriteService
from memorywell_core.persistence import MemoryRepository
from memorywell_core.security import AuthenticatedPrincipal


async def seed(store: InMemoryBffCosmosStore) -> None:
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Owner",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})


def writer_for(store: InMemoryBffCosmosStore) -> MemoryWriteService:
    repository = MemoryRepository(BffMemoryStore(store), attempts=1, retry_delay=0)
    return MemoryWriteService(repository, BffDocumentStore(store))


async def test_web_memory_create_is_deterministic_and_readable() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    crud = BffCrudService(store, BffAuthorizationService(store), writer_for(store))
    owner = AuthenticatedPrincipal("user-1", "Nana", "aad")
    created = await crud.collection_async(
        owner,
        "memories",
        "POST",
        {},
        {
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "text": "A memory",
            "date": "1995-04-18",
            "topic": "family",
            "milestone": "first",
            "tags": [" family ", "family", 42, "", "summer"],
        },
    )
    assert created.status_code == 201
    saved = json.loads(created.body)
    assert saved["text"] == "A memory"
    assert saved["date"] == "1995-04-18"
    assert saved["topic"] == "family"
    assert saved["milestoneChapter"] == "first"
    assert saved["tags"] == ["family", "summer"]
    assert saved["source"] == "web"
    assert "embedding" not in saved
    assert "guardianStatus" not in saved
    read = await crud.item_async(owner, "memories", saved["id"], "GET", {"chronicleId": "c1"}, None)
    assert read.status_code == 200
    assert json.loads(read.body)["id"] == saved["id"]


async def test_web_memory_create_defaults_date_and_topic_without_ai_or_network() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    crud = BffCrudService(store, BffAuthorizationService(store), writer_for(store))
    owner = AuthenticatedPrincipal("user-1", "Nana", "aad")
    created = await crud.collection_async(
        owner,
        "memories",
        "POST",
        {},
        {"chronicleId": "c1", "contributorId": "contrib-1", "text": "Saved without AI"},
    )
    assert created.status_code == 201
    saved = json.loads(created.body)
    assert saved["text"] == "Saved without AI"
    assert saved["topic"] == "uncategorized"
    assert saved["date"]
    assert saved["tags"] == []


async def test_web_memory_create_requires_chronicle_id() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    crud = BffCrudService(store, BffAuthorizationService(store), writer_for(store))
    owner = AuthenticatedPrincipal("user-1", "Nana", "aad")
    result = await crud.collection_async(
        owner, "memories", "POST", {}, {"text": "missing chronicle"}
    )
    assert result.status_code == 400
    assert result.body == "Missing chronicleId"


async def test_web_memory_create_preserves_uploaded_media_and_tags() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    photo_media = {"container": "photos", "blobName": "m1/hash.png"}
    audio_media = {"container": "voice-notes", "blobName": "m1/hash.wav"}
    await store.upsert_async(
        "memories",
        {
            "id": "m1",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "text": "Mixed media memory",
            "body": "Mixed media memory",
            "tags": ["family", "trip"],
            "photoUrl": "/api/media/m1?kind=photo&variant=display",
            "photoMedia": photo_media,
            "audioUrl": "/api/media/m1?kind=voice",
            "audioMedia": audio_media,
            "hasAudio": True,
        },
    )
    result = await BffCrudService(store).item_async(
        AuthenticatedPrincipal("user-1", "Nana", "aad"),
        "memories",
        "m1",
        "PATCH",
        {"chronicleId": "c1"},
        {"tags": ["family", "trip"]},
    )
    assert result.status_code == 200
    persisted = await store.find_async("memories", "m1", "c1")
    assert persisted is not None
    assert persisted["photoMedia"] == photo_media
    assert persisted["audioMedia"] == audio_media
    assert persisted["hasAudio"] is True
    assert persisted["tags"] == ["family", "trip"]


class FakeWriter:
    async def process_async(self, request):
        raise AssertionError("should not be called")
