"""Memory write pipeline, Guardian processing, digests and change feed."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..agents.clients import EmbeddingDimensions
from ..agents.context import AiCallContext
from ..agents.curator import CuratedMemory, Curator
from ..agents.guardian import Guardian, GuardianScore
from ..errors import AiQuotaExceededError, InvalidOperationError
from ..events.domain import DomainEvent, IEventPublisher
from ..json_util import read_number, read_string
from ..time_util import iso, utc_now
from .documents import IDocumentStore, mutate_document_async
from .memory import MemoryDocument, MemoryRepository
from .uuid5 import Uuid5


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
    prompt_id: str | None = None
    parent_memory_id: str | None = None
    turn_count: int = 0
    conversation_id: str | None = None
    is_private: bool = False
    tags: tuple[str, ...] = ()


class MemoryProcessingService:
    def __init__(
        self,
        repository: MemoryRepository,
        chat_client: Any,
        embedding_client: Any,
        guardian: GuardianProcessingService | None = None,
        events: IEventPublisher | None = None,
    ) -> None:
        self._repository = repository
        self._chat_client = chat_client
        self._embedding_client = embedding_client
        self._guardian = guardian
        self._events = events

    async def process_async(self, request: MemoryWriteRequest) -> MemoryDocument:
        extracted = await self._extract_metadata(request)
        curated = CuratedMemory.from_extraction(
            request.chronicle_id,
            request.contributor_id,
            request.text,
            request.alias,
            extracted,
        )
        embedding = await self._generate_embedding(request)
        memory = self._build_memory(request, curated, embedding)
        saved = await self._repository.save_async(memory)
        if self._events is not None:
            await self._events.publish_async(self._recorded_event(saved))
        if self._guardian is not None:
            saved = await self._process_guardian(saved)
        return saved

    async def _extract_metadata(self, request: MemoryWriteRequest) -> Mapping[str, Any]:
        try:
            with AiCallContext.begin(request.household_id, "curator"):
                return await Curator.extract_metadata_async(request.text, self._chat_client)
        except (AiQuotaExceededError, InvalidOperationError):
            return Curator.deterministic_fallback_extraction()

    async def _generate_embedding(self, request: MemoryWriteRequest) -> list[float] | None:
        try:
            with AiCallContext.begin(request.household_id, "embedding"):
                return await Curator.generate_embedding_async(request.text, self._embedding_client)
        except (AiQuotaExceededError, InvalidOperationError):
            return None

    @staticmethod
    def _build_memory(
        request: MemoryWriteRequest,
        curated: CuratedMemory,
        embedding: list[float] | None,
    ) -> MemoryDocument:
        now = utc_now()
        memory_id = request.id or str(
            Uuid5.create(
                f"memory|{request.chronicle_id}|{request.contributor_id}|"
                f"{request.alias}|{request.text}"
            )
        )
        topic = (
            curated.topic if request.topic is None or not request.topic.strip() else request.topic
        )
        milestone = request.milestone if request.milestone is not None else curated.milestone
        date_value = (
            request.date if request.date is not None and request.date.strip() else curated.date
        )
        if date_value is None or not date_value.strip():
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
            milestone=milestone,
            milestone_chapter=milestone,
            date=date_value,
            alias_change_requested=request.alias_change_requested or curated.alias_change_requested,
            requested_alias=request.requested_alias
            if request.requested_alias is not None
            else curated.requested_alias,
            embedding=embedding,
            prompt_id=request.prompt_id,
            parent_memory_id=request.parent_memory_id,
            turn_count=request.turn_count,
            conversation_id=request.conversation_id,
            is_private=request.is_private,
            tags=list(request.tags),
            created_at=now,
            updated_at=now,
        )

    @staticmethod
    def _recorded_event(saved: MemoryDocument) -> DomainEvent:
        return DomainEvent(
            "memory.recorded",
            f"memories/{saved.id}",
            {
                "memory_id": saved.id,
                "household_id": saved.household_id,
                "chronicle_id": saved.chronicle_id,
                "contributor_id": saved.contributor_id,
                "alias": saved.alias_at_write_time,
                "topic": saved.topic,
                "created_at": saved.created_at,
            },
            id=str(Uuid5.create(f"memory.recorded|{saved.id}")),
        )

    async def _process_guardian(self, saved: MemoryDocument) -> MemoryDocument:
        assert self._guardian is not None
        with AiCallContext.begin(saved.household_id, "guardian"):
            return await self._guardian.process_async(saved)


@dataclass(frozen=True)
class AliasProcessingResult:
    applied: bool
    reason: str | None
    flag_id: str | None
    history: dict[str, Any] | None


def _read_alias(contributor: Mapping[str, Any], chronicle_id: str) -> str | None:
    display_alias = contributor.get("displayAlias")
    if isinstance(display_alias, dict):
        exact = display_alias.get(chronicle_id)
        if isinstance(exact, str) and exact.strip():
            return exact
        wildcard = display_alias.get("*")
        if isinstance(wildcard, str) and wildcard.strip():
            return wildcard
        for value in display_alias.values():
            if isinstance(value, str) and value.strip():
                return value
        return None
    if isinstance(display_alias, str):
        return display_alias
    return None


def _read_aliases(contributor: Mapping[str, Any], chronicle_id: str) -> list[str]:
    alias = _read_alias(contributor, chronicle_id)
    return [alias] if alias is not None and alias.strip() else []


@dataclass
class _AliasContext:
    requested_alias: str
    contributors: list[dict[str, Any]]
    contributor: dict[str, Any] | None
    existing_aliases: set[str]
    own_current: str


class GuardianProcessingService:
    def __init__(
        self,
        repository: MemoryRepository,
        documents: IDocumentStore,
        chat_client: Any,
        events: IEventPublisher,
    ) -> None:
        self._repository = repository
        self._documents = documents
        self._chat_client = chat_client
        self._events = events

    @property
    def repository(self) -> MemoryRepository:
        return self._repository

    async def _unavailable_result(
        self,
        memory: MemoryDocument,
        error: AiQuotaExceededError | InvalidOperationError,
        defer_unavailable: bool,
    ) -> MemoryDocument:
        if not defer_unavailable:
            raise error
        return await self.defer_for_quota_async(memory)

    async def process_async(
        self, memory: MemoryDocument, *, defer_unavailable: bool = True
    ) -> MemoryDocument:
        content = memory.content
        try:
            with AiCallContext.begin(memory.household_id, "guardian"):
                score = await Guardian.score_async(content, self._chat_client)
        except (AiQuotaExceededError, InvalidOperationError) as error:
            return await self._unavailable_result(memory, error, defer_unavailable)
        status = "clean"
        flag_id: str | None = None
        if score.flagged:
            flag_id = str(Uuid5.create(f"flag|memory|{memory.id}"))
            await self._write_flag(memory, score, content, flag_id)
            status = "flagged"
            await self._events.publish_async(
                Guardian.emit_memory_flagged(
                    memory.id,
                    score,
                    flag_id,
                    memory.household_id,
                    memory.chronicle_id,
                    memory.contributor_id,
                )
            )
        if (
            memory.alias_change_requested
            and memory.requested_alias
            and memory.requested_alias.strip()
        ):
            alias_result = await self._process_alias(memory, score)
            if not alias_result.applied:
                if flag_id is None:
                    flag_id = alias_result.flag_id
                if status == "clean":
                    status = "alias-pending"
        memory.change_feed_attempts = 0
        updates: dict[str, Any] = {
            "updatedAt": iso(utc_now()),
            "changeFeedProcessed": True,
            "changeFeedAttempts": 0,
            "guardianStatus": status,
            "guardianFlagId": flag_id,
        }
        if memory.embedding is not None:
            updates["embedding"] = list(memory.embedding)
        saved = await self._repository.update_fields_async(memory.id, memory.chronicle_id, updates)
        return saved if saved is not None else memory

    async def _write_flag(
        self,
        memory: MemoryDocument,
        score: GuardianScore,
        content: str,
        flag_id: str,
    ) -> None:
        flag = Guardian.build_flag(memory.id, score)
        preview = content[:160]
        flag_document = {
            "id": flag_id,
            "householdId": memory.household_id,
            "chronicleId": memory.chronicle_id,
            "contributorId": memory.contributor_id,
            "memoryId": memory.id,
            "type": "memory",
            "status": flag.status,
            "reason": flag.reason,
            "score": flag.score,
            "authorAlias": memory.alias_at_write_time,
            "contentPreview": preview,
            "timestamp": iso(utc_now()),
        }
        await self._documents.upsert_async("flags", flag_document)

    async def defer_for_quota_async(
        self,
        memory: MemoryDocument,
        *,
        change_feed_attempts: int | None = None,
        emit_event: bool | None = None,
    ) -> MemoryDocument:
        should_emit = emit_event
        if should_emit is None:
            should_emit = memory.guardian_status != "quota-deferred"
        updates: dict[str, Any] = {
            "guardianStatus": "quota-deferred",
            "changeFeedProcessed": False,
            "updatedAt": iso(utc_now()),
        }
        if change_feed_attempts is not None:
            updates["changeFeedAttempts"] = change_feed_attempts
        if memory.embedding is not None:
            updates["embedding"] = list(memory.embedding)
        saved = await self._repository.update_fields_async(memory.id, memory.chronicle_id, updates)
        if saved is None:
            return memory
        if not should_emit:
            return saved
        event = Guardian.emit_memory_flagged(
            saved.id,
            GuardianScore(safety=1, reasons=("ai-quota-deferred",)),
            str(Uuid5.create(f"flag|memory|{saved.id}")),
            saved.household_id,
            saved.chronicle_id,
            saved.contributor_id,
        )
        await self._events.publish_async(event)
        return saved

    async def _process_alias(
        self, memory: MemoryDocument, score: GuardianScore
    ) -> AliasProcessingResult:
        assert memory.requested_alias is not None
        requested_alias = memory.requested_alias.strip()
        await self._events.publish_async(
            DomainEvent(
                "alias.requested",
                f"contributors/{memory.contributor_id}/aliases/{memory.chronicle_id}",
                {
                    "memory_id": memory.id,
                    "contributor_id": memory.contributor_id,
                    "chronicle_id": memory.chronicle_id,
                    "household_id": memory.household_id,
                    "requested_alias": requested_alias,
                    "alias_at_write_time": memory.alias_at_write_time,
                },
                id=str(Uuid5.create(f"alias.requested|{memory.id}|{requested_alias}")),
            )
        )
        context = await self._load_alias_context(memory, requested_alias)
        ok, reason = Guardian.validate_alias(
            requested_alias, context.existing_aliases, context.own_current
        )
        if not ok:
            flag_id = await self._write_alias_flag(memory, score, context, reason)
            return AliasProcessingResult(False, reason, flag_id, None)
        return await self._apply_alias(memory, context)

    async def _load_alias_context(
        self, memory: MemoryDocument, requested_alias: str
    ) -> _AliasContext:
        filters = (
            None
            if memory.household_id is None or not memory.household_id.strip()
            else {"householdId": memory.household_id}
        )
        contributors = await self._documents.list_async("contributors", filters)
        existing_aliases: set[str] = set()
        contributor: dict[str, Any] | None = None
        for candidate in contributors:
            if (
                read_string(candidate, "id") == memory.contributor_id
                or read_string(candidate, "userId") == memory.contributor_id
            ):
                contributor = candidate
            existing_aliases.update(_read_aliases(candidate, memory.chronicle_id))
        own_current = (
            (_read_alias(contributor, memory.chronicle_id) or memory.alias_at_write_time)
            if contributor is not None
            else memory.alias_at_write_time
        )
        return _AliasContext(
            requested_alias, contributors, contributor, existing_aliases, own_current
        )

    async def _write_alias_flag(
        self,
        memory: MemoryDocument,
        score: GuardianScore,
        context: _AliasContext,
        reason: str,
    ) -> str:
        flag_id = str(Uuid5.create(f"flag|alias|{memory.id}"))
        flag_document = {
            "id": flag_id,
            "householdId": memory.household_id,
            "chronicleId": memory.chronicle_id,
            "contributorId": memory.contributor_id,
            "memoryId": memory.id,
            "type": "alias",
            "status": "pending",
            "reason": reason,
            "score": max(score.safety, score.sensitivity),
            "authorAlias": memory.alias_at_write_time,
            "requestedAlias": context.requested_alias,
            "contentPreview": f"{context.own_current} → {context.requested_alias}",
            "timestamp": iso(utc_now()),
        }
        await self._documents.upsert_async("flags", flag_document)
        return flag_id

    async def _apply_alias(
        self, memory: MemoryDocument, context: _AliasContext
    ) -> AliasProcessingResult:
        history_id = str(
            Uuid5.create(
                f"alias-history|{memory.contributor_id}|{memory.chronicle_id}|"
                f"{context.requested_alias}"
            )
        )
        existing_history = await self._documents.get_async(
            "aliasHistory", history_id, memory.chronicle_id
        )
        alias_updated_id = str(
            Uuid5.create(
                f"alias.updated|{memory.contributor_id}|{memory.chronicle_id}|"
                f"{context.requested_alias}"
            )
        )
        if existing_history is not None:
            previous = read_string(existing_history, "previousAlias") or context.own_current
            event = Guardian.apply_alias(
                memory.contributor_id,
                context.requested_alias,
                memory.chronicle_id,
                previous,
                memory.household_id,
                memory.id,
            )
            event.id = alias_updated_id
            await self._events.publish_async(event)
            return AliasProcessingResult(True, "ok", None, existing_history)
        await self._update_contributor_alias(memory, context)
        history = {
            "id": history_id,
            "householdId": memory.household_id,
            "chronicleId": memory.chronicle_id,
            "contributorId": memory.contributor_id,
            "previousAlias": context.own_current,
            "newAlias": context.requested_alias,
            "sourceFlagId": None,
            "changedAt": iso(utc_now()),
        }
        await self._documents.upsert_async("aliasHistory", history)
        event = Guardian.apply_alias(
            memory.contributor_id,
            context.requested_alias,
            memory.chronicle_id,
            context.own_current,
            memory.household_id,
            memory.id,
        )
        event.id = alias_updated_id
        await self._events.publish_async(event)
        return AliasProcessingResult(True, "ok", None, history)

    async def _update_contributor_alias(
        self, memory: MemoryDocument, context: _AliasContext
    ) -> None:
        contributor = context.contributor
        if contributor is None:
            return
        contributor_id = read_string(contributor, "id")
        if contributor_id is None or not contributor_id.strip():
            return
        household_id = memory.household_id or read_string(contributor, "householdId")

        def apply_alias(document: dict[str, Any]) -> dict[str, Any]:
            aliases = document.get("displayAlias")
            if not isinstance(aliases, dict):
                aliases = {}
            aliases[memory.chronicle_id] = context.requested_alias
            document["displayAlias"] = aliases
            return document

        await mutate_document_async(
            self._documents,
            "contributors",
            contributor_id,
            household_id,
            apply_alias,
        )


class ReviewFlagDocuments:
    @staticmethod
    def _resolve_flag_id(data: Mapping[str, Any], event_id: str | None) -> str:
        memory_id = read_string(data, "memory_id") or read_string(data, "memoryId")
        flag_id = read_string(data, "flag_id") or read_string(data, "flagId")
        if flag_id is not None:
            return flag_id
        if memory_id is None or not memory_id.strip():
            return event_id or str(uuid.uuid4())
        return str(Uuid5.create(f"flag|memory|{memory_id}"))

    @staticmethod
    def _build_flag(data: Mapping[str, Any], flag_id: str, event_id: str | None) -> dict[str, Any]:
        _ = event_id
        memory_id = read_string(data, "memory_id") or read_string(data, "memoryId")
        score = read_number(data, "score")
        return {
            "id": flag_id,
            "householdId": read_string(data, "household_id") or read_string(data, "householdId"),
            "chronicleId": read_string(data, "chronicle_id") or read_string(data, "chronicleId"),
            "contributorId": read_string(data, "contributor_id")
            or read_string(data, "contributorId"),
            "memoryId": memory_id,
            "type": read_string(data, "type") or "memory",
            "status": read_string(data, "status") or "pending",
            "reason": read_string(data, "reason") or "Event Grid flag",
            "score": score if score is not None else 0,
            "authorAlias": read_string(data, "author_alias")
            or read_string(data, "authorAlias")
            or "",
            "contentPreview": read_string(data, "content_preview")
            or read_string(data, "contentPreview")
            or "",
            "timestamp": iso(utc_now()),
        }

    @staticmethod
    async def upsert_async(
        documents: IDocumentStore,
        data: Mapping[str, Any],
        event_id: str | None = None,
    ) -> dict[str, Any]:
        flag_id = ReviewFlagDocuments._resolve_flag_id(data, event_id)
        flag = ReviewFlagDocuments._build_flag(data, flag_id, event_id)
        existing = await documents.get_async("flags", flag_id, read_string(flag, "chronicleId"))
        if existing is not None:
            return existing
        await documents.upsert_async("flags", flag)
        return flag


class DigestService:
    def __init__(self, repository: MemoryRepository, documents: IDocumentStore) -> None:
        self._repository = repository
        self._documents = documents

    async def generate_async(
        self,
        chronicle_id: str,
        household_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        timestamp = now or utc_now()
        memories = await self._repository.list_async(chronicle_id)
        ordered = sorted(memories, key=lambda memory: memory.created_at, reverse=True)
        digest_id = f"digest-{chronicle_id}-{timestamp:%Y%m%d}"
        aliases: list[str] = []
        for memory in ordered:
            alias = memory.alias_at_write_time
            if alias and alias.strip() and alias not in aliases:
                aliases.append(alias)
        default_household = ordered[0].household_id if ordered else None
        digest = {
            "id": digest_id,
            "householdId": household_id if household_id is not None else default_household,
            "chronicleId": chronicle_id,
            "date": timestamp.strftime("%Y-%m-%d"),
            "createdAt": iso(timestamp),
            "memoryCount": len(ordered),
            "contributorAliases": aliases,
            "highlights": [
                {
                    "memoryId": memory.id,
                    "alias": memory.alias_at_write_time,
                    "text": memory.content,
                    "createdAt": iso(memory.created_at),
                }
                for memory in ordered[:3]
            ],
        }
        await self._documents.upsert_async("digests", digest)
        return digest


class MemoryChangeFeedProcessor:
    MAX_DEFERRED_ATTEMPTS = 3
    MAX_RECOVERY_BATCH = 5

    def __init__(
        self,
        embedding_client: Any,
        guardian: GuardianProcessingService,
        logger: logging.Logger | None = None,
        repository: MemoryRepository | None = None,
    ) -> None:
        self._embedding_client = embedding_client
        self._guardian = guardian
        self._logger = logger
        self._repository = repository or getattr(guardian, "repository", None)

    @staticmethod
    def _coerce_memory(document: Any) -> MemoryDocument | None:
        if isinstance(document, MemoryDocument):
            return document
        try:
            memory = MemoryDocument.from_dict(document)
        except Exception:
            return None
        return memory if memory.id and memory.id.strip() else None

    @staticmethod
    def _is_processed(memory: MemoryDocument) -> bool:
        return bool(
            memory.change_feed_processed
            and memory.guardian_status
            and memory.guardian_status.strip()
            and memory.embedding is not None
            and len(memory.embedding) == EmbeddingDimensions.SIZE
        )

    async def process_async(self, documents: Iterable[Any]) -> int:
        processed = 0
        seen: set[tuple[str, str]] = set()
        for document in documents:
            memory = self._coerce_memory(document)
            if memory is None:
                if self._logger is not None:
                    self._logger.warning("Skipping malformed memory change feed document")
                continue
            key = (memory.id, memory.chronicle_id)
            if key in seen:
                continue
            seen.add(key)
            processed += await self._process_document(memory)
        return processed

    async def _process_document(self, memory: MemoryDocument, *, recovery: bool = False) -> int:
        if self._repository is not None:
            latest = await self._repository.get_async(memory.id, memory.chronicle_id)
            if latest is None:
                return 0
            memory = latest
        if self._is_processed(memory):
            return 0
        if not recovery and memory.change_feed_attempts >= self.MAX_DEFERRED_ATTEMPTS:
            if self._logger is not None:
                self._logger.warning(
                    "Change feed retries exhausted for memory %s; skipping AI calls",
                    memory.id,
                )
            return 0
        return await self._attempt_processing(memory, recovery=recovery)

    async def _attempt_processing(self, memory: MemoryDocument, *, recovery: bool) -> int:
        try:
            await self._embed_if_needed(memory)
            await self._guardian.process_async(memory, defer_unavailable=False)
            return 1
        except (AiQuotaExceededError, InvalidOperationError) as error:
            await self._defer_unavailable(memory, error, recovery=recovery)
            return 0 if recovery else 1

    async def _embed_if_needed(self, memory: MemoryDocument) -> None:
        if memory.embedding is not None and len(memory.embedding) == EmbeddingDimensions.SIZE:
            return
        with AiCallContext.begin(memory.household_id, "embedding"):
            memory.embedding = await Curator.generate_embedding_async(
                memory.content, self._embedding_client
            )

    async def _defer_unavailable(
        self,
        memory: MemoryDocument,
        error: AiQuotaExceededError | InvalidOperationError,
        *,
        recovery: bool,
    ) -> None:
        if recovery:
            if self._logger is not None:
                self._logger.warning(
                    "Recovery attempt failed for deferred memory %s: %s",
                    memory.id,
                    error,
                )
            await self._guardian.defer_for_quota_async(
                memory,
                change_feed_attempts=memory.change_feed_attempts,
                emit_event=False,
            )
            return
        if self._logger is not None:
            self._logger.warning(
                "AI unavailable while processing change feed memory %s; deferring: %s",
                memory.id,
                error,
            )
        await self._guardian.defer_for_quota_async(
            memory,
            change_feed_attempts=memory.change_feed_attempts + 1,
            emit_event=memory.guardian_status != "quota-deferred",
        )

    async def recover_exhausted_async(self, limit: int | None = None) -> int:
        """Retry a bounded batch of exhausted deferred records without a new feed event."""
        if self._repository is None:
            return 0
        requested = self.MAX_RECOVERY_BATCH if limit is None else limit
        batch = min(max(requested, 0), self.MAX_RECOVERY_BATCH)
        if batch <= 0:
            return 0
        memories = await self._repository.list_exhausted_deferred_async(
            self.MAX_DEFERRED_ATTEMPTS, batch
        )
        recovered = 0
        for memory in memories:
            recovered += await self._process_document(memory, recovery=True)
        return recovered
