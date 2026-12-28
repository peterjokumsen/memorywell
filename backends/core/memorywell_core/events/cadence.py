"""Cadence event sweep and prompt persistence services."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from ..agents.prompter import Prompter
from ..errors import AiQuotaExceededError, InvalidOperationError
from ..json_util import read_string
from ..time_util import compact_date, iso, parse_iso, utc_now
from .domain import DomainEvent, IEventPublisher


def _parse_date(value: Any) -> datetime | None:
    return parse_iso(value if isinstance(value, str) else None)


def _non_empty_alias(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _read_alias(document: Mapping[str, Any] | None, chronicle_id: str, fallback: str) -> str:
    alias = document.get("displayAlias") if isinstance(document, Mapping) else None
    if isinstance(alias, dict):
        for candidate in (alias.get(chronicle_id), alias.get("*")):
            matched = _non_empty_alias(candidate)
            if matched is not None:
                return matched
        for value in alias.values():
            matched = _non_empty_alias(value)
            if matched is not None:
                return matched
        return fallback
    return _non_empty_alias(alias) or fallback


def _activity_at(prompt: Mapping[str, Any]) -> datetime | None:
    dates = [
        parsed
        for field in ("createdAt", "deliveredAt", "respondedAt")
        if (parsed := _parse_date(prompt.get(field))) is not None
    ]
    return max(dates) if dates else None


def _latest_prompt(
    prompts: list[dict[str, Any]], chronicle_id: str, contributor_id: str
) -> datetime | None:
    dates = [
        activity
        for prompt in prompts
        if read_string(prompt, "chronicleId") == chronicle_id
        and read_string(prompt, "contributorId") == contributor_id
        and (activity := _activity_at(prompt)) is not None
    ]
    return max(dates) if dates else None


class CadenceEventService:
    def __init__(self, documents: Any, events: IEventPublisher) -> None:
        self._documents = documents
        self._events = events

    async def emit_due_async(self, now: datetime | None = None) -> list[DomainEvent]:
        timestamp = now or utc_now()
        contributors = await self._documents.list_async("contributors")
        prompts = await self._documents.list_async("prompts")
        last_prompts = self._last_prompts(prompts)
        emitted: list[DomainEvent] = []
        for contributor in contributors:
            emitted.extend(await self._emit_for_contributor(contributor, last_prompts, timestamp))
        return emitted

    @staticmethod
    def _last_prompts(prompts: list[dict[str, Any]]) -> dict[str, datetime]:
        result: dict[str, datetime] = {}
        for prompt in prompts:
            chronicle_id = read_string(prompt, "chronicleId")
            contributor_id = read_string(prompt, "contributorId")
            activity = _activity_at(prompt)
            if chronicle_id is None or contributor_id is None or activity is None:
                continue
            key = f"{chronicle_id}|{contributor_id}"
            existing = result.get(key)
            if existing is None or activity > existing:
                result[key] = activity
        return result

    async def _emit_for_contributor(
        self,
        contributor: dict[str, Any],
        last_prompts: Mapping[str, datetime],
        timestamp: datetime,
    ) -> list[DomainEvent]:
        contributor_id = read_string(contributor, "id")
        cadences = contributor.get("promptCadence")
        if not contributor_id or not contributor_id.strip() or not isinstance(cadences, dict):
            return []
        household_id = read_string(contributor, "householdId")
        emitted: list[DomainEvent] = []
        for chronicle_id, raw_cadence in cadences.items():
            cadence = raw_cadence if isinstance(raw_cadence, str) else "none"
            last_at = last_prompts.get(f"{chronicle_id}|{contributor_id}")
            if not Prompter.is_due(cadence, last_at, timestamp):
                continue
            event = self._event_for(
                contributor,
                contributor_id,
                household_id,
                chronicle_id,
                cadence,
                timestamp,
            )
            await self._events.publish_async(event)
            emitted.append(event)
        return emitted

    @staticmethod
    def _event_for(
        contributor: Mapping[str, Any],
        contributor_id: str,
        household_id: str | None,
        chronicle_id: str,
        cadence: str,
        timestamp: datetime,
    ) -> DomainEvent:
        return DomainEvent(
            "checkin.due",
            f"chronicles/{chronicle_id}/contributors/{contributor_id}",
            {
                "chronicle_id": chronicle_id,
                "contributor_id": contributor_id,
                "household_id": household_id,
                "alias": _read_alias(contributor, chronicle_id, "Contributor"),
                "cadence": cadence,
            },
            id=f"checkin-due-{chronicle_id}-{contributor_id}-{compact_date(timestamp)}",
            time=timestamp,
        )


class CadencePromptService:
    STATUS_PENDING = "pending"
    STATUS_DELIVERED = "delivered"
    STATUS_RESPONDED = "responded"

    def __init__(
        self,
        documents: Any,
        retriever: Any,
        chat_client: Any,
        logger: logging.Logger | None = None,
    ) -> None:
        self._documents = documents
        self._retriever = retriever
        self._chat_client = chat_client
        self._logger = logger

    async def handle_async(
        self, data: Mapping[str, Any], now: datetime | None = None
    ) -> dict[str, Any] | None:
        timestamp = now or utc_now()
        chronicle_id = read_string(data, "chronicle_id") or read_string(data, "chronicleId")
        contributor_id = read_string(data, "contributor_id") or read_string(data, "contributorId")
        if (
            not chronicle_id
            or not chronicle_id.strip()
            or not contributor_id
            or not contributor_id.strip()
        ):
            return None
        prompt_id = f"prompt-{chronicle_id}-{contributor_id}-{compact_date(timestamp)}"
        existing = await self._documents.get_async("prompts", prompt_id, chronicle_id)
        if existing is not None:
            return existing
        contributor = await self._find_contributor(contributor_id)
        cadence = (
            self._read_cadence(contributor, chronicle_id) or read_string(data, "cadence") or "none"
        )
        last_prompt_at = await self._last_prompt_at(chronicle_id, contributor_id)
        if not Prompter.is_due(cadence, last_prompt_at, timestamp):
            return None
        alias = (
            self._read_alias(contributor, chronicle_id)
            or read_string(data, "alias")
            or "Contributor"
        )
        household_id = (
            read_string(contributor, "householdId")
            or read_string(data, "household_id")
            or read_string(data, "householdId")
        )
        question = await self._generate_for(
            chronicle_id,
            contributor_id,
            alias,
            household_id,
            now=timestamp,
            mode="checkin",
        )
        prompt = self._prompt_document(
            prompt_id=prompt_id,
            chronicle_id=chronicle_id,
            contributor_id=contributor_id,
            household_id=household_id,
            alias=alias,
            cadence=cadence,
            question=question,
            timestamp=timestamp,
            kind="checkin",
        )
        await self._documents.upsert_async("prompts", prompt)
        return prompt

    async def schedule_followup_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        new_memory: str,
        *,
        household_id: str | None = None,
        memory_id: str | None = None,
        parent_prompt_id: str | None = None,
        alias: str | None = None,
        persona: str = "warm-family",
        status: str = STATUS_PENDING,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        timestamp = now or utc_now()
        prompt_id = self._followup_prompt_id(
            chronicle_id, contributor_id, memory_id, new_memory, timestamp
        )
        existing = await self._documents.get_async("prompts", prompt_id, chronicle_id)
        if existing is not None:
            if (
                status == self.STATUS_DELIVERED
                and read_string(existing, "status") == self.STATUS_PENDING
            ):
                updated = dict(existing)
                updated["status"] = self.STATUS_DELIVERED
                updated["deliveredAt"] = iso(timestamp)
                updated["updatedAt"] = iso(timestamp)
                await self._documents.upsert_async("prompts", updated)
                return updated
            return existing
        contributor = await self._find_contributor(contributor_id)
        resolved_alias = (
            alias
            or self._read_alias(contributor, chronicle_id)
            or read_string(contributor, "name")
            or "Contributor"
        )
        resolved_household = household_id or read_string(contributor, "householdId")
        cadence = self._read_cadence(contributor, chronicle_id) or "none"
        question = await self._generate_for(
            chronicle_id,
            contributor_id,
            resolved_alias,
            resolved_household,
            now=timestamp,
            mode="followup",
            new_memory=new_memory,
            persona=persona,
            query=new_memory,
        )
        prompt = self._prompt_document(
            prompt_id=prompt_id,
            chronicle_id=chronicle_id,
            contributor_id=contributor_id,
            household_id=resolved_household,
            alias=resolved_alias,
            cadence=cadence,
            question=question,
            timestamp=timestamp,
            kind="followup",
            status=status,
            parent_prompt_id=parent_prompt_id,
            trigger_memory_id=memory_id,
            persona=persona,
        )
        await self._documents.upsert_async("prompts", prompt)
        return prompt

    async def latest_pending_async(
        self, chronicle_id: str, contributor_id: str
    ) -> dict[str, Any] | None:
        prompts = await self._documents.list_async(
            "prompts",
            {"chronicleId": chronicle_id, "contributorId": contributor_id},
        )
        pending = [
            prompt
            for prompt in prompts
            if read_string(prompt, "status") == self.STATUS_PENDING
            and read_string(prompt, "question")
        ]
        if not pending:
            return None
        return max(
            pending, key=lambda prompt: _activity_at(prompt) or datetime.min.replace(tzinfo=UTC)
        )

    async def latest_respondable_async(
        self, chronicle_id: str, contributor_id: str
    ) -> dict[str, Any] | None:
        prompts = await self._documents.list_async(
            "prompts",
            {"chronicleId": chronicle_id, "contributorId": contributor_id},
        )
        return self._latest_respondable(prompts)

    @classmethod
    def _latest_respondable(cls, prompts: list[dict[str, Any]]) -> dict[str, Any] | None:
        candidates = [
            prompt
            for prompt in prompts
            if read_string(prompt, "status") in {cls.STATUS_PENDING, cls.STATUS_DELIVERED}
        ]
        if not candidates:
            return None
        return max(
            candidates, key=lambda prompt: _activity_at(prompt) or datetime.min.replace(tzinfo=UTC)
        )

    async def deliver_pending_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        prompt_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        timestamp = now or utc_now()
        prompt = await self._find_prompt(chronicle_id, contributor_id, prompt_id)
        if prompt is None:
            return None
        status = read_string(prompt, "status")
        if status in {self.STATUS_DELIVERED, self.STATUS_RESPONDED}:
            return prompt
        updated = dict(prompt)
        updated["status"] = self.STATUS_DELIVERED
        updated["deliveredAt"] = iso(timestamp)
        updated["updatedAt"] = iso(timestamp)
        await self._documents.upsert_async("prompts", updated)
        return updated

    async def mark_responded_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        memory_id: str,
        prompt_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        timestamp = now or utc_now()
        prompt = await self._find_respondable_prompt(chronicle_id, contributor_id, prompt_id)
        if prompt is None:
            return None
        updated = dict(prompt)
        updated["status"] = self.STATUS_RESPONDED
        updated["respondedAt"] = iso(timestamp)
        updated["responseMemoryId"] = memory_id
        updated.setdefault("deliveredAt", iso(timestamp))
        updated["updatedAt"] = iso(timestamp)
        await self._documents.upsert_async("prompts", updated)
        return updated

    @staticmethod
    def _prompt_document(
        *,
        prompt_id: str,
        chronicle_id: str,
        contributor_id: str,
        household_id: str | None,
        alias: str,
        cadence: str,
        question: str | None,
        timestamp: datetime,
        kind: str,
        status: str = "pending",
        parent_prompt_id: str | None = None,
        trigger_memory_id: str | None = None,
        persona: str | None = None,
    ) -> dict[str, Any]:
        prompt: dict[str, Any] = {
            "id": prompt_id,
            "householdId": household_id,
            "chronicleId": chronicle_id,
            "contributorId": contributor_id,
            "alias": alias,
            "cadence": cadence,
            "kind": kind,
            "question": question,
            "status": status,
            "createdAt": iso(timestamp),
            "updatedAt": iso(timestamp),
        }
        if parent_prompt_id is not None:
            prompt["parentPromptId"] = parent_prompt_id
        if trigger_memory_id is not None:
            prompt["triggerMemoryId"] = trigger_memory_id
        if persona is not None:
            prompt["persona"] = persona
        return prompt

    @staticmethod
    def _followup_prompt_id(
        chronicle_id: str,
        contributor_id: str,
        memory_id: str | None,
        new_memory: str,
        timestamp: datetime,
    ) -> str:
        from ..persistence.uuid5 import Uuid5

        key = (
            memory_id
            if memory_id and memory_id.strip()
            else (f"{chronicle_id}|{contributor_id}|{new_memory}|{compact_date(timestamp)}")
        )
        suffix = str(Uuid5.create(f"followup|{key}"))
        return f"followup-{chronicle_id}-{contributor_id}-{suffix}"

    async def _find_prompt(
        self, chronicle_id: str, contributor_id: str, prompt_id: str | None
    ) -> dict[str, Any] | None:
        if prompt_id and prompt_id.strip():
            prompt = await self._documents.get_async("prompts", prompt_id, chronicle_id)
            if prompt is not None and read_string(prompt, "contributorId") == contributor_id:
                return prompt
            return None
        pending = await self.latest_pending_async(chronicle_id, contributor_id)
        return pending

    async def _find_respondable_prompt(
        self, chronicle_id: str, contributor_id: str, prompt_id: str | None
    ) -> dict[str, Any] | None:
        if prompt_id and prompt_id.strip():
            return await self._find_prompt(chronicle_id, contributor_id, prompt_id)
        return await self.latest_respondable_async(chronicle_id, contributor_id)

    async def _find_contributor(self, contributor_id: str) -> dict[str, Any] | None:
        contributor = await self._documents.get_async("contributors", contributor_id, None)
        if contributor is not None:
            return contributor
        matches = await self._documents.list_async("contributors")
        for candidate in matches:
            if (
                read_string(candidate, "id") == contributor_id
                or read_string(candidate, "userId") == contributor_id
            ):
                return candidate
        return None

    @staticmethod
    def _read_cadence(contributor: Mapping[str, Any] | None, chronicle_id: str) -> str | None:
        cadence = contributor.get("promptCadence") if isinstance(contributor, Mapping) else None
        if isinstance(cadence, dict):
            value = cadence.get(chronicle_id)
            return value if isinstance(value, str) else None
        return cadence if isinstance(cadence, str) else None

    @staticmethod
    def _read_alias(contributor: Mapping[str, Any] | None, chronicle_id: str) -> str | None:
        alias = contributor.get("displayAlias") if isinstance(contributor, Mapping) else None
        if isinstance(alias, dict):
            exact = alias.get(chronicle_id)
            if isinstance(exact, str):
                return exact
            wildcard = alias.get("*")
            if isinstance(wildcard, str):
                return wildcard
            for value in alias.values():
                if isinstance(value, str):
                    return value
            return None
        return alias if isinstance(alias, str) else None

    async def _last_prompt_at(self, chronicle_id: str, contributor_id: str) -> datetime | None:
        prompts = await self._documents.list_async(
            "prompts",
            {"chronicleId": chronicle_id, "contributorId": contributor_id},
        )
        return _latest_prompt(prompts, chronicle_id, contributor_id)

    async def _generate_for(
        self,
        chronicle_id: str,
        contributor_id: str,
        alias: str,
        household_id: str | None,
        *,
        now: datetime,
        mode: str,
        new_memory: str | None = None,
        persona: str = "warm-family",
        query: str | None = None,
    ) -> str | None:
        _ = now
        context_household = household_id or chronicle_id
        memories = await self._retrieve_memories(
            chronicle_id,
            contributor_id,
            household_id,
            context_household,
            query=query,
        )
        return await self._generate_question(
            chronicle_id,
            contributor_id,
            alias,
            memories,
            household_id,
            context_household,
            mode=mode,
            new_memory=new_memory,
            persona=persona,
        )

    async def _retrieve_memories(
        self,
        chronicle_id: str,
        contributor_id: str,
        household_id: str | None,
        context_household: str,
        *,
        query: str | None = None,
    ) -> list[str]:
        from ..agents.context import AiCallContext

        try:
            with AiCallContext.begin(context_household, "rag"):
                return list(
                    await self._retriever.retrieve_async(
                        chronicle_id,
                        contributor_id,
                        query or "Ask a warm check-in question about a family memory",
                        5,
                        household_id,
                    )
                )
        except (AiQuotaExceededError, InvalidOperationError) as error:
            if self._logger is not None:
                self._logger.warning(
                    "RAG retrieval unavailable for %s/%s; continuing without memories: %s",
                    chronicle_id,
                    contributor_id,
                    error,
                )
            return []

    async def _generate_question(
        self,
        chronicle_id: str,
        contributor_id: str,
        alias: str,
        memories: list[str],
        household_id: str | None,
        context_household: str,
        *,
        mode: str = "checkin",
        new_memory: str | None = None,
        persona: str = "warm-family",
    ) -> str | None:
        from ..agents.context import AiCallContext
        from ..agents.prompter import PromptContext

        try:
            with AiCallContext.begin(context_household, "prompter"):
                return await Prompter.generate_question_async(
                    PromptContext(
                        chronicle_id,
                        contributor_id,
                        alias,
                        persona=persona,
                        memories=tuple(memories),
                        mode=mode,
                        new_memory=new_memory,
                        household_id=household_id,
                    ),
                    self._chat_client,
                )
        except (InvalidOperationError, AiQuotaExceededError) as error:
            if self._logger is not None:
                self._logger.warning(
                    "Prompt model unavailable for %s/%s; persisting prompt without question: %s",
                    chronicle_id,
                    contributor_id,
                    error,
                )
            return None
