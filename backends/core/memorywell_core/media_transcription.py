"""Idempotent voice transcription processing over persisted media and results."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from .agents.context import AiCallContext
from .agents.transcription import ITranscriptionClient, TranscriptionResult
from .agents.usage import TranscriptionResultCache
from .errors import AiQuotaExceededError, InvalidOperationError
from .media import IMediaBlobStore
from .persistence.uuid5 import Uuid5
from .time_util import iso, utc_now


def _read_string(data: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _read_seconds(data: Mapping[str, Any]) -> float | None:
    value = data.get("audio_duration")
    if value is None:
        value = data.get("audioDuration")
    if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
        return float(value)
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return None
        return parsed if parsed >= 0 else None
    return None


class TranscriptionProcessingService:
    def __init__(
        self,
        documents: Any,
        media_blobs: IMediaBlobStore,
        client: ITranscriptionClient,
        cache: TranscriptionResultCache,
        logger: logging.Logger | None = None,
    ) -> None:
        self._documents = documents
        self._media_blobs = media_blobs
        self._client = client
        self._cache = cache
        self._logger = logger

    @staticmethod
    def transcript_id(memory_id: str, content_hash: str) -> str:
        return str(Uuid5.create(f"transcript|{memory_id}|{content_hash}"))

    async def process_async(self, data: Mapping[str, Any]) -> dict[str, Any]:
        memory_id = _read_string(data, "memory_id", "memoryId")
        chronicle_id = _read_string(data, "chronicle_id", "chronicleId")
        content_hash = _read_string(data, "content_hash", "contentHash")
        container = _read_string(data, "container", "sourceContainer")
        blob_name = _read_string(data, "blob_name", "blobName")
        if not memory_id or not chronicle_id or not content_hash or not container or not blob_name:
            raise InvalidOperationError(
                "Transcription event is missing memory_id, chronicle_id, "
                "content_hash, container or blob_name."
            )
        transcript_id = self.transcript_id(memory_id, content_hash)
        existing = await self._documents.get_async("transcripts", transcript_id, chronicle_id)
        if self._is_reusable(existing, content_hash):
            return existing
        audio = await self._media_blobs.get_blob_async(container, blob_name)
        if audio is None:
            raise InvalidOperationError(
                f"Transcription source blob is missing for memory {memory_id}."
            )
        try:
            result = await self._transcribe_with_cache(
                content_hash, audio, data, _read_seconds(data)
            )
        except AiQuotaExceededError as error:
            return await self._persist_deferred(
                transcript_id, memory_id, chronicle_id, content_hash, data, existing, error
            )
        record = self._record(
            transcript_id=transcript_id,
            memory_id=memory_id,
            chronicle_id=chronicle_id,
            content_hash=content_hash,
            data=data,
            result=result,
            existing=existing,
        )
        await self._documents.upsert_async("transcripts", record)
        if self._logger is not None:
            self._logger.info(
                "Transcription completed for memory %s (%d characters)",
                memory_id,
                len(result.text),
            )
        return record

    @staticmethod
    def _is_reusable(existing: dict[str, Any] | None, content_hash: str) -> bool:
        return bool(
            existing
            and existing.get("status") == "completed"
            and existing.get("contentHash") == content_hash
            and isinstance(existing.get("text"), str)
        )

    async def _transcribe_with_cache(
        self,
        content_hash: str,
        audio: bytes,
        data: Mapping[str, Any],
        duration_hint: float | None,
    ) -> TranscriptionResult:
        filename = _read_string(data, "filename") or "voice-note"
        content_type = _read_string(data, "content_type", "contentType") or "audio/mpeg"

        async def transcribe() -> TranscriptionResult:
            return await self._client.transcribe_async(audio, filename, content_type, duration_hint)

        household_id = _read_string(data, "household_id", "householdId")
        chronicle_id = _read_string(data, "chronicle_id", "chronicleId") or ""
        with AiCallContext.begin(household_id or chronicle_id, "transcription"):
            result: Any = await self._cache.get_or_add_async(
                content_hash, self._client.model_version, transcribe
            )
        if not isinstance(result, TranscriptionResult):
            raise InvalidOperationError("Transcription client returned an invalid result.")
        return result

    async def _persist_deferred(
        self,
        transcript_id: str,
        memory_id: str,
        chronicle_id: str,
        content_hash: str,
        data: Mapping[str, Any],
        existing: dict[str, Any] | None,
        error: AiQuotaExceededError,
    ) -> dict[str, Any]:
        now = utc_now()
        document = self._base_document(
            transcript_id, memory_id, chronicle_id, content_hash, data, existing, now
        )
        document.update(
            {
                "status": "quota-deferred",
                "text": None,
                "transcript": None,
                "errorType": type(error).__name__,
                "updatedAt": iso(now),
            }
        )
        await self._documents.upsert_async("transcripts", document)
        return document

    @staticmethod
    def _base_document(
        transcript_id: str,
        memory_id: str,
        chronicle_id: str,
        content_hash: str,
        data: Mapping[str, Any],
        existing: dict[str, Any] | None,
        now: Any,
    ) -> dict[str, Any]:
        created_at = (
            existing.get("createdAt")
            if existing and isinstance(existing.get("createdAt"), str)
            else iso(now)
        )
        return {
            "id": transcript_id,
            "householdId": _read_string(data, "household_id", "householdId"),
            "chronicleId": chronicle_id,
            "contributorId": _read_string(data, "contributor_id", "contributorId"),
            "memoryId": memory_id,
            "contentHash": content_hash,
            "sourceContainer": _read_string(data, "container", "sourceContainer"),
            "sourceBlobName": _read_string(data, "blob_name", "blobName"),
            "contentType": _read_string(data, "content_type", "contentType"),
            "filename": _read_string(data, "filename"),
            "createdAt": created_at,
        }

    def _record(
        self,
        *,
        transcript_id: str,
        memory_id: str,
        chronicle_id: str,
        content_hash: str,
        data: Mapping[str, Any],
        result: TranscriptionResult,
        existing: dict[str, Any] | None,
    ) -> dict[str, Any]:
        now = utc_now()
        document = self._base_document(
            transcript_id, memory_id, chronicle_id, content_hash, data, existing, now
        )
        document.update(
            {
                "status": "completed",
                "text": result.text,
                "transcript": result.text,
                "model": result.model,
                "audioSeconds": result.duration_seconds,
                "updatedAt": iso(now),
            }
        )
        return document
