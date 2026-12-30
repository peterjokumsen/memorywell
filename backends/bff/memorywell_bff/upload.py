"""Multipart upload validation, private blob persistence and event publication."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, cast

from memorywell_core.errors import InvalidOperationError
from memorywell_core.media import (
    MediaKind,
    MediaStorageService,
    MediaTooLargeError,
    MediaValidationError,
    StoredMedia,
    validate_media_upload,
)
from memorywell_core.security import AuthenticatedPrincipal

from .authorization import BffAuthorizationService
from .models import BffResult, is_deleted, read_string

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class BffUploadFile:
    file_name: str
    content_type: str
    size: int
    data: bytes = b""


@dataclass(frozen=True)
class BffUploadForm:
    fields: dict[str, str]
    file: BffUploadFile | None


@dataclass(frozen=True)
class BffUploadParseOutcome:
    form: BffUploadForm | None
    too_large: bool


def _read_boundary(content_type: str) -> str | None:
    for part in content_type.split(";"):
        trimmed = part.strip()
        if not trimmed.lower().startswith("boundary="):
            continue
        value = trimmed[len("boundary=") :].strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            return value[1:-1]
        return value
    return None


def _index_of(source: bytes, pattern: bytes, start: int = 0) -> int:
    if not pattern or len(source) < len(pattern):
        return -1
    return source.find(pattern, max(0, start))


def _header_value(headers: str, name: str) -> str | None:
    for line in headers.split("\r\n"):
        colon = line.find(":")
        if colon <= 0:
            continue
        if line[:colon].strip().lower() == name.lower():
            return line[colon + 1 :].strip()
    return None


def _parameter_value(header: str | None, name: str) -> str | None:
    if header is None or not header.strip():
        return None
    prefix = name.lower() + "="
    for segment in header.split(";"):
        trimmed = segment.strip()
        if not trimmed.lower().startswith(prefix):
            continue
        value = trimmed[len(name) + 1 :].strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            return value[1:-1]
        return value
    return None


class BffMultipartParser:
    MAX_UPLOAD_BYTES = MAX_UPLOAD_BYTES

    @classmethod
    async def parse_async(cls, content_type: str | None, body: bytes) -> BffUploadParseOutcome:
        if not content_type or not content_type.strip():
            return BffUploadParseOutcome(None, False)
        if not content_type.lower().startswith("multipart/form-data"):
            return BffUploadParseOutcome(None, False)
        boundary = _read_boundary(content_type)
        if not boundary:
            return BffUploadParseOutcome(None, False)
        if len(body) > cls.MAX_UPLOAD_BYTES:
            return BffUploadParseOutcome(None, True)
        form = cls._parse_parts(body, ("--" + boundary).encode("utf-8"))
        return BffUploadParseOutcome(form, False)

    @classmethod
    def _parse_parts(cls, data: bytes, delimiter: bytes) -> BffUploadForm | None:
        fields: dict[str, str] = {}
        file: BffUploadFile | None = None
        position = _index_of(data, delimiter, 0)
        while position >= 0:
            part_start = position + len(delimiter)
            if data[part_start : part_start + 2] == b"--":
                break
            if data[part_start : part_start + 2] == b"\r\n":
                part_start += 2
            next_position = _index_of(data, delimiter, part_start)
            if next_position < 0:
                break
            parsed_file = cls._parse_part(data[part_start:next_position], fields)
            if parsed_file is not None:
                file = parsed_file
            position = next_position
        if not fields and file is None:
            return None
        return BffUploadForm(fields, file)

    @classmethod
    def _parse_part(cls, part: bytes, fields: dict[str, str]) -> BffUploadFile | None:
        separator = _index_of(part, b"\r\n\r\n", 0)
        if separator < 0:
            return None
        header_text = part[:separator].decode("utf-8", errors="replace")
        content = part[separator + 4 :]
        if len(content) >= 2 and content[-2:] == b"\r\n":
            content = content[:-2]
        disposition = _header_value(header_text, "Content-Disposition")
        name = _parameter_value(disposition, "name")
        if not name or not name.strip():
            return None
        file_name = _parameter_value(disposition, "filename")
        if file_name is None:
            fields[name] = content.decode("utf-8", errors="replace")
            return None
        content_type = _header_value(header_text, "Content-Type") or "application/octet-stream"
        return BffUploadFile(file_name, content_type, len(content), content)


class BffUploadService:
    def __init__(
        self,
        authorization: BffAuthorizationService,
        media_storage: MediaStorageService | None = None,
        store: Any | None = None,
    ) -> None:
        self._authorization = authorization
        self._media_storage = media_storage
        self._store = store

    async def upload_async(
        self,
        principal: AuthenticatedPrincipal | None,
        content_type: str | None,
        body: bytes,
        *,
        idempotency_digest: str | None = None,
    ) -> BffResult:
        if principal is None:
            return _json_error(401, "Unauthorized")
        parsed = await BffMultipartParser.parse_async(content_type, body)
        if parsed.too_large:
            return _json_error(413, "Upload exceeds maximum size")
        form = parsed.form
        if form is None or form.file is None:
            return _json_error(422, "file is required")
        chronicle_id = _clean(form.fields.get("chronicle_id"))
        household_id = _clean(form.fields.get("household_id"))
        decision = await self._authorize_scope(principal, chronicle_id, household_id, form.fields)
        if isinstance(decision, BffResult):
            return decision
        if self._media_storage is None:
            return _json_error(503, "Media storage is not configured")
        memory_id = _clean(form.fields.get("memory_id")) or str(uuid.uuid4())
        target_error = await self._authorize_target_memory(
            principal, memory_id, chronicle_id, household_id
        )
        if target_error is not None:
            return target_error
        content_hash = hashlib.sha256(form.file.data).hexdigest()
        guard = getattr(self._media_storage, "upload_scope", None)
        if callable(guard):
            scope = cast(Callable[[str, str], AbstractAsyncContextManager[None]], guard)
            async with scope(memory_id, content_hash):
                return await self._store_and_finish(
                    form.file,
                    form.fields,
                    principal,
                    memory_id,
                    chronicle_id,
                    household_id,
                    decision,
                    idempotency_digest,
                )
        return await self._store_and_finish(
            form.file,
            form.fields,
            principal,
            memory_id,
            chronicle_id,
            household_id,
            decision,
            idempotency_digest,
        )

    async def _store_and_finish(
        self,
        file: BffUploadFile,
        fields: dict[str, str],
        principal: AuthenticatedPrincipal,
        memory_id: str,
        chronicle_id: str | None,
        household_id: str | None,
        decision: dict[str, Any],
        idempotency_digest: str | None,
    ) -> BffResult:
        try:
            stored = await self._store_media(
                memory_id,
                file,
                chronicle_id,
                household_id,
                decision,
                fields,
            )
        except MediaTooLargeError:
            return _json_error(413, "Upload exceeds maximum size")
        except MediaValidationError as error:
            return _json_error(422, str(error))
        except Exception:
            return _json_error(500, "Media storage failed")
        return await self._finish_upload(
            stored,
            principal,
            memory_id,
            chronicle_id,
            household_id,
            decision,
            idempotency_digest,
        )

    async def _authorize_target_memory(
        self,
        principal: AuthenticatedPrincipal,
        memory_id: str,
        chronicle_id: str | None,
        household_id: str | None,
    ) -> BffResult | None:
        if self._store is None or not getattr(self._store, "is_configured", False):
            return None
        if not chronicle_id or not chronicle_id.strip():
            return _json_error(422, "chronicle_id is required")
        memory = await self._store.find_async("memories", memory_id, chronicle_id)
        if memory is None or is_deleted(memory):
            return _json_error(404, "Memory not found")
        decision = await self._authorization.request_scope().authorize_async(
            principal, "memories", "PATCH", household_id, memory, chronicle_id
        )
        if not decision.allowed:
            return _json_error(decision.status_code, decision.message)
        return None

    async def _finish_upload(
        self,
        stored: StoredMedia,
        principal: AuthenticatedPrincipal,
        memory_id: str,
        chronicle_id: str | None,
        household_id: str | None,
        decision: dict[str, Any],
        idempotency_digest: str | None = None,
    ) -> BffResult:
        _ = decision
        link_error = await self._link_memory_or_error(
            stored,
            principal,
            memory_id,
            chronicle_id,
            household_id,
            idempotency_digest,
        )
        if link_error is not None:
            await self._discard_stored(stored, memory_id, chronicle_id)
            return link_error
        return _json_result(200, self._response_payload(stored, status="stored"))

    async def _stored_media_referenced(
        self,
        stored: StoredMedia,
        memory_id: str | None,
        chronicle_id: str | None,
    ) -> bool:
        if self._store is None or not getattr(self._store, "is_configured", False):
            return False
        if not memory_id or not chronicle_id:
            return False
        memory = await self._store.find_async("memories", memory_id, chronicle_id)
        return isinstance(memory, Mapping) and _memory_references_media(memory, stored)

    async def _discard_stored(
        self,
        stored: StoredMedia,
        memory_id: str | None = None,
        chronicle_id: str | None = None,
    ) -> None:
        if self._media_storage is None:
            return
        if await self._stored_media_referenced(stored, memory_id, chronicle_id):
            return
        try:
            deleter = getattr(self._media_storage, "delete_created_media_async", None)
            if callable(deleter):
                delete_created = cast(Callable[[StoredMedia], Awaitable[Any]], deleter)
                await delete_created(stored)
            else:
                await self._media_storage.delete_stored_media_async(stored)
        except Exception:
            return

    async def _authorize_scope(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str | None,
        household_id: str | None,
        fields: dict[str, str],
    ) -> dict[str, Any] | BffResult:
        scope_document: dict[str, Any] = {}
        if household_id:
            scope_document["householdId"] = household_id
        if chronicle_id:
            scope_document["chronicleId"] = chronicle_id
        authorization = self._authorization.request_scope()
        decision = await authorization.authorize_async(
            principal, "uploads", "POST", household_id, scope_document
        )
        if not decision.allowed:
            return _json_error(decision.status_code, decision.message)
        memberships = await authorization.resolve_memberships_async(principal)
        requested_contributor = _clean(fields.get("contributor_id"))
        resolved_household = household_id
        if not resolved_household and chronicle_id and self._store is not None:
            chronicle = await self._store.find_async("chronicles", chronicle_id, None)
            resolved_household = read_string(chronicle, "householdId")
        membership = next(
            (item for item in memberships if item.household_id == resolved_household),
            None,
        )
        if membership is not None:
            if requested_contributor and not _matches_contributor(
                requested_contributor, membership.contributor_id, membership.user_id
            ):
                return _json_error(403, "Forbidden")
            contributor_id = membership.contributor_id
        else:
            contributor_id = requested_contributor or principal.user_id
        return {
            "household_id": resolved_household,
            "contributor_id": contributor_id,
        }

    async def _store_media(
        self,
        memory_id: str,
        file: BffUploadFile,
        chronicle_id: str | None,
        household_id: str | None,
        decision: dict[str, Any],
        fields: dict[str, str],
    ) -> StoredMedia:
        descriptor = validate_media_upload(memory_id, file.file_name, file.content_type, file.data)
        requested_kind = _clean(fields.get("kind") or fields.get("media_kind"))
        if requested_kind and requested_kind.lower() != descriptor.kind.value:
            raise MediaValidationError("Media kind does not match content type")
        assert self._media_storage is not None
        return await self._media_storage.store_media_async(
            memory_id,
            file.file_name,
            file.content_type,
            file.data,
            metadata={
                "householdid": decision.get("household_id") or household_id or "",
                "chronicleid": chronicle_id or "",
                "contributorid": decision.get("contributor_id") or "",
            },
        )

    async def _link_memory_or_error(
        self,
        stored: StoredMedia,
        principal: AuthenticatedPrincipal,
        memory_id: str,
        chronicle_id: str | None,
        household_id: str | None,
        idempotency_digest: str | None = None,
    ) -> BffResult | None:
        try:
            linked = await self._link_memory(
                stored,
                principal,
                memory_id,
                chronicle_id,
                household_id,
                idempotency_digest,
            )
        except PermissionError:
            return _json_error(403, "Forbidden")
        except InvalidOperationError:
            return _json_error(409, "Memory changed while linking media. Please try again.")
        if not linked:
            return _json_error(404, "Memory not found")
        return None

    async def _link_memory(
        self,
        stored: StoredMedia,
        principal: AuthenticatedPrincipal,
        memory_id: str,
        chronicle_id: str | None,
        household_id: str | None,
        idempotency_digest: str | None = None,
    ) -> bool:
        if self._store is None or not getattr(self._store, "is_configured", False):
            return True
        if not chronicle_id or not chronicle_id.strip():
            return True
        media_document = self._media_document(stored)
        attempts = 5
        for attempt in range(1, attempts + 1):
            current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
            if current is None or is_deleted(current.document):
                return False
            decision = await self._authorization.request_scope().authorize_async(
                principal,
                "memories",
                "PATCH",
                household_id,
                current.document,
                chronicle_id,
            )
            if not decision.allowed:
                raise PermissionError("Media target is no longer writable")
            candidate = self._apply_media(
                current.document,
                stored,
                media_document,
                memory_id,
                household_id,
                idempotency_digest,
            )
            candidate.pop("_etag", None)
            replaced = await self._store.replace_if_version_async(
                "memories", candidate, current.version
            )
            if replaced is not None:
                return True
            if attempt < attempts:
                await _sleep(0.01 * attempt)
        raise InvalidOperationError("Concurrent update conflict.")

    @staticmethod
    def _apply_media(
        memory: dict[str, Any],
        stored: StoredMedia,
        media_document: dict[str, Any],
        memory_id: str,
        household_id: str | None,
        idempotency_digest: str | None = None,
    ) -> dict[str, Any]:
        updated = dict(memory)
        if idempotency_digest:
            updated["idempotencyDigest"] = idempotency_digest
        if stored.descriptor.kind is MediaKind.PHOTO:
            updated["photoMedia"] = media_document
            updated["photoUrl"] = f"/api/media/{memory_id}?kind=photo&variant=display"
        else:
            updated["audioMedia"] = media_document
            updated["hasAudio"] = True
            updated["audioUrl"] = f"/api/media/{memory_id}?kind=voice"
        updated["householdId"] = updated.get("householdId") or household_id
        updated["updatedAt"] = updated.get("updatedAt") or updated.get("createdAt")
        return updated

    @staticmethod
    def _media_document(stored: StoredMedia) -> dict[str, Any]:
        descriptor = stored.descriptor
        document: dict[str, Any] = {
            "container": descriptor.container,
            "blobName": descriptor.blob_name,
            "contentType": descriptor.content_type,
            "contentHash": descriptor.content_hash,
            "originalFilename": descriptor.original_filename,
            "size": descriptor.size,
            "kind": descriptor.kind.value,
        }
        if stored.derived_blobs:
            document["derived"] = dict(stored.derived_blobs)
        return document

    @staticmethod
    def _response_payload(
        stored: StoredMedia, *, status: str, event_id: str | None = None
    ) -> dict[str, Any]:
        descriptor = stored.descriptor
        payload: dict[str, Any] = {
            "filename": descriptor.original_filename,
            "size": descriptor.size,
            "content_type": descriptor.content_type,
            "kind": descriptor.kind.value,
            "content_hash": descriptor.content_hash,
            "container": descriptor.container,
            "blob_name": descriptor.blob_name,
            "status": status,
            "derived_variants": sorted(stored.derived_blobs),
        }
        if event_id is not None:
            payload["event_id"] = event_id
        if stored.derived_blobs:
            payload["derived"] = dict(stored.derived_blobs)
        return payload


def _memory_references_media(memory: Mapping[str, Any], stored: StoredMedia) -> bool:
    content_hash = stored.descriptor.content_hash
    blob_names = {
        stored.descriptor.blob_name,
        *stored.derived_blobs.values(),
    }
    for field in ("photoMedia", "audioMedia"):
        media = memory.get(field)
        if not isinstance(media, Mapping):
            continue
        if media.get("contentHash") == content_hash:
            return True
        blob_name = media.get("blobName")
        if isinstance(blob_name, str) and blob_name in blob_names:
            return True
    return False


async def _sleep(delay: float) -> None:
    import asyncio

    await asyncio.sleep(delay)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


def _matches_contributor(requested: str, contributor_id: str, user_id: str) -> bool:
    return requested in {contributor_id, user_id} or (requested.lower() == contributor_id.lower())


def _json_result(status: int, payload: dict[str, Any]) -> BffResult:
    return BffResult.json_result(status, json.dumps(payload, separators=(",", ":")))


def _json_error(status: int, detail: str) -> BffResult:
    return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))
