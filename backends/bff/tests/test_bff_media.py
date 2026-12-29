import base64
import io
import json

from PIL import Image

from memorywell_bff.application import create_bff_application
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.errors import InvalidOperationError
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.media import InMemoryMediaBlobStore
from memorywell_core.persistence import Uuid5
from memorywell_core.security import AuthenticatedPrincipal


def principal(user_id="user-1", display="Nana"):
    return AuthenticatedPrincipal(user_id, display, "aad")


def headers_for(principal_obj):
    payload = {
        "identityProvider": principal_obj.identity_provider,
        "userId": principal_obj.user_id,
        "userDetails": principal_obj.user_details,
    }
    return {"x-ms-client-principal": base64.b64encode(json.dumps(payload).encode()).decode()}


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


def image_bytes(fmt="PNG", size=(64, 48)):
    image = Image.new("RGB", size, (20, 140, 200))
    output = io.BytesIO()
    image.save(output, format=fmt)
    return output.getvalue()


async def seed(store):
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
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-observer",
            "householdId": "h1",
            "userId": "observer-1",
            "name": "Observer",
            "role": "Observer",
            "identityProvider": "aad",
        },
    )
    await store.upsert_async("chronicles", {"id": "c1", "householdId": "h1", "name": "Mila"})
    await store.upsert_async(
        "memories",
        {
            "id": "m1",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "text": "A memory",
            "createdAt": "2026-12-21T08:00:00+00:00",
        },
    )


async def test_photo_upload_persists_derivatives_links_memory_and_retrieves() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    publisher = RecordingEventPublisher()
    app = create_bff_application({}, store=store, event_publisher=publisher, media_store=blobs)
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    headers = {"Content-Type": content_type, **headers_for(principal())}
    response = await app.handlers.uploads_handler(
        BffHttpRequest("POST", "http://localhost/api/uploads", headers, body)
    )
    assert response.status_code == 200
    payload = json.loads(response.text)
    assert payload["kind"] == "photo"
    assert payload["status"] == "stored"
    assert payload["container"] == "photos"
    assert set(payload["derived_variants"]) == {"display", "thumbnail"}
    assert publisher.events == []
    memory = await store.find_async("memories", "m1", "c1")
    assert memory is not None
    assert memory["photoUrl"] == "/api/media/m1?kind=photo&variant=display"
    assert memory["photoMedia"]["blobName"] == payload["blob_name"]
    assert memory["photoMedia"]["derived"]["display"].startswith("m1/")

    display = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?kind=photo&variant=display&chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert display.status_code == 200
    assert display.headers["Content-Type"] == "image/jpeg"
    assert display.headers["Cache-Control"].startswith("private")
    with Image.open(io.BytesIO(display.body)) as image:
        assert max(image.size) <= 1600

    original = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?kind=photo&variant=original&chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert original.status_code == 200
    assert original.body == image_bytes()
    unauth = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?kind=photo&variant=display&chronicleId=c1",
        )
    )
    assert unauth.status_code == 401
    invalid_variant = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?kind=photo&variant=huge&chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert invalid_variant.status_code == 422


async def test_voice_upload_links_memory_and_publishes_versioned_event() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    publisher = RecordingEventPublisher()
    app = create_bff_application({}, store=store, event_publisher=publisher, media_store=blobs)
    audio = b"ID3" + b"\x00" * 32
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("kind", "voice"),
            ("file", ("voice.mp3", "audio/mpeg", audio)),
        ]
    )
    response = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(principal())},
            body,
        )
    )
    assert response.status_code == 200
    payload = json.loads(response.text)
    assert payload["status"] == "queued"
    assert payload["container"] == "voice-notes"
    assert len(publisher.events) == 1
    event = publisher.events[0]
    assert event.event_type == "voice.received"
    assert event.id == str(Uuid5.create(f"voice.received|m1|{payload['content_hash']}"))
    assert event.data["container"] == "voice-notes"
    assert event.data["blob_name"] == payload["blob_name"]
    assert event.data["contributor_id"] == "contrib-1"
    assert await blobs.get_blob_async("voice-notes", payload["blob_name"]) == audio
    memory = await store.find_async("memories", "m1", "c1")
    assert memory is not None
    assert memory["hasAudio"] is True
    assert memory["audioUrl"] == "/api/media/m1?kind=voice"
    assert memory["audioMedia"]["contentHash"] == payload["content_hash"]
    retrieved = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?kind=voice&chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert retrieved.status_code == 200
    assert retrieved.body == audio
    assert retrieved.headers["Content-Type"] == "audio/mpeg"

    observer = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?kind=voice&chronicleId=c1",
            headers_for(principal("observer-1", "Observer")),
        )
    )
    assert observer.status_code == 200


async def test_media_upload_rejects_invalid_type_photo_kind_mismatch_and_bad_membership() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    app = create_bff_application(
        {}, store=store, event_publisher=RecordingEventPublisher(), media_store=blobs
    )
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("file", ("note.txt", "text/plain", b"hello")),
        ]
    )
    invalid_type = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(principal())},
            body,
        )
    )
    assert invalid_type.status_code == 422

    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("kind", "photo"),
            ("file", ("note.mp3", "audio/mpeg", b"ID3" + b"\x00" * 8)),
        ]
    )
    mismatch = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(principal())},
            body,
        )
    )
    assert mismatch.status_code == 422

    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("contributor_id", "someone-else"),
            ("memory_id", "m1"),
            ("file", ("note.mp3", "audio/mpeg", b"ID3" + b"\x00" * 8)),
        ]
    )
    spoofed = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(principal())},
            body,
        )
    )
    assert spoofed.status_code == 403


async def test_media_retrieval_defaults_to_available_kind_and_fails_closed() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    app = create_bff_application({}, store=store, media_store=blobs)
    audio = b"ID3" + b"\x00" * 8
    await blobs.upload_blob_async("voice-notes", "m1/hash.mp3", audio, "audio/mpeg")
    await store.upsert_async(
        "memories",
        {
            "id": "m1",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "isPrivate": True,
            "text": "Private memory",
            "audioMedia": {
                "container": "voice-notes",
                "blobName": "m1/hash.mp3",
                "contentType": "audio/mpeg",
            },
        },
    )
    owner = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert owner.status_code == 200
    assert owner.body == audio
    observer = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?chronicleId=c1",
            headers_for(principal("observer-1", "Observer")),
        )
    )
    assert observer.status_code == 403
    missing = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/missing?chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert missing.status_code == 404
    invalid_variant = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m1?kind=voice&variant=display&chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert invalid_variant.status_code == 422
    no_media = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m-no-media?chronicleId=c1",
            headers_for(principal()),
        )
    )
    await store.upsert_async(
        "memories",
        {
            "id": "m-no-media",
            "householdId": "h1",
            "chronicleId": "c1",
            "contributorId": "contrib-1",
            "text": "Text only",
        },
    )
    no_media = await app.handlers.media_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/media/m-no-media?chronicleId=c1",
            headers_for(principal()),
        )
    )
    assert no_media.status_code == 404


async def test_upload_rejects_missing_or_deleted_memory_without_success() -> None:
    store = InMemoryBffCosmosStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    publisher = RecordingEventPublisher()
    app = create_bff_application({}, store=store, event_publisher=publisher, media_store=blobs)
    await store.delete_async("memories", "m1", "c1")
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("file", ("photo.png", "image/png", image_bytes())),
        ]
    )
    missing_photo = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(principal())},
            body,
        )
    )
    assert missing_photo.status_code == 404
    assert await store.find_async("memories", "m1", "c1") is None

    await store.upsert_async(
        "memories",
        {
            "id": "m1",
            "householdId": "h1",
            "chronicleId": "c1",
            "isDeleted": True,
            "deletedAt": "2026-12-21T09:00:00+00:00",
            "text": "Deleted memory",
        },
    )
    deleted_photo = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(principal())},
            body,
        )
    )
    assert deleted_photo.status_code == 404
    assert publisher.events == []
    deleted = await store.find_async("memories", "m1", "c1")
    assert deleted is not None and deleted["isDeleted"] is True

    audio = b"ID3" + b"\x00" * 16
    voice_type, voice_body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m-missing-voice"),
            ("kind", "voice"),
            ("file", ("voice.mp3", "audio/mpeg", audio)),
        ]
    )
    missing_voice = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": voice_type, **headers_for(principal())},
            voice_body,
        )
    )
    assert missing_voice.status_code == 404
    assert publisher.events == []


async def test_upload_reports_conflict_when_media_link_mutation_fails() -> None:
    class ConflictingStore(InMemoryBffCosmosStore):
        async def mutate_entity_async(self, entity, document_id, partition_key, mutator, *args):
            if entity == "memories":
                raise InvalidOperationError("Concurrent update conflict.")
            return await super().mutate_entity_async(
                entity, document_id, partition_key, mutator, *args
            )

    store = ConflictingStore()
    await seed(store)
    blobs = InMemoryMediaBlobStore()
    publisher = RecordingEventPublisher()
    app = create_bff_application({}, store=store, event_publisher=publisher, media_store=blobs)
    audio = b"ID3" + b"\x00" * 16
    content_type, body = await multipart(
        [
            ("chronicle_id", "c1"),
            ("memory_id", "m1"),
            ("kind", "voice"),
            ("file", ("voice.mp3", "audio/mpeg", audio)),
        ]
    )
    response = await app.handlers.uploads_handler(
        BffHttpRequest(
            "POST",
            "http://localhost/api/uploads",
            {"Content-Type": content_type, **headers_for(principal())},
            body,
        )
    )
    assert response.status_code == 409
    assert publisher.events == []
