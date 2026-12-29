import base64
import io
import json

from PIL import Image

from memorywell_bff.adapters import BffDocumentStore, BffMemoryStore
from memorywell_bff.application import create_bff_application
from memorywell_bff.crud import BffCrudService
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.media import InMemoryMediaBlobStore
from memorywell_core.persistence import (
    GuardianProcessingService,
    InMemoryMemoryMirror,
    MemoryDocument,
    MemoryRepository,
)
from memorywell_core.security import AuthenticatedPrincipal


class CleanChat:
    async def complete_async(self, messages, json_object):
        return '{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}'


def owner() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal("user-1", "Nana", "aad")


def headers_for(principal: AuthenticatedPrincipal) -> dict[str, str]:
    payload = {
        "identityProvider": principal.identity_provider,
        "userId": principal.user_id,
        "userDetails": principal.user_details,
    }
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


async def seed_memory(store: InMemoryBffCosmosStore) -> MemoryDocument:
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "name": "Nana",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    memory = MemoryDocument(
        id="m1",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        alias_at_write_time="Nana",
        author_alias="Nana",
        text="Original memory",
        body="Original memory",
    )
    await store.upsert_async("memories", memory.to_dict())
    return memory


def image_bytes() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), (20, 140, 200)).save(output, format="PNG")
    return output.getvalue()


async def multipart(parts):
    boundary = "test-boundary"
    chunks = []
    for name, value in parts:
        if isinstance(value, tuple):
            filename, content_type, data = value
            header = (
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f'name="{name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            )
            chunks.append(header.encode() + data + b"\r\n")
        else:
            header = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            )
            chunks.append(header.encode())
    chunks.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


async def upload_photo(app, store) -> None:
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("contributor_id", "contrib-1"),
            ("kind", "photo"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    response = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(owner())},
            body,
        )
    )
    assert response.status_code == 200


async def _exercise_worker_bff_order(worker_first: bool) -> None:
    store = InMemoryBffCosmosStore()
    await seed_memory(store)
    blobs = InMemoryMediaBlobStore()
    events = RecordingEventPublisher()
    app = create_bff_application({}, store=store, media_store=blobs, event_publisher=events)
    repository = MemoryRepository(
        BffMemoryStore(store), InMemoryMemoryMirror(), attempts=2, retry_delay=0
    )
    guardian = GuardianProcessingService(repository, BffDocumentStore(store), CleanChat(), events)
    crud = BffCrudService(store)
    snapshot = await repository.get_async("m1", "c1")
    assert snapshot is not None

    async def concurrent_updates() -> None:
        await upload_photo(app, store)
        patched = await crud.item_async(
            owner(),
            "memories",
            "m1",
            "PATCH",
            {"chronicleId": "c1"},
            {
                "tags": ["family", "trip"],
                "isPrivate": True,
                "text": "Edited by contributor",
                "body": "Edited by contributor",
                "authorAlias": "Nana Edited",
            },
        )
        assert patched.status_code == 200

    if worker_first:
        await guardian.process_async(snapshot)
        await concurrent_updates()
    else:
        await concurrent_updates()
        await guardian.process_async(snapshot)

    stored = await store.find_async("memories", "m1", "c1")
    assert stored is not None
    assert stored["guardianStatus"] == "clean"
    assert stored["changeFeedProcessed"] is True
    assert stored["photoUrl"] == "/api/media/m1?kind=photo&variant=display"
    assert stored["photoMedia"]["container"] == "photos"
    assert stored["tags"] == ["family", "trip"]
    assert stored["isPrivate"] is True
    assert stored["text"] == "Edited by contributor"
    assert stored["authorAlias"] == "Nana Edited"


async def test_worker_processing_and_bff_updates_preserve_each_other_in_both_orders() -> None:
    await _exercise_worker_bff_order(worker_first=False)
    await _exercise_worker_bff_order(worker_first=True)


class ConflictOnceBffStore(InMemoryBffCosmosStore):
    def __init__(self) -> None:
        super().__init__()
        self.memory_conflicts_left = 0
        self.before_memory_conflict = None

    async def replace_if_version_async(self, entity, document, expected_version):
        if entity == "memories" and self.memory_conflicts_left > 0:
            self.memory_conflicts_left -= 1
            if self.before_memory_conflict is not None:
                await self.before_memory_conflict(self)
            return None
        return await super().replace_if_version_async(entity, document, expected_version)


async def test_memory_patch_retries_after_concurrent_worker_update() -> None:
    store = ConflictOnceBffStore()
    await seed_memory(store)
    service = BffCrudService(store)

    async def worker_update(conflict_store: ConflictOnceBffStore) -> None:
        current = await conflict_store.find_async("memories", "m1", "c1")
        assert current is not None
        current["guardianStatus"] = "clean"
        current["changeFeedProcessed"] = True
        current["embedding"] = [0.1, 0.2]
        await conflict_store.upsert_async("memories", current)

    store.before_memory_conflict = worker_update
    store.memory_conflicts_left = 1
    result = await service.item_async(
        owner(), "memories", "m1", "PATCH", {"chronicleId": "c1"}, {"isPrivate": True}
    )
    assert result.status_code == 200
    stored = await store.find_async("memories", "m1", "c1")
    assert stored is not None
    assert stored["isPrivate"] is True
    assert stored["guardianStatus"] == "clean"
    assert stored["changeFeedProcessed"] is True
    assert stored["embedding"] == [0.1, 0.2]


async def test_media_upload_retries_after_concurrent_worker_update() -> None:
    store = ConflictOnceBffStore()
    await seed_memory(store)
    blobs = InMemoryMediaBlobStore()
    app = create_bff_application(
        {}, store=store, media_store=blobs, event_publisher=RecordingEventPublisher()
    )

    async def worker_update(conflict_store: ConflictOnceBffStore) -> None:
        current = await conflict_store.find_async("memories", "m1", "c1")
        assert current is not None
        current["guardianStatus"] = "clean"
        current["changeFeedProcessed"] = True
        current["tags"] = ["concurrent"]
        await conflict_store.upsert_async("memories", current)

    store.before_memory_conflict = worker_update
    store.memory_conflicts_left = 1
    await upload_photo(app, store)
    stored = await store.find_async("memories", "m1", "c1")
    assert stored is not None
    assert stored["photoUrl"] == "/api/media/m1?kind=photo&variant=display"
    assert stored["photoMedia"]["container"] == "photos"
    assert stored["guardianStatus"] == "clean"
    assert stored["changeFeedProcessed"] is True
    assert stored["tags"] == ["concurrent"]


async def test_contributor_patch_retries_after_concurrent_alias_update() -> None:
    store = ConflictOnceBffStore()
    await seed_memory(store)
    service = BffCrudService(store)

    async def alias_update(conflict_store: ConflictOnceBffStore) -> None:
        current = await conflict_store.find_async("contributors", "contrib-1", "h1")
        assert current is not None
        current["displayAlias"] = {"c1": "Nana Alias"}
        await conflict_store.upsert_async("contributors", current)

    # Seed a pending alias update path; the contributor patch must not clobber it.
    store.before_memory_conflict = None
    original_replace = store.replace_if_version_async

    async def conflict_on_contributor(entity, document, expected_version):
        if entity == "contributors" and store.memory_conflicts_left > 0:
            store.memory_conflicts_left -= 1
            await alias_update(store)
            return None
        return await original_replace(entity, document, expected_version)

    store.replace_if_version_async = conflict_on_contributor  # type: ignore[method-assign]
    store.memory_conflicts_left = 1
    result = await service.item_async(
        owner(),
        "contributors",
        "contrib-1",
        "PATCH",
        {"householdId": "h1"},
        {"persona": "updated-persona"},
    )
    assert result.status_code == 200
    stored = await store.find_async("contributors", "contrib-1", "h1")
    assert stored is not None
    assert stored["persona"] == "updated-persona"
    assert stored["displayAlias"] == {"c1": "Nana Alias"}
    assert "promptCadence" not in stored


async def test_bff_document_mutation_updates_contributor_alias_without_clobbering() -> None:
    store = InMemoryBffCosmosStore()
    await seed_memory(store)
    current = await store.find_async("contributors", "contrib-1", "h1")
    assert current is not None
    current["displayAlias"] = {"c1": "Granny"}
    current["persona"] = "warm-family"
    await store.upsert_async("contributors", current)
    memory = MemoryDocument(
        id="alias-bff",
        household_id="h1",
        chronicle_id="c1",
        contributor_id="contrib-1",
        alias_at_write_time="Granny",
        author_alias="Granny",
        text="Please call me Nana",
        body="Please call me Nana",
        alias_change_requested=True,
        requested_alias="Nana",
    )
    repository = MemoryRepository(
        BffMemoryStore(store), InMemoryMemoryMirror(), attempts=2, retry_delay=0
    )
    await repository.save_async(memory)
    guardian = GuardianProcessingService(
        repository, BffDocumentStore(store), CleanChat(), RecordingEventPublisher()
    )
    saved = await guardian.process_async(memory)
    assert saved.guardian_status == "clean"
    contributor = await store.find_async("contributors", "contrib-1", "h1")
    assert contributor is not None
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert contributor["persona"] == "warm-family"


async def _soft_delete_memory(store: InMemoryBffCosmosStore) -> None:
    deleted = await BffCrudService(store).item_async(
        owner(), "memories", "m1", "DELETE", {"chronicleId": "c1"}, None
    )
    assert deleted.status_code == 204


async def test_worker_processing_and_bff_soft_delete_preserve_deletion_in_both_orders() -> None:
    for worker_first in (False, True):
        store = InMemoryBffCosmosStore()
        await seed_memory(store)
        repository = MemoryRepository(
            BffMemoryStore(store), InMemoryMemoryMirror(), attempts=2, retry_delay=0
        )
        guardian = GuardianProcessingService(
            repository, BffDocumentStore(store), CleanChat(), RecordingEventPublisher()
        )
        snapshot = await repository.get_async("m1", "c1")
        assert snapshot is not None
        if worker_first:
            await guardian.process_async(snapshot)
            await _soft_delete_memory(store)
        else:
            await _soft_delete_memory(store)
            await guardian.process_async(snapshot)
        stored = await store.find_async("memories", "m1", "c1")
        assert stored is not None
        assert stored["isDeleted"] is True
        assert stored["deletedAt"]
        assert stored["text"] == "Original memory"


async def test_worker_processing_does_not_recreate_hard_deleted_memory() -> None:
    store = InMemoryBffCosmosStore()
    await seed_memory(store)
    repository = MemoryRepository(
        BffMemoryStore(store), InMemoryMemoryMirror(), attempts=2, retry_delay=0
    )
    guardian = GuardianProcessingService(
        repository, BffDocumentStore(store), CleanChat(), RecordingEventPublisher()
    )
    snapshot = await repository.get_async("m1", "c1")
    assert snapshot is not None
    await store.delete_async("memories", "m1", "c1")
    await guardian.process_async(snapshot)
    assert await store.find_async("memories", "m1", "c1") is None
