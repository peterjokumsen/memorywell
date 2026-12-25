"""Chat and embedding client contracts and Azure OpenAI HTTP adapters."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from ..config import Settings
from ..errors import InvalidOperationError
from .context import AiCallContext
from .usage import AiUsageKind, AiUsageTracker


class EmbeddingDimensions:
    SIZE = 1536


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


class IChatCompletionClient(Protocol):
    async def complete_async(self, messages: Sequence[ChatMessage], json_object: bool) -> str: ...


class IEmbeddingClient(Protocol):
    async def generate_embedding_async(self, text: str) -> Sequence[float]: ...


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    body: str


class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: Mapping[str, Any],
        timeout: float,
    ) -> HttpResponse: ...


class UrlLibHttpTransport:
    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: Mapping[str, Any],
        timeout: float,
    ) -> HttpResponse:
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=dict(headers),
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return HttpResponse(int(response.status), response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace") if error.fp else ""
            raise InvalidOperationError(
                f"Azure OpenAI request failed with {error.code}: {detail}"
            ) from error
        except urllib.error.URLError as error:
            raise InvalidOperationError(f"Azure OpenAI request failed: {error}") from error


def _usage_number(usage: Any, key: str) -> int:
    if isinstance(usage, dict):
        value = usage.get(key)
        if isinstance(value, int | float) and not isinstance(value, bool):
            return int(value)
    return 0


def _request_json(
    transport: HttpTransport,
    url: str,
    headers: Mapping[str, str],
    body: Mapping[str, Any],
    timeout: float = 30.0,
) -> Any:
    response = transport.request("POST", url, headers, body, timeout)
    if not 200 <= response.status_code < 300:
        raise InvalidOperationError(f"Azure OpenAI request failed with {response.status_code}.")
    try:
        return json.loads(response.body)
    except json.JSONDecodeError as error:
        raise InvalidOperationError("Azure OpenAI returned invalid JSON.") from error


class AzureOpenAiChatCompletionClient:
    def __init__(
        self,
        settings: Settings | Mapping[str, str | None] | None,
        transport: HttpTransport | None = None,
        usage_tracker: AiUsageTracker | None = None,
    ) -> None:
        self._settings = settings if isinstance(settings, Settings) else Settings(settings)
        self._transport = transport or UrlLibHttpTransport()
        self._usage_tracker = usage_tracker

    async def complete_async(self, messages: Sequence[ChatMessage], json_object: bool) -> str:
        endpoint = self._settings.get("AZURE_OPENAI_ENDPOINT")
        key = self._settings.get("AZURE_OPENAI_API_KEY")
        deployment = self._settings.get("AZURE_OPENAI_DEPLOYMENT") or "gpt-4o-mini"
        if endpoint is None or not endpoint.strip() or key is None or not key.strip():
            raise InvalidOperationError("Azure OpenAI not configured")
        context = AiCallContext.current()
        household_id = context.household_id if context is not None else None
        agent = context.agent if context is not None else "chat"
        lease = None
        if self._usage_tracker is not None:
            lease = self._usage_tracker.begin_call(household_id, agent, AiUsageKind.CHAT)
        try:
            url = (
                f"{endpoint.rstrip('/')}/openai/deployments/{deployment}"
                "/chat/completions?api-version=2024-08-01-preview"
            )
            payload: dict[str, Any] = {
                "messages": [
                    {"role": message.role, "content": message.content} for message in messages
                ]
            }
            if json_object:
                payload["response_format"] = {"type": "json_object"}
            response = await asyncio.to_thread(
                _request_json,
                self._transport,
                url,
                {"api-key": key, "Content-Type": "application/json"},
                payload,
            )
            if lease is not None:
                usage = response.get("usage") if isinstance(response, dict) else None
                lease.complete(
                    deployment,
                    _usage_number(usage, "prompt_tokens"),
                    _usage_number(usage, "completion_tokens"),
                )
            try:
                content = response["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as error:
                raise InvalidOperationError(
                    "Azure OpenAI chat response is missing choices."
                ) from error
            return content if isinstance(content, str) else ""
        finally:
            if lease is not None:
                lease.dispose()


class AzureOpenAiEmbeddingClient:
    def __init__(
        self,
        settings: Settings | Mapping[str, str | None] | None,
        transport: HttpTransport | None = None,
        usage_tracker: AiUsageTracker | None = None,
    ) -> None:
        self._settings = settings if isinstance(settings, Settings) else Settings(settings)
        self._transport = transport or UrlLibHttpTransport()
        self._usage_tracker = usage_tracker

    async def generate_embedding_async(self, text: str) -> list[float]:
        endpoint = self._settings.get("AZURE_OPENAI_ENDPOINT")
        key = self._settings.get("AZURE_OPENAI_API_KEY")
        deployment = (
            self._settings.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT") or "text-embedding-3-small"
        )
        if endpoint is None or not endpoint.strip() or key is None or not key.strip():
            raise InvalidOperationError("Azure OpenAI embedding model not configured")
        context = AiCallContext.current()
        household_id = context.household_id if context is not None else None
        agent = context.agent if context is not None else "embedding"
        lease = None
        if self._usage_tracker is not None:
            lease = self._usage_tracker.begin_call(household_id, agent, AiUsageKind.EMBEDDING)
        try:
            url = (
                f"{endpoint.rstrip('/')}/openai/deployments/{deployment}"
                "/embeddings?api-version=2024-08-01-preview"
            )
            response = await asyncio.to_thread(
                _request_json,
                self._transport,
                url,
                {"api-key": key, "Content-Type": "application/json"},
                {"input": text, "dimensions": EmbeddingDimensions.SIZE},
            )
            try:
                raw = response["data"][0]["embedding"]
                embedding = [float(value) for value in raw]
            except (KeyError, IndexError, TypeError, ValueError) as error:
                raise InvalidOperationError(
                    "Azure OpenAI embedding response is malformed."
                ) from error
            if len(embedding) != EmbeddingDimensions.SIZE:
                raise InvalidOperationError(
                    f"Embedding model returned {len(embedding)} dimensions; "
                    f"expected {EmbeddingDimensions.SIZE}."
                )
            if lease is not None:
                usage = response.get("usage") if isinstance(response, dict) else None
                lease.complete(deployment, _usage_number(usage, "prompt_tokens"))
            return embedding
        finally:
            if lease is not None:
                lease.dispose()
