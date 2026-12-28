import json

from memorywell_bff.adapters import BffDocumentStore, BffMemoryStore
from memorywell_bff.authorization import BffAuthorizationService
from memorywell_bff.crud import BffCrudService
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.agents import EmbeddingDimensions
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.persistence import (
    InMemoryMemoryMirror,
    MemoryProcessingService,
    MemoryRepository,
)
from memorywell_core.security import AuthenticatedPrincipal


class FakeChat:
    async def complete_async(self, messages, json_object):
        return (
            '{"topic":"family","milestone":null,"date":null,'
            '"aliasChangeRequested":false,"requestedAlias":null}'
        )


class FakeEmbedding:
    async def generate_embedding_async(self, text):
        return [0.1] * EmbeddingDimensions.SIZE


async def test_web_memory_create_routes_through_processing_and_is_readable() -> None:
    store = InMemoryBffCosmosStore()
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
    publisher = RecordingEventPublisher()
    repository = MemoryRepository(
        BffMemoryStore(store), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = BffDocumentStore(store)
    from memorywell_core.persistence import GuardianProcessingService

    guardian = GuardianProcessingService(repository, documents, FakeChat(), publisher)
    writer = MemoryProcessingService(repository, FakeChat(), FakeEmbedding(), guardian, publisher)
    crud = BffCrudService(store, BffAuthorizationService(store), writer)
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
            "tags": [" family ", "family", 42, "", "summer"],
        },
    )
    assert created.status_code == 201
    saved = json.loads(created.body)
    assert saved["text"] == "A memory"
    assert saved["tags"] == ["family", "summer"]
    assert len(saved["embedding"]) == EmbeddingDimensions.SIZE
    read = await crud.item_async(owner, "memories", saved["id"], "GET", {"chronicleId": "c1"}, None)
    assert read.status_code == 200
    assert json.loads(read.body)["id"] == saved["id"]


async def test_web_memory_create_degrades_when_models_are_unavailable() -> None:
    from memorywell_core.errors import InvalidOperationError
    from memorywell_core.persistence import GuardianProcessingService

    class UnavailableChat:
        async def complete_async(self, messages, json_object):
            raise InvalidOperationError("Azure OpenAI not configured")

    class UnavailableEmbedding:
        async def generate_embedding_async(self, text):
            raise InvalidOperationError("Azure OpenAI embedding model not configured")

    store = InMemoryBffCosmosStore()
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
    publisher = RecordingEventPublisher()
    repository = MemoryRepository(
        BffMemoryStore(store), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    documents = BffDocumentStore(store)
    guardian = GuardianProcessingService(repository, documents, UnavailableChat(), publisher)
    writer = MemoryProcessingService(
        repository, UnavailableChat(), UnavailableEmbedding(), guardian, publisher
    )
    crud = BffCrudService(store, BffAuthorizationService(store), writer)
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
    assert saved["embedding"] is None
    assert saved["guardianStatus"] == "quota-deferred"
    read = await crud.item_async(owner, "memories", saved["id"], "GET", {"chronicleId": "c1"}, None)
    assert read.status_code == 200
    assert json.loads(read.body)["tags"] == []


async def test_worker_guardian_defer_preserves_uploaded_media_and_tags() -> None:
    from memorywell_core.errors import InvalidOperationError
    from memorywell_core.persistence import GuardianProcessingService

    class UnavailableChat:
        async def complete_async(self, messages, json_object):
            raise InvalidOperationError("Azure OpenAI not configured")

    store = InMemoryBffCosmosStore()
    photo_media = {
        "container": "photos",
        "blobName": "m1/hash.png",
        "derived": {"display": "m1/hash/display.jpg"},
    }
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
    repository = MemoryRepository(
        BffMemoryStore(store), InMemoryMemoryMirror(), attempts=1, retry_delay=0
    )
    guardian = GuardianProcessingService(
        repository, BffDocumentStore(store), UnavailableChat(), RecordingEventPublisher()
    )
    memory = await repository.get_async("m1", "c1")
    assert memory is not None
    saved = await guardian.process_async(memory)
    assert saved.photo_media == photo_media
    assert saved.audio_media == audio_media
    persisted = await store.find_async("memories", "m1", "c1")
    assert persisted is not None
    assert persisted["photoUrl"] == "/api/media/m1?kind=photo&variant=display"
    assert persisted["photoMedia"] == photo_media
    assert persisted["audioUrl"] == "/api/media/m1?kind=voice"
    assert persisted["audioMedia"] == audio_media
    assert persisted["hasAudio"] is True
    assert persisted["tags"] == ["family", "trip"]


async def test_web_memory_create_requires_chronicle_id() -> None:
    store = InMemoryBffCosmosStore()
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
    crud = BffCrudService(store, BffAuthorizationService(store), FakeWriter())
    owner = AuthenticatedPrincipal("user-1", "Nana", "aad")
    result = await crud.collection_async(
        owner, "memories", "POST", {}, {"text": "missing chronicle"}
    )
    assert result.status_code == 400
    assert result.body == "Missing chronicleId"


class FakeWriter:
    async def process_async(self, request):
        raise AssertionError("should not be called")
