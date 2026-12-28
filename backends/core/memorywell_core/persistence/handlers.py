"""Event Grid / Storage Queue message handlers."""

from __future__ import annotations

import json
import logging
from typing import Any

from ..agents.context import AiCallContext
from ..agents.curator import Curator
from ..errors import AiQuotaExceededError, InvalidOperationError
from ..json_util import parse_object
from ..time_util import iso, utc_now
from .documents import IDocumentStore, mutate_document_async
from .memory import MemoryDocument
from .processing import GuardianProcessingService, ReviewFlagDocuments
from .uuid5 import Uuid5


class MemoryMessageLoader:
    @staticmethod
    async def load_async(
        repository: Any,
        root: Any,
        message_name: str,
        logger: logging.Logger | None = None,
    ) -> MemoryDocument | None:
        memory_id = None
        chronicle_id = None
        if isinstance(root, dict):
            for key in ("memory_id", "memoryId"):
                value = root.get(key)
                if isinstance(value, str):
                    memory_id = value
                    break
            for key in ("chronicle_id", "chronicleId"):
                value = root.get(key)
                if isinstance(value, str):
                    chronicle_id = value
                    break
        if not isinstance(memory_id, str) or not memory_id.strip():
            raise InvalidOperationError(f"{message_name} message is missing memory_id.")
        memory = await repository.get_async(memory_id, chronicle_id)
        if memory is None and logger is not None:
            logger.warning("%s message references unknown memory %s", message_name, memory_id)
        return memory


class GuardianMessageHandler:
    def __init__(
        self,
        repository: Any,
        guardian: GuardianProcessingService,
        logger: logging.Logger | None = None,
    ) -> None:
        self._repository = repository
        self._guardian = guardian
        self._logger = logger

    async def handle_async(self, body: str) -> None:
        if not body or not body.strip():
            raise InvalidOperationError("Guardian message body is empty.")
        root = json.loads(body)
        memory_id = _first_string(root, "memory_id", "memoryId", "id")
        chronicle_id = _first_string(root, "chronicle_id", "chronicleId")
        if not memory_id or not memory_id.strip():
            raise InvalidOperationError("Guardian message is missing memory_id.")
        memory = await self._repository.get_async(memory_id, chronicle_id)
        if memory is None:
            if self._logger is not None:
                self._logger.warning("Guardian message references unknown memory %s", memory_id)
            return
        if (
            memory.change_feed_processed
            and memory.guardian_status
            and memory.guardian_status.strip()
        ):
            if self._logger is not None:
                self._logger.info(
                    "Guardian message skipped for already processed memory %s",
                    memory_id,
                )
            return
        try:
            await self._guardian.process_async(memory)
        except (AiQuotaExceededError, InvalidOperationError) as error:
            if self._logger is not None:
                self._logger.warning(
                    "AI unavailable for guardian message %s; deferring: %s",
                    memory_id,
                    error,
                )
            await self._guardian.defer_for_quota_async(memory)


def _first_string(root: Any, *keys: str) -> str | None:
    if not isinstance(root, dict):
        return None
    for key in keys:
        value = root.get(key)
        if isinstance(value, str):
            return value
    return None


class MemoryDigestHandler:
    def __init__(
        self,
        repository: Any,
        digest_service: Any,
        logger: logging.Logger | None = None,
    ) -> None:
        self._repository = repository
        self._digest_service = digest_service
        self._logger = logger

    async def handle_async(self, body: str) -> None:
        if not body or not body.strip():
            raise InvalidOperationError("Digest message body is empty.")
        root = json.loads(body)
        chronicle_id = _first_string(root, "chronicle_id", "chronicleId")
        household_id = _first_string(root, "household_id", "householdId")
        memory_id = _first_string(root, "memory_id", "memoryId")
        if (not chronicle_id or not chronicle_id.strip()) and memory_id and memory_id.strip():
            memory = await self._repository.get_async(memory_id, None)
            if memory is not None:
                chronicle_id = memory.chronicle_id
                household_id = household_id or memory.household_id
        if not chronicle_id or not chronicle_id.strip():
            if self._logger is not None:
                self._logger.warning("Digest message did not contain a chronicle id")
            return
        await self._digest_service.generate_async(chronicle_id, household_id, None)


class MemoryWriterHandler:
    def __init__(
        self,
        repository: Any,
        embedding_client: Any,
        logger: logging.Logger | None = None,
        cadence_prompts: Any | None = None,
    ) -> None:
        self._repository = repository
        self._embedding_client = embedding_client
        self._logger = logger
        self._cadence_prompts = cadence_prompts

    async def handle_async(self, body: str) -> None:
        payload = parse_object(body, "Memory writer")
        memory = await MemoryMessageLoader.load_async(
            self._repository, payload, "Memory writer", self._logger
        )
        if memory is None:
            return
        await self._ensure_embedding(memory)
        await self._schedule_followup(memory)

    async def _ensure_embedding(self, memory: MemoryDocument) -> None:
        if memory.embedding is not None and len(memory.embedding) == 1536:
            return
        try:
            with AiCallContext.begin(memory.household_id, "embedding"):
                memory.embedding = await Curator.generate_embedding_async(
                    memory.content, self._embedding_client
                )
        except (AiQuotaExceededError, InvalidOperationError) as error:
            if self._logger is not None:
                self._logger.warning(
                    "AI unavailable while embedding memory %s; keeping memory without "
                    "embedding: %s",
                    memory.id,
                    error,
                )
            return
        memory.updated_at = utc_now()
        await self._repository.update_fields_async(
            memory.id,
            memory.chronicle_id,
            {
                "embedding": list(memory.embedding),
                "updatedAt": iso(memory.updated_at),
            },
        )

    async def _schedule_followup(self, memory: MemoryDocument) -> None:
        if self._cadence_prompts is None:
            return
        if not memory.chronicle_id.strip() or not memory.contributor_id.strip():
            return
        await self._cadence_prompts.schedule_followup_async(
            memory.chronicle_id,
            memory.contributor_id,
            memory.content,
            household_id=memory.household_id,
            memory_id=memory.id,
            parent_prompt_id=memory.prompt_id,
            alias=memory.alias_at_write_time or None,
        )


class OwnerReviewMessageHandler:
    def __init__(self, documents: IDocumentStore, logger: logging.Logger | None = None) -> None:
        self._documents = documents
        self._logger = logger

    async def handle_async(self, body: str) -> None:
        root = parse_object(body, "Owner review")
        if isinstance(root, dict):
            event_id = _first_string(root, "event_id", "id", "flag_id")
            await ReviewFlagDocuments.upsert_async(self._documents, root, event_id)
        if self._logger is not None:
            self._logger.info("Owner review flag processed")


class AliasRequestedMessageHandler:
    def __init__(
        self,
        repository: Any,
        guardian: GuardianProcessingService,
        logger: logging.Logger | None = None,
    ) -> None:
        self._repository = repository
        self._guardian = guardian
        self._logger = logger

    async def handle_async(self, body: str) -> None:
        root = parse_object(body, "Alias requested")
        memory = await MemoryMessageLoader.load_async(
            self._repository, root, "Alias requested", self._logger
        )
        if memory is None:
            return
        requested_alias = (
            (_first_string(root, "requested_alias", "requestedAlias"))
            if isinstance(root, dict)
            else None
        )
        if (
            memory.change_feed_processed
            and memory.guardian_status
            and memory.guardian_status.strip()
            and (
                requested_alias is None
                or not requested_alias.strip()
                or memory.requested_alias == requested_alias
            )
        ):
            if self._logger is not None:
                self._logger.info(
                    "Alias requested message skipped for already processed memory %s",
                    memory.id,
                )
            return
        if requested_alias is not None and requested_alias.strip():
            memory.alias_change_requested = True
            memory.requested_alias = requested_alias
        await self._guardian.process_async(memory)


class AliasUpdatedMessageHandler:
    def __init__(self, documents: IDocumentStore, logger: logging.Logger | None = None) -> None:
        self._documents = documents
        self._logger = logger

    async def handle_async(self, body: str) -> None:
        root = parse_object(body, "Alias updated")
        contributor_id = _first_string(root, "contributor_id", "contributorId")
        chronicle_id = _first_string(root, "chronicle_id", "chronicleId")
        display_alias = _first_string(root, "display_alias", "displayAlias")
        if (
            not contributor_id
            or not contributor_id.strip()
            or not chronicle_id
            or not chronicle_id.strip()
            or not display_alias
            or not display_alias.strip()
        ):
            raise InvalidOperationError(
                "Alias updated message is missing contributor_id, chronicle_id, or display_alias."
            )
        household_id = _first_string(root, "household_id", "householdId")
        previous_alias = _first_string(root, "previous_alias", "previousAlias")
        await self._update_contributor(contributor_id, chronicle_id, display_alias, household_id)
        await self._record_history(
            contributor_id,
            chronicle_id,
            household_id,
            previous_alias,
            display_alias,
        )
        if self._logger is not None:
            self._logger.info("Alias update processed for contributor %s", contributor_id)

    async def _update_contributor(
        self,
        contributor_id: str,
        chronicle_id: str,
        display_alias: str,
        household_id: str | None,
    ) -> None:
        def apply_alias(document: dict[str, Any]) -> dict[str, Any]:
            aliases = document.get("displayAlias")
            if not isinstance(aliases, dict):
                aliases = {}
            aliases[chronicle_id] = display_alias
            document["displayAlias"] = aliases
            return document

        await mutate_document_async(
            self._documents,
            "contributors",
            contributor_id,
            household_id,
            apply_alias,
        )

    async def _record_history(
        self,
        contributor_id: str,
        chronicle_id: str,
        household_id: str | None,
        previous_alias: str | None,
        display_alias: str,
    ) -> None:
        history_id = str(
            Uuid5.create(f"alias-history|{contributor_id}|{chronicle_id}|{display_alias}")
        )
        existing = await self._documents.get_async("aliasHistory", history_id, chronicle_id)
        if existing is not None:
            return
        await self._documents.upsert_async(
            "aliasHistory",
            {
                "id": history_id,
                "householdId": household_id,
                "chronicleId": chronicle_id,
                "contributorId": contributor_id,
                "previousAlias": previous_alias,
                "newAlias": display_alias,
                "sourceFlagId": None,
                "changedAt": iso(utc_now()),
            },
        )
