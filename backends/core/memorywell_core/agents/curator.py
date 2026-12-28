"""Curator metadata extraction and embedding helpers."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import InvalidOperationError
from .clients import ChatMessage, EmbeddingDimensions, IChatCompletionClient, IEmbeddingClient


def _as_string(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return bool(value)


@dataclass(frozen=True)
class CuratedMemory:
    chronicle_id: str
    contributor_id: str
    text: str
    topic: str = ""
    milestone: str | None = None
    date: str | None = None
    alias_at_write_time: str = ""
    alias_change_requested: bool = False
    requested_alias: str | None = None
    embedding: Sequence[float] | None = None

    @classmethod
    def from_extraction(
        cls,
        chronicle_id: str,
        contributor_id: str,
        text: str,
        alias: str,
        extracted: Mapping[str, Any],
    ) -> CuratedMemory:
        return cls(
            chronicle_id,
            contributor_id,
            text,
            _as_string(extracted.get("topic")) or "",
            _as_string(extracted.get("milestone")),
            _as_string(extracted.get("date")),
            alias,
            _as_bool(extracted.get("aliasChangeRequested")),
            _as_string(extracted.get("requestedAlias")),
        )


class Curator:
    EXTRACTION_SYSTEM = (
        "You extract structured metadata from a family memory submission. "
        "Return JSON with keys: topic (short), milestone (string or null), "
        "date (ISO date or null), aliasChangeRequested (bool), requestedAlias "
        "(string or null). Only set aliasChangeRequested when the contributor "
        "explicitly asks to be called by a new name."
    )

    @staticmethod
    def build_extraction_prompt(text: str) -> list[ChatMessage]:
        return [
            ChatMessage("system", Curator.EXTRACTION_SYSTEM),
            ChatMessage("user", text),
        ]

    @staticmethod
    def parse_extraction(raw: str) -> dict[str, Any]:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as error:
            raise InvalidOperationError("Curator returned invalid JSON.") from error
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def deterministic_fallback_extraction() -> dict[str, Any]:
        return {"topic": "uncategorized", "aliasChangeRequested": False}

    @staticmethod
    async def extract_metadata_async(
        text: str, completion_client: IChatCompletionClient
    ) -> dict[str, Any]:
        raw = await completion_client.complete_async(Curator.build_extraction_prompt(text), True)
        return Curator.parse_extraction(raw)

    @staticmethod
    async def generate_embedding_async(
        text: str, embedding_client: IEmbeddingClient
    ) -> list[float]:
        embedding = await embedding_client.generate_embedding_async(text)
        values = [float(value) for value in embedding]
        if len(values) != EmbeddingDimensions.SIZE:
            raise InvalidOperationError(
                f"Embedding must contain {EmbeddingDimensions.SIZE} dimensions, got {len(values)}."
            )
        return values
