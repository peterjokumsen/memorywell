"""Speech-to-text client contract and Azure OpenAI transcription adapter."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ..config import Settings
from ..errors import InvalidOperationError
from .context import AiCallContext
from .usage import AiUsageKind, AiUsageTracker


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    duration_seconds: float
    model: str


class ITranscriptionClient(Protocol):
    @property
    def model_version(self) -> str: ...

    async def transcribe_async(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        duration_seconds: float | None = None,
    ) -> TranscriptionResult: ...


class AzureOpenAiTranscriptionClient:
    def __init__(
        self,
        settings: Settings | Mapping[str, str | None] | None,
        usage_tracker: AiUsageTracker | None = None,
    ) -> None:
        self._settings = settings if isinstance(settings, Settings) else Settings(settings)
        self._usage_tracker = usage_tracker
        self._deployment = (
            self._settings.get("AZURE_OPENAI_TRANSCRIPTION_DEPLOYMENT") or "whisper-1"
        )

    @property
    def model_version(self) -> str:
        return self._deployment

    def _required_settings(self) -> tuple[str, str]:
        endpoint = self._settings.get("AZURE_OPENAI_ENDPOINT")
        key = self._settings.get("AZURE_OPENAI_API_KEY")
        if not endpoint or not endpoint.strip() or not key or not key.strip():
            raise InvalidOperationError("Azure OpenAI transcription model not configured")
        return endpoint.rstrip("/"), key

    async def transcribe_async(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        duration_seconds: float | None = None,
    ) -> TranscriptionResult:
        endpoint, key = self._required_settings()
        context = AiCallContext.current()
        household_id = context.household_id if context is not None else None
        agent = context.agent if context is not None else "transcription"
        lease = None
        if self._usage_tracker is not None:
            lease = self._usage_tracker.begin_call(household_id, agent, AiUsageKind.AUDIO)
        try:
            url = (
                f"{endpoint}/openai/deployments/{self._deployment}"
                "/audio/transcriptions?api-version=2024-06-01"
            )
            payload = await asyncio.to_thread(
                self._post_audio, url, key, audio, filename, content_type
            )
            response = self._parse_response(payload, duration_seconds)
            if lease is not None:
                lease.complete(self._deployment, 0, 0, response.duration_seconds)
            return response
        finally:
            if lease is not None:
                lease.dispose()

    @staticmethod
    def _multipart_body(audio: bytes, filename: str, content_type: str) -> tuple[bytes, str]:
        boundary = f"----memorywell-{uuid.uuid4().hex}"
        parts = [
            f"--{boundary}\r\n".encode(),
            b'Content-Disposition: form-data; name="model"\r\n\r\n',
            b"whisper-1\r\n",
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
            f"Content-Type: {content_type}\r\n\r\n".encode(),
            audio,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
        return b"".join(parts), f"multipart/form-data; boundary={boundary}"

    def _post_audio(
        self,
        url: str,
        key: str,
        audio: bytes,
        filename: str,
        content_type: str,
    ) -> str:
        body, multipart_type = self._multipart_body(audio, filename, content_type)
        request = urllib.request.Request(
            url,
            data=body,
            headers={"api-key": key, "Content-Type": multipart_type},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120.0) as response:
                return response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace") if error.fp else ""
            raise InvalidOperationError(
                f"Azure OpenAI transcription failed with {error.code}: {detail}"
            ) from error
        except urllib.error.URLError as error:
            raise InvalidOperationError(f"Azure OpenAI transcription failed: {error}") from error

    def _parse_response(self, raw: str, duration_hint: float | None) -> TranscriptionResult:
        try:
            parsed: Any = json.loads(raw)
        except json.JSONDecodeError as error:
            raise InvalidOperationError(
                "Azure OpenAI transcription returned invalid JSON."
            ) from error
        if not isinstance(parsed, dict):
            raise InvalidOperationError("Azure OpenAI transcription response must be an object.")
        text = parsed.get("text")
        if not isinstance(text, str):
            raise InvalidOperationError("Azure OpenAI transcription response is missing text.")
        duration = parsed.get("duration")
        if isinstance(duration, int | float) and not isinstance(duration, bool):
            seconds = max(0.0, float(duration))
        else:
            seconds = max(0.0, float(duration_hint or 0.0))
        return TranscriptionResult(text, seconds, self._deployment)
