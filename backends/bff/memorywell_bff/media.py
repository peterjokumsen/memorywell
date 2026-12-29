"""Authorized streaming retrieval of stored memory media."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from memorywell_core.media import DERIVED_CONTAINER, MediaStorageService
from memorywell_core.security import AuthenticatedPrincipal

from .authorization import BffAuthorizationService
from .models import BffResult, is_deleted, read_string

_NOT_FOUND = "Not found"
_INVALID_MEDIA_RANGE = "Invalid media range"


class BffMediaService:
    def __init__(
        self,
        store: Any,
        authorization: BffAuthorizationService,
        media_storage: MediaStorageService,
    ) -> None:
        self._store = store
        self._authorization = authorization
        self._media_storage = media_storage

    async def get_async(
        self,
        principal: AuthenticatedPrincipal | None,
        memory_id: str,
        query: Mapping[str, str],
        range_header: str | None = None,
    ) -> BffResult:
        if principal is None:
            return _error(401, "Unauthorized")
        if not self._store.is_configured:
            return _error(503, "Cosmos not configured")
        if not memory_id or not memory_id.strip():
            return _error(400, "Missing memory id")
        memory = await self._store.find_async("memories", memory_id, query.get("chronicleId"))
        if memory is None or is_deleted(memory):
            return _error(404, _NOT_FOUND)
        authorization = self._authorization.request_scope()
        decision = await authorization.authorize_async(principal, "memories", "GET", None, memory)
        if not decision.allowed:
            return _error(decision.status_code, decision.message)
        selection = self._select_media(memory, query)
        if isinstance(selection, BffResult):
            return selection
        container, blob_name, content_type = selection
        data = await self._media_storage.read_media_async(container, blob_name)
        if data is None:
            return _error(404, _NOT_FOUND)
        headers = {
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Accept-Ranges": "bytes",
            "Vary": "Authorization",
        }
        if range_header:
            return _range_result(data, content_type, range_header, headers)
        return BffResult.binary(200, data, content_type, headers=headers)

    @staticmethod
    def _select_media(
        memory: Mapping[str, Any], query: Mapping[str, str]
    ) -> tuple[str, str, str] | BffResult:
        kind = (query.get("kind") or "").strip().lower()
        if not kind:
            if isinstance(memory.get("audioMedia"), Mapping):
                kind = "voice"
            elif isinstance(memory.get("photoMedia"), Mapping):
                kind = "photo"
        if kind == "photo":
            return BffMediaService._select_photo(memory, query.get("variant"))
        if kind == "voice":
            return BffMediaService._select_voice(memory, query.get("variant"))
        return _error(404, _NOT_FOUND)

    @staticmethod
    def _select_photo(
        memory: Mapping[str, Any], variant_raw: str | None
    ) -> tuple[str, str, str] | BffResult:
        media = memory.get("photoMedia")
        if not isinstance(media, Mapping):
            return _error(404, _NOT_FOUND)
        variant = (variant_raw or "original").strip().lower()
        if variant in {"display", "thumbnail"}:
            derived = media.get("derived")
            blob_name = derived.get(variant) if isinstance(derived, Mapping) else None
            if not isinstance(blob_name, str) or not blob_name.strip():
                return _error(404, _NOT_FOUND)
            return (DERIVED_CONTAINER, blob_name, "image/jpeg")
        if variant != "original":
            return _error(422, "Invalid media variant")
        return _original(media, "image/jpeg")

    @staticmethod
    def _select_voice(
        memory: Mapping[str, Any], variant_raw: str | None
    ) -> tuple[str, str, str] | BffResult:
        media = memory.get("audioMedia")
        if not isinstance(media, Mapping):
            return _error(404, _NOT_FOUND)
        variant = (variant_raw or "original").strip().lower()
        if variant != "original":
            return _error(422, "Invalid media variant")
        return _original(media, "audio/mpeg")


def _original(media: Mapping[str, Any], default_type: str) -> tuple[str, str, str] | BffResult:
    container = read_string(media, "container")
    blob_name = read_string(media, "blobName")
    if not container or not blob_name:
        return _error(404, _NOT_FOUND)
    content_type = read_string(media, "contentType") or default_type
    return (container, blob_name, content_type)


def _range_result(
    data: bytes, content_type: str, range_header: str, headers: dict[str, str]
) -> BffResult:
    raw = range_header.strip()
    if not raw.lower().startswith("bytes=") or "," in raw:
        return _error(416, _INVALID_MEDIA_RANGE)
    start_raw, _, end_raw = raw[6:].partition("-")
    total = len(data)
    try:
        if not start_raw.strip():
            suffix = int(end_raw.strip())
            if suffix <= 0:
                raise ValueError
            start = max(0, total - suffix)
            end = total - 1
        else:
            start = int(start_raw.strip())
            end = int(end_raw.strip()) if end_raw.strip() else total - 1
    except ValueError:
        return _error(416, _INVALID_MEDIA_RANGE)
    if start < 0 or end < start or start >= total:
        return _error(416, _INVALID_MEDIA_RANGE)
    end = min(end, total - 1)
    chunk = data[start : end + 1]
    return BffResult.binary(
        206,
        chunk,
        content_type,
        headers={
            **headers,
            "Content-Range": f"bytes {start}-{end}/{total}",
            "Content-Length": str(len(chunk)),
        },
    )


def _error(status: int, detail: str) -> BffResult:
    return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))
