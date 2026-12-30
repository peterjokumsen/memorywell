"""Deterministic memory write service (no model, network or queue dependency)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from ..persistence.documents import IDocumentStore
from ..persistence.memory import MemoryDocument, MemoryRepository
from ..time_util import utc_now
from .aliases import AliasProcessingResult, AliasService


@dataclass(frozen=True)
class MemoryWriteRequest:
    chronicle_id: str
    contributor_id: str
    alias: str
    text: str
    household_id: str | None = None
    id: str | None = None
    date: str | None = None
    topic: str | None = None
    milestone: str | None = None
    alias_change_requested: bool = False
    requested_alias: str | None = None
    author_name: str | None = None
    author_relation: str | None = None
    is_private: bool = False
    tags: tuple[str, ...] = ()
    source: str = "manual"
    idempotency_evidence: Mapping[str, str] | None = None


@dataclass(frozen=True)
class MemoryWriteOutcome:
    memory: MemoryDocument
    alias: AliasProcessingResult | None = None


class MemoryWriteService:
    """Builds and persists canonical memories deterministically."""

    def __init__(
        self,
        repository: MemoryRepository,
        documents: IDocumentStore | None = None,
    ) -> None:
        self._repository = repository
        self._documents = documents

    async def process_async(self, request: MemoryWriteRequest) -> MemoryDocument:
        saved = await self._repository.save_async(self._build_memory(request))
        await self._apply_alias_if_requested(saved, request)
        return saved

    async def record_async(self, request: MemoryWriteRequest) -> MemoryWriteOutcome:
        saved = await self.process_async(request)
        alias = None
        if request.alias_change_requested and request.requested_alias:
            alias = AliasProcessingResult(True, "ok", None, None)
        return MemoryWriteOutcome(saved, alias)

    @staticmethod
    def _build_memory(request: MemoryWriteRequest) -> MemoryDocument:
        now = utc_now()
        memory_id = request.id or str(uuid.uuid4())
        topic = (
            request.topic.strip() if request.topic and request.topic.strip() else "uncategorized"
        )
        date_value = request.date.strip() if request.date and request.date.strip() else None
        if date_value is None:
            date_value = now.date().isoformat()
        return MemoryDocument(
            id=memory_id,
            household_id=request.household_id,
            chronicle_id=request.chronicle_id,
            contributor_id=request.contributor_id,
            alias_at_write_time=request.alias,
            author_alias=request.alias,
            author_name=request.author_name if request.author_name is not None else request.alias,
            author_relation=request.author_relation if request.author_relation is not None else "",
            body=request.text,
            text=request.text,
            topic=topic,
            milestone=request.milestone,
            milestone_chapter=request.milestone,
            date=date_value,
            alias_change_requested=request.alias_change_requested,
            requested_alias=request.requested_alias,
            is_private=request.is_private,
            tags=list(request.tags),
            source=request.source,
            created_at=now,
            updated_at=now,
            idempotency_evidence=(
                dict(request.idempotency_evidence) if request.idempotency_evidence else None
            ),
        )

    async def _apply_alias_if_requested(
        self, memory: MemoryDocument, request: MemoryWriteRequest
    ) -> AliasProcessingResult | None:
        if not request.alias_change_requested or not request.requested_alias:
            return None
        if self._documents is None:
            return None
        return await AliasService(self._documents).process_memory_alias_async(memory)
