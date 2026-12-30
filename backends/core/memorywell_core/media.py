"""Validated media uploads, immutable storage and photo derivatives."""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.identity import DefaultAzureCredential, ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient, ContentSettings
from PIL import Image, ImageOps

from .config import Settings
from .errors import InvalidOperationError

MAX_MEDIA_BYTES = 10 * 1024 * 1024
VOICE_CONTAINER = "voice-notes"
PHOTO_CONTAINER = "photos"
DERIVED_CONTAINER = "media-derived"
_MEMORY_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_VOICE_TYPES = {
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
}
_PHOTO_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
_PILLOW_FORMATS = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}


class MediaKind(str, Enum):
    VOICE = "voice"
    PHOTO = "photo"


class MediaValidationError(InvalidOperationError):
    """A media upload failed validation."""


class MediaTooLargeError(MediaValidationError):
    """A media upload exceeds the configured size limit."""


@dataclass(frozen=True)
class MediaDescriptor:
    memory_id: str
    kind: MediaKind
    original_filename: str
    content_type: str
    extension: str
    size: int
    content_hash: str
    container: str
    blob_name: str


@dataclass(frozen=True)
class StoredMedia:
    descriptor: MediaDescriptor
    derived_blobs: Mapping[str, str] = field(default_factory=dict)
    created_blobs: tuple[tuple[str, str], ...] = ()


def _normalize_content_type(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _safe_filename(file_name: str) -> str:
    value = (file_name or "").replace("\\", "/").split("/")[-1].strip()
    if not value or len(value) > 255 or any(ord(char) < 32 for char in value):
        raise MediaValidationError("A valid filename is required")
    return value


def _validate_memory_id(memory_id: str) -> str:
    if not _MEMORY_ID_PATTERN.match(memory_id):
        raise MediaValidationError("Invalid memory id for media upload")
    return memory_id


def _has_audio_signature(extension: str, data: bytes) -> bool:
    if extension == "mp3":
        return data.startswith(b"ID3") or (
            len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
        )
    if extension == "wav":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    if extension == "ogg":
        return data.startswith(b"OggS")
    if extension == "webm":
        return data.startswith(b"\x1a\x45\xdf\xa3")
    if extension == "m4a":
        return len(data) >= 12 and data[4:8] == b"ftyp"
    return False


def _validate_photo_bytes(extension: str, data: bytes) -> None:
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != _PILLOW_FORMATS[extension]:
                raise MediaValidationError("Image content does not match its content type")
            image.verify()
    except MediaValidationError:
        raise
    except (OSError, ValueError) as error:
        raise MediaValidationError("Invalid photo content") from error


def validate_media_upload(
    memory_id: str,
    file_name: str,
    content_type: str,
    data: bytes,
) -> MediaDescriptor:
    normalized_memory_id = _validate_memory_id(memory_id)
    safe_name = _safe_filename(file_name)
    normalized_type = _normalize_content_type(content_type)
    if normalized_type in _PHOTO_TYPES:
        kind = MediaKind.PHOTO
        extension = _PHOTO_TYPES[normalized_type]
        container = PHOTO_CONTAINER
    elif normalized_type in _VOICE_TYPES:
        kind = MediaKind.VOICE
        extension = _VOICE_TYPES[normalized_type]
        container = VOICE_CONTAINER
    else:
        raise MediaValidationError("Unsupported media content type")
    if not data:
        raise MediaValidationError("Uploaded file is empty")
    if len(data) > MAX_MEDIA_BYTES:
        raise MediaTooLargeError("Upload exceeds maximum size")
    if kind is MediaKind.PHOTO:
        _validate_photo_bytes(extension, data)
    elif not _has_audio_signature(extension, data):
        raise MediaValidationError("Invalid audio content")
    content_hash = hashlib.sha256(data).hexdigest().lower()
    return MediaDescriptor(
        memory_id=normalized_memory_id,
        kind=kind,
        original_filename=safe_name,
        content_type=normalized_type,
        extension=extension,
        size=len(data),
        content_hash=content_hash,
        container=container,
        blob_name=f"{normalized_memory_id}/{content_hash}.{extension}",
    )


def _convert_for_jpeg(image: Image.Image) -> Image.Image:
    if image.mode in {"RGBA", "LA"}:
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image.convert("RGB"), mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def _render_jpeg(image: Image.Image, max_dimension: int, quality: int) -> bytes:
    rendered = _convert_for_jpeg(ImageOps.exif_transpose(image))
    rendered.thumbnail((max_dimension, max_dimension))
    output = io.BytesIO()
    rendered.save(output, format="JPEG", quality=quality, optimize=True)
    return output.getvalue()


def generate_photo_derivatives(data: bytes) -> dict[str, bytes]:
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            return {
                "display": _render_jpeg(image, 1600, 82),
                "thumbnail": _render_jpeg(image, 400, 75),
            }
    except (OSError, ValueError) as error:
        raise MediaValidationError("Invalid photo content") from error


class IMediaBlobStore(Protocol):
    async def upload_blob_async(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str,
        metadata: Mapping[str, str] | None = None,
        overwrite: bool = False,
    ) -> bool | None: ...

    async def get_blob_async(self, container: str, blob_name: str) -> bytes | None: ...

    async def delete_blob_async(self, container: str, blob_name: str) -> None: ...


class InMemoryMediaBlobStore:
    def __init__(self) -> None:
        self._blobs: dict[tuple[str, str], tuple[bytes, str, dict[str, str]]] = {}

    async def upload_blob_async(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str,
        metadata: Mapping[str, str] | None = None,
        overwrite: bool = False,
    ) -> bool:
        await asyncio.sleep(0)
        key = (container, blob_name)
        if key in self._blobs and not overwrite:
            return False
        self._blobs[key] = (bytes(data), content_type, dict(metadata or {}))
        return True

    async def get_blob_async(self, container: str, blob_name: str) -> bytes | None:
        await asyncio.sleep(0)
        entry = self._blobs.get((container, blob_name))
        return None if entry is None else bytes(entry[0])

    async def delete_blob_async(self, container: str, blob_name: str) -> None:
        await asyncio.sleep(0)
        self._blobs.pop((container, blob_name), None)

    def content_type_for(self, container: str, blob_name: str) -> str | None:
        entry = self._blobs.get((container, blob_name))
        return None if entry is None else entry[1]

    def metadata_for(self, container: str, blob_name: str) -> dict[str, str] | None:
        entry = self._blobs.get((container, blob_name))
        return None if entry is None else dict(entry[2])


class MediaStorageConfiguration:
    @staticmethod
    def _config(settings: Settings | Mapping[str, str | None] | None) -> Settings:
        return settings if isinstance(settings, Settings) else Settings(settings)

    @staticmethod
    def connection_string(settings: Settings | Mapping[str, str | None] | None) -> str | None:
        config = MediaStorageConfiguration._config(settings)
        explicit = config.first_non_empty(
            "MEDIA_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_CONNECTION_STRING"
        )
        if explicit is not None:
            return explicit
        legacy = config.get("AzureWebJobsStorage")
        if legacy is not None and (
            "AccountName=" in legacy or legacy.strip().lower().startswith("usedevelopmentstorage")
        ):
            return legacy
        return None

    @staticmethod
    def account_name(settings: Settings | Mapping[str, str | None] | None) -> str | None:
        config = MediaStorageConfiguration._config(settings)
        return config.first_non_empty(
            "MEDIA_STORAGE_ACCOUNT_NAME",
            "AzureWebJobsStorage__accountName",
            "AzureWebJobsStorage:accountName",
        )

    @staticmethod
    def client_id(settings: Settings | Mapping[str, str | None] | None) -> str | None:
        config = MediaStorageConfiguration._config(settings)
        return config.first_non_empty(
            "MEDIA_STORAGE_CLIENT_ID", "AzureWebJobsStorage__clientId", "AZURE_CLIENT_ID"
        )

    @staticmethod
    def is_configured(settings: Settings | Mapping[str, str | None] | None) -> bool:
        return bool(
            MediaStorageConfiguration.connection_string(settings)
            or MediaStorageConfiguration.account_name(settings)
        )

    @staticmethod
    def create_client(
        settings: Settings | Mapping[str, str | None] | None,
    ) -> BlobServiceClient | None:
        connection_string = MediaStorageConfiguration.connection_string(settings)
        if connection_string:
            return BlobServiceClient.from_connection_string(connection_string)
        account = MediaStorageConfiguration.account_name(settings)
        if not account or not account.strip():
            return None
        client_id = MediaStorageConfiguration.client_id(settings)
        credential = (
            ManagedIdentityCredential(client_id=client_id)
            if client_id and client_id.strip()
            else DefaultAzureCredential()
        )
        return BlobServiceClient(
            account_url=f"https://{account.strip()}.blob.core.windows.net",
            credential=credential,
        )


class AzureBlobMediaStore:
    def __init__(self, client: BlobServiceClient) -> None:
        self._client = client

    @property
    def is_configured(self) -> bool:
        return True

    @staticmethod
    def _metadata(metadata: Mapping[str, str] | None) -> dict[str, str]:
        return {str(key).lower(): str(value) for key, value in (metadata or {}).items()}

    def _upload_sync(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str,
        metadata: Mapping[str, str] | None,
        overwrite: bool,
    ) -> bool:
        blob = self._client.get_blob_client(container=container, blob=blob_name)
        try:
            blob.upload_blob(
                data,
                overwrite=overwrite,
                content_settings=ContentSettings(content_type=content_type),
                metadata=self._metadata(metadata),
            )
        except ResourceExistsError:
            if overwrite:
                raise
            return False
        return True

    async def upload_blob_async(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str,
        metadata: Mapping[str, str] | None = None,
        overwrite: bool = False,
    ) -> bool:
        return await asyncio.to_thread(
            self._upload_sync, container, blob_name, data, content_type, metadata, overwrite
        )

    def _download_sync(self, container: str, blob_name: str) -> bytes | None:
        blob = self._client.get_blob_client(container=container, blob=blob_name)
        try:
            return blob.download_blob().readall()
        except ResourceNotFoundError:
            return None

    async def get_blob_async(self, container: str, blob_name: str) -> bytes | None:
        return await asyncio.to_thread(self._download_sync, container, blob_name)

    def _delete_sync(self, container: str, blob_name: str) -> None:
        blob = self._client.get_blob_client(container=container, blob=blob_name)
        try:
            blob.delete_blob()
        except ResourceNotFoundError:
            return

    async def delete_blob_async(self, container: str, blob_name: str) -> None:
        await asyncio.to_thread(self._delete_sync, container, blob_name)


def create_media_blob_store(
    settings: Settings | Mapping[str, str | None] | None,
) -> IMediaBlobStore:
    client = MediaStorageConfiguration.create_client(settings)
    if client is None:
        return InMemoryMediaBlobStore()
    return AzureBlobMediaStore(client)


class _UploadLockState:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.owner: object | None = None
        self.depth = 0


class _KeyedUploadLocks:
    def __init__(self) -> None:
        self._states: dict[tuple[str, str], _UploadLockState] = {}

    @asynccontextmanager
    async def hold(self, memory_id: str, content_hash: str) -> AsyncIterator[None]:
        state = self._states.setdefault((memory_id, content_hash), _UploadLockState())
        task = asyncio.current_task()
        if state.owner is task:
            state.depth += 1
        else:
            await state.lock.acquire()
            state.owner = task
            state.depth = 1
        try:
            yield
        finally:
            state.depth -= 1
            if state.depth == 0:
                state.owner = None
                state.lock.release()


_GLOBAL_UPLOAD_LOCKS = _KeyedUploadLocks()


class MediaStorageService:
    def __init__(self, blobs: IMediaBlobStore) -> None:
        self._blobs = blobs
        self._lock_namespace = str(id(blobs))

    def upload_scope(self, memory_id: str, content_hash: str) -> Any:
        return _GLOBAL_UPLOAD_LOCKS.hold(f"{self._lock_namespace}:{memory_id}", content_hash)

    async def _upload_owned(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str,
        metadata: Mapping[str, str],
        created: list[tuple[str, str]],
    ) -> None:
        existed = await self._blobs.get_blob_async(container, blob_name) is not None
        owned = await self._blobs.upload_blob_async(
            container,
            blob_name,
            data,
            content_type,
            metadata,
            overwrite=False,
        )
        if owned is True or (owned is None and not existed):
            created.append((container, blob_name))

    async def _cleanup_created(self, created: list[tuple[str, str]]) -> None:
        for container, blob_name in reversed(created):
            try:
                await self.delete_media_async(container, blob_name)
            except Exception:
                continue

    async def _store_locked_media(
        self,
        descriptor: MediaDescriptor,
        data: bytes,
        blob_metadata: Mapping[str, str],
        created: list[tuple[str, str]],
    ) -> StoredMedia:
        derivative_payloads = (
            generate_photo_derivatives(data) if descriptor.kind is MediaKind.PHOTO else {}
        )
        await self._upload_owned(
            descriptor.container,
            descriptor.blob_name,
            data,
            descriptor.content_type,
            blob_metadata,
            created,
        )
        derived: dict[str, str] = {}
        for variant, payload in derivative_payloads.items():
            blob_name = f"{descriptor.memory_id}/{descriptor.content_hash}/{variant}.jpg"
            await self._upload_owned(
                DERIVED_CONTAINER,
                blob_name,
                payload,
                "image/jpeg",
                {
                    **blob_metadata,
                    "memoryid": descriptor.memory_id,
                    "contenthash": descriptor.content_hash,
                    "variant": variant,
                },
                created,
            )
            derived[variant] = blob_name
        return StoredMedia(
            descriptor=descriptor,
            derived_blobs=derived,
            created_blobs=tuple(created),
        )

    async def store_media_async(
        self,
        memory_id: str,
        file_name: str,
        content_type: str,
        data: bytes,
        *,
        metadata: Mapping[str, str] | None = None,
    ) -> StoredMedia:
        descriptor = validate_media_upload(memory_id, file_name, content_type, data)
        blob_metadata = {
            "memoryid": descriptor.memory_id,
            "contenthash": descriptor.content_hash,
            "mediakind": descriptor.kind.value,
            "originalfilename": descriptor.original_filename,
            **{str(key): str(value) for key, value in (metadata or {}).items()},
        }
        created: list[tuple[str, str]] = []
        async with self.upload_scope(descriptor.memory_id, descriptor.content_hash):
            try:
                return await self._store_locked_media(descriptor, data, blob_metadata, created)
            except BaseException:
                await self._cleanup_created(created)
                raise

    async def read_media_async(self, container: str, blob_name: str) -> bytes | None:
        return await self._blobs.get_blob_async(container, blob_name)

    async def delete_media_async(self, container: str, blob_name: str) -> None:
        await self._blobs.delete_blob_async(container, blob_name)

    async def _delete_blobs(self, blobs: list[tuple[str, str]]) -> None:
        for container, blob_name in blobs:
            await self.delete_media_async(container, blob_name)

    async def delete_created_media_async(self, stored: StoredMedia) -> None:
        descriptor = stored.descriptor
        async with self.upload_scope(descriptor.memory_id, descriptor.content_hash):
            await self._delete_blobs(list(stored.created_blobs))

    async def delete_stored_media_async(self, stored: StoredMedia) -> None:
        descriptor = stored.descriptor
        all_blobs = [
            (descriptor.container, descriptor.blob_name),
            *((DERIVED_CONTAINER, blob_name) for blob_name in stored.derived_blobs.values()),
        ]
        async with self.upload_scope(descriptor.memory_id, descriptor.content_hash):
            await self._delete_blobs(all_blobs)
