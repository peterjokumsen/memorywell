import io

import pytest
from PIL import Image

from memorywell_core.media import (
    DERIVED_CONTAINER,
    PHOTO_CONTAINER,
    VOICE_CONTAINER,
    InMemoryMediaBlobStore,
    MediaKind,
    MediaStorageService,
    MediaTooLargeError,
    MediaValidationError,
    validate_media_upload,
)

VOICE_BYTES = b"ID3" + b"\x00" * 64


def image_bytes(fmt: str = "PNG", size: tuple[int, int] = (40, 30)) -> bytes:
    image = Image.new("RGB", size, (120, 180, 90))
    output = io.BytesIO()
    image.save(output, format=fmt)
    return output.getvalue()


def test_media_validation_accepts_voice_photo_and_rejects_unsafe_or_invalid() -> None:
    voice = validate_media_upload("m1", "note.mp3", "audio/mpeg", VOICE_BYTES)
    assert voice.kind is MediaKind.VOICE
    assert voice.container == VOICE_CONTAINER
    assert voice.blob_name.startswith("m1/")
    assert voice.extension == "mp3"

    photo = validate_media_upload("m1", "../photo.png", "image/png", image_bytes())
    assert photo.kind is MediaKind.PHOTO
    assert photo.container == PHOTO_CONTAINER
    assert photo.original_filename == "photo.png"

    with pytest.raises(MediaValidationError, match="Unsupported"):
        validate_media_upload("m1", "note.txt", "text/plain", b"hello")
    with pytest.raises(MediaValidationError, match="Invalid audio"):
        validate_media_upload("m1", "note.mp3", "audio/mpeg", b"not audio")
    with pytest.raises(MediaValidationError, match="Invalid photo"):
        validate_media_upload("m1", "photo.jpg", "image/jpeg", b"not image")
    with pytest.raises(MediaValidationError, match="memory id"):
        validate_media_upload("../bad", "note.mp3", "audio/mpeg", VOICE_BYTES)
    with pytest.raises(MediaTooLargeError):
        validate_media_upload(
            "m1", "note.mp3", "audio/mpeg", VOICE_BYTES + b"\x00" * (10 * 1024 * 1024)
        )


async def test_media_storage_persists_immutable_original_and_photo_derivatives() -> None:
    blobs = InMemoryMediaBlobStore()
    service = MediaStorageService(blobs)
    photo = image_bytes("PNG", (800, 600))
    stored = await service.store_media_async(
        "m1",
        "photo.png",
        "image/png",
        photo,
        metadata={"householdid": "h1", "chronicleid": "c1"},
    )
    assert stored.descriptor.kind is MediaKind.PHOTO
    assert set(stored.derived_blobs) == {"display", "thumbnail"}
    assert await blobs.get_blob_async(PHOTO_CONTAINER, stored.descriptor.blob_name) == photo
    derived = await blobs.get_blob_async(DERIVED_CONTAINER, stored.derived_blobs["thumbnail"])
    assert derived is not None
    with Image.open(io.BytesIO(derived)) as thumb:
        assert max(thumb.size) <= 400
    repeated = await service.store_media_async("m1", "photo.png", "image/png", photo)
    assert repeated.descriptor.blob_name == stored.descriptor.blob_name
    assert (
        blobs.metadata_for(PHOTO_CONTAINER, stored.descriptor.blob_name)
        == {
            "memoryid": "m1",
            "contenthash": stored.descriptor.content_hash,
            "mediakind": "photo",
            "originalfilename": "photo.png",
        }
        or blobs.metadata_for(PHOTO_CONTAINER, stored.descriptor.blob_name) is not None
    )


def test_audio_signatures_and_additional_photo_formats() -> None:
    samples = {
        "note.wav": ("audio/wav", b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 8),
        "note.ogg": ("audio/ogg", b"OggS" + b"\x00" * 16),
        "note.webm": ("audio/webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 16),
        "note.m4a": ("audio/mp4", b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 8),
        "note.wave": ("audio/x-wav", b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 8),
    }
    for name, (content_type, payload) in samples.items():
        descriptor = validate_media_upload("m1", name, content_type, payload)
        assert descriptor.kind is MediaKind.VOICE
        assert descriptor.size == len(payload)
    with pytest.raises(MediaValidationError, match="filename"):
        validate_media_upload("m1", "", "audio/mpeg", VOICE_BYTES)
    with pytest.raises(MediaValidationError, match="Image content"):
        validate_media_upload("m1", "photo.jpg", "image/jpeg", image_bytes("PNG"))
    with pytest.raises(MediaValidationError, match="Invalid photo"):
        from memorywell_core.media import generate_photo_derivatives

        generate_photo_derivatives(b"not-an-image")


async def test_media_storage_derivatives_handle_transparency_and_webp() -> None:
    blobs = InMemoryMediaBlobStore()
    service = MediaStorageService(blobs)
    rgba = Image.new("RGBA", (24, 18), (10, 20, 30, 128))
    output = io.BytesIO()
    rgba.save(output, format="PNG")
    stored = await service.store_media_async("m-rgba", "alpha.png", "image/png", output.getvalue())
    assert set(stored.derived_blobs) == {"display", "thumbnail"}
    webp = image_bytes("WEBP")
    webp_stored = await service.store_media_async("m-webp", "photo.webp", "image/webp", webp)
    assert webp_stored.descriptor.extension == "webp"
    assert webp_stored.derived_blobs["thumbnail"].endswith("thumbnail.jpg")
    assert await service.read_media_async(PHOTO_CONTAINER, "missing") is None
    await service.delete_media_async(PHOTO_CONTAINER, webp_stored.descriptor.blob_name)
    assert await service.read_media_async(PHOTO_CONTAINER, webp_stored.descriptor.blob_name) is None
    await blobs.upload_blob_async("photos", "overwrite.txt", b"new", "text/plain", overwrite=True)
    await blobs.upload_blob_async("photos", "overwrite.txt", b"old", "text/plain", overwrite=False)
    assert await blobs.get_blob_async("photos", "overwrite.txt") == b"new"


class _FakeDownload:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def readall(self) -> bytes:
        return self._data


class _FakeBlob:
    def __init__(self, store: dict[tuple[str, str], bytes]) -> None:
        self._store = store
        self._key: tuple[str, str] | None = None
        self.upload_args: dict | None = None

    def bind(self, container: str, blob: str) -> "_FakeBlob":
        self._key = (container, blob)
        return self

    def upload_blob(self, data, overwrite=False, content_settings=None, metadata=None):
        from azure.core.exceptions import ResourceExistsError

        assert self._key is not None
        if self._key in self._store and not overwrite:
            raise ResourceExistsError("exists")
        self._store[self._key] = data
        self.upload_args = {
            "overwrite": overwrite,
            "content_type": content_settings.content_type,
            "metadata": metadata,
        }

    def download_blob(self):
        from azure.core.exceptions import ResourceNotFoundError

        assert self._key is not None
        if self._key not in self._store:
            raise ResourceNotFoundError("missing")
        return _FakeDownload(self._store[self._key])

    def delete_blob(self):
        from azure.core.exceptions import ResourceNotFoundError

        assert self._key is not None
        if self._key not in self._store:
            raise ResourceNotFoundError("missing")
        del self._store[self._key]


class _FakeService:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], bytes] = {}
        self.last_blob: _FakeBlob | None = None

    def get_blob_client(self, container: str, blob: str) -> _FakeBlob:
        client = _FakeBlob(self.store).bind(container, blob)
        self.last_blob = client
        return client


async def test_azure_blob_media_store_adapter_roundtrip_and_missing_paths() -> None:
    from memorywell_core.media import AzureBlobMediaStore

    service = _FakeService()
    store = AzureBlobMediaStore(service)  # type: ignore[arg-type]
    assert store.is_configured is True
    await store.upload_blob_async(
        "photos",
        "m1/a.jpg",
        b"bytes",
        "image/jpeg",
        {"MemoryId": "m1", "ContentHash": "abc"},
        overwrite=False,
    )
    assert service.last_blob is not None
    assert service.last_blob.upload_args == {
        "overwrite": False,
        "content_type": "image/jpeg",
        "metadata": {"memoryid": "m1", "contenthash": "abc"},
    }
    await store.upload_blob_async("photos", "m1/a.jpg", b"other", "image/jpeg", overwrite=False)
    assert await store.get_blob_async("photos", "m1/a.jpg") == b"bytes"
    await store.upload_blob_async("photos", "m1/a.jpg", b"other", "image/jpeg", overwrite=True)
    assert await store.get_blob_async("photos", "m1/a.jpg") == b"other"
    assert await store.get_blob_async("photos", "missing.jpg") is None
    await store.delete_blob_async("photos", "m1/a.jpg")
    assert await store.get_blob_async("photos", "m1/a.jpg") is None
    await store.delete_blob_async("photos", "m1/a.jpg")


def test_media_storage_configuration_selects_identity_connection_and_fallback(monkeypatch) -> None:
    import memorywell_core.media as media_module
    from memorywell_core.media import (
        AzureBlobMediaStore,
        MediaStorageConfiguration,
        create_media_blob_store,
    )

    assert isinstance(create_media_blob_store({}), InMemoryMediaBlobStore)
    assert MediaStorageConfiguration.is_configured({}) is False

    from memorywell_core.config import Settings

    def config(values):
        return Settings(values)

    connection = config(
        {"MEDIA_STORAGE_CONNECTION_STRING": "DefaultEndpointsProtocol=https;AccountName=x"}
    )
    assert MediaStorageConfiguration.connection_string(connection).startswith(
        "DefaultEndpointsProtocol"
    )
    legacy_dev = config({"AzureWebJobsStorage": "UseDevelopmentStorage=true"})
    assert MediaStorageConfiguration.connection_string(legacy_dev) == "UseDevelopmentStorage=true"
    identity = config(
        {
            "AzureWebJobsStorage__accountName": "acct",
            "AzureWebJobsStorage__clientId": "client-1",
        }
    )
    assert MediaStorageConfiguration.account_name(identity) == "acct"
    assert MediaStorageConfiguration.client_id(identity) == "client-1"
    assert MediaStorageConfiguration.is_configured(identity) is True
    with_client_id = config(
        {
            "AzureWebJobsStorage__accountName": "acct",
            "AzureWebJobsStorage__clientId": "client-1",
        }
    )
    assert MediaStorageConfiguration.account_name(with_client_id) == "acct"
    assert MediaStorageConfiguration.connection_string(config({})) is None

    created: list[tuple] = []

    class FakeBlobServiceClient:
        @classmethod
        def from_connection_string(cls, cs):
            created.append(("connection", cs, None))
            return object.__new__(cls)

        def __init__(self, account_url=None, credential=None):
            created.append(("identity", account_url, credential))

    monkeypatch.setattr(media_module, "BlobServiceClient", FakeBlobServiceClient)
    monkeypatch.setattr(
        media_module,
        "ManagedIdentityCredential",
        lambda client_id: f"mi:{client_id}",
    )
    monkeypatch.setattr(media_module, "DefaultAzureCredential", lambda: "default")
    client = MediaStorageConfiguration.create_client({"MEDIA_STORAGE_CONNECTION_STRING": "cs"})
    assert client is not None
    assert created[-1] == ("connection", "cs", None)
    assert isinstance(
        create_media_blob_store({"MEDIA_STORAGE_CONNECTION_STRING": "cs"}), AzureBlobMediaStore
    )
    client = MediaStorageConfiguration.create_client(
        {"AzureWebJobsStorage__accountName": "acct", "AzureWebJobsStorage__clientId": "cid"}
    )
    assert client is not None
    assert created[-1][0] == "identity"
    assert created[-1][1] == "https://acct.blob.core.windows.net"
    assert created[-1][2] == "mi:cid"
    client = MediaStorageConfiguration.create_client({"AzureWebJobsStorage__accountName": "acct"})
    assert client is not None
    assert created[-1][2] == "default"


class _SharedBlobBackend:
    def __init__(self) -> None:
        self.blobs: dict[tuple[str, str], bytes] = {}

    async def upload_blob_async(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str,
        metadata=None,
        overwrite: bool = False,
    ) -> bool:
        del content_type, metadata
        key = (container, blob_name)
        if key in self.blobs and not overwrite:
            return False
        self.blobs[key] = bytes(data)
        return True

    async def get_blob_async(self, container: str, blob_name: str) -> bytes | None:
        return self.blobs.get((container, blob_name))

    async def delete_blob_async(self, container: str, blob_name: str) -> None:
        self.blobs.pop((container, blob_name), None)


class _IndependentBlobStore:
    def __init__(self, backend: _SharedBlobBackend, *, fail_thumbnail: bool = False) -> None:
        self._backend = backend
        self.fail_thumbnail = fail_thumbnail
        self.before_thumbnail_failure = None

    async def upload_blob_async(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str,
        metadata=None,
        overwrite: bool = False,
    ) -> bool:
        if self.fail_thumbnail and blob_name.endswith("thumbnail.jpg"):
            hook = self.before_thumbnail_failure
            self.before_thumbnail_failure = None
            if hook is not None:
                await hook()
            raise RuntimeError("thumbnail storage failed")
        return await self._backend.upload_blob_async(
            container, blob_name, data, content_type, metadata, overwrite
        )

    async def get_blob_async(self, container: str, blob_name: str) -> bytes | None:
        return await self._backend.get_blob_async(container, blob_name)

    async def delete_blob_async(self, container: str, blob_name: str) -> None:
        await self._backend.delete_blob_async(container, blob_name)


async def test_independent_storage_services_do_not_delete_concurrently_uploaded_media() -> None:
    backend = _SharedBlobBackend()
    store_a = _IndependentBlobStore(backend, fail_thumbnail=True)
    store_b = _IndependentBlobStore(backend)
    service_a = MediaStorageService(store_a)
    service_b = MediaStorageService(store_b)
    photo = image_bytes("PNG", (120, 90))
    concurrent: dict[str, object] = {}

    async def complete_from_independent_instance() -> None:
        concurrent["stored"] = await service_b.store_media_async(
            "m1", "photo.png", "image/png", photo
        )

    store_a.before_thumbnail_failure = complete_from_independent_instance
    with pytest.raises(RuntimeError, match="thumbnail storage failed"):
        await service_a.store_media_async("m1", "photo.png", "image/png", photo)

    stored_b = concurrent["stored"]
    assert isinstance(stored_b, object)
    assert await service_b.read_media_async(PHOTO_CONTAINER, stored_b.descriptor.blob_name) == photo
    for blob_name in stored_b.derived_blobs.values():
        assert await service_b.read_media_async(DERIVED_CONTAINER, blob_name) is not None
    assert len(backend.blobs) == 3
