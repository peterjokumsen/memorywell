import base64
import io
import json

from PIL import Image

from memorywell_bff.application import create_bff_application
from memorywell_bff.crud import BffCrudService
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.media import InMemoryMediaBlobStore
from memorywell_core.persistence import MemoryDocument
from memorywell_core.security import AuthenticatedPrincipal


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


async def test_memory_patch_retries_after_concurrent_update() -> None:
    store = ConflictOnceBffStore()
    await seed_memory(store)
    service = BffCrudService(store)

    async def concurrent_update(conflict_store: ConflictOnceBffStore) -> None:
        current = await conflict_store.find_async("memories", "m1", "c1")
        assert current is not None
        current["tags"] = ["concurrent"]
        await conflict_store.upsert_async("memories", current)

    store.before_memory_conflict = concurrent_update
    store.memory_conflicts_left = 1
    result = await service.item_async(
        owner(), "memories", "m1", "PATCH", {"chronicleId": "c1"}, {"isPrivate": True}
    )
    assert result.status_code == 200
    stored = await store.find_async("memories", "m1", "c1")
    assert stored is not None
    assert stored["isPrivate"] is True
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


async def test_media_upload_retries_after_concurrent_update() -> None:
    store = ConflictOnceBffStore()
    await seed_memory(store)
    blobs = InMemoryMediaBlobStore()
    app = create_bff_application(
        {"DEPLOYMENT_ENVIRONMENT": "dev", "DEV_SYNTHETIC_USERS_ENABLED": "true"},
        store=store,
        media_store=blobs,
    )

    async def concurrent_update(conflict_store: ConflictOnceBffStore) -> None:
        current = await conflict_store.find_async("memories", "m1", "c1")
        assert current is not None
        current["tags"] = ["concurrent"]
        await conflict_store.upsert_async("memories", current)

    store.before_memory_conflict = concurrent_update
    store.memory_conflicts_left = 1
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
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
    stored = await store.find_async("memories", "m1", "c1")
    assert stored is not None
    assert stored["photoUrl"] == "/api/media/m1?kind=photo&variant=display"
    assert stored["photoMedia"]["container"] == "photos"
    assert stored["tags"] == ["concurrent"]
