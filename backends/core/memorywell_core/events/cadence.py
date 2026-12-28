"""Cadence event sweep and prompt persistence services."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from ..agents.prompter import Prompter
from ..errors import AiQuotaExceededError, InvalidOperationError
from ..json_util import read_string
from ..time_util import compact_date, iso, parse_iso, utc_now
from .domain import DomainEvent, IEventPublisher


async def _create_prompt_async(documents: Any, prompt: dict[str, Any]) -> bool:
    from ..persistence import create_document_async

    return await create_document_async(documents, "prompts", prompt)


async def _mutate_prompt_async(
    documents: Any,
    prompt_id: str,
    chronicle_id: str,
    mutator: Any,
) -> dict[str, Any] | None:
    from ..persistence import mutate_document_async

    return await mutate_document_async(documents, "prompts", prompt_id, chronicle_id, mutator)


@dataclass(frozen=True)
class PromptResponseClaim:
    outcome: str
    prompt: dict[str, Any] | None = None
    claim_id: str | None = None
    previous_status: str | None = None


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
    STATUS_RESPONDING = "responding"
    STATUS_RESPONDED = "responded"
    CLAIM_TIMEOUT = timedelta(minutes=5)
    CLAIM_FIELDS = (
        "responseClaimId",
        "responseClaimRequestKey",
        "responseClaimedAt",
        "responseClaimPreviousStatus",
    )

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
            return await self._reconcile_followup_async(
                existing,
                chronicle_id,
                contributor_id,
                prompt_id,
                parent_prompt_id,
                status,
                timestamp,
            )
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
        if await _create_prompt_async(self._documents, prompt):
            return prompt
        existing = await self._documents.get_async("prompts", prompt_id, chronicle_id)
        if existing is None:
            return prompt
        return await self._reconcile_followup_async(
            existing,
            chronicle_id,
            contributor_id,
            prompt_id,
            parent_prompt_id,
            status,
            timestamp,
        )

    def _followup_needs_reconcile(
        self,
        existing: dict[str, Any],
        requested_status: str,
        requested_parent: str | None,
    ) -> bool:
        needs_status = (
            requested_status == self.STATUS_DELIVERED
            and read_string(existing, "status") == self.STATUS_PENDING
        )
        needs_parent = requested_parent is not None and not read_string(existing, "parentPromptId")
        return needs_status or needs_parent

    def _apply_followup_updates(
        self,
        prompt: dict[str, Any],
        requested_status: str,
        requested_parent: str | None,
        timestamp: datetime,
    ) -> bool:
        changed = False
        if (
            requested_status == self.STATUS_DELIVERED
            and read_string(prompt, "status") == self.STATUS_PENDING
        ):
            prompt["status"] = self.STATUS_DELIVERED
            prompt["deliveredAt"] = iso(timestamp)
            changed = True
        if requested_parent is not None and not read_string(prompt, "parentPromptId"):
            prompt["parentPromptId"] = requested_parent
            changed = True
        if changed:
            prompt["updatedAt"] = iso(timestamp)
        return changed

    def _reconcile_followup_document(
        self,
        prompt: dict[str, Any],
        contributor_id: str,
        requested_status: str,
        requested_parent: str | None,
        timestamp: datetime,
    ) -> dict[str, Any] | None:
        if read_string(prompt, "contributorId") != contributor_id:
            return None
        if not self._apply_followup_updates(prompt, requested_status, requested_parent, timestamp):
            return None
        return prompt

    async def _reconcile_followup_async(
        self,
        existing: dict[str, Any],
        chronicle_id: str,
        contributor_id: str,
        prompt_id: str,
        parent_prompt_id: str | None,
        requested_status: str,
        timestamp: datetime,
    ) -> dict[str, Any]:
        requested_parent = (
            parent_prompt_id.strip()
            if parent_prompt_id is not None and parent_prompt_id.strip()
            else None
        )
        if not self._followup_needs_reconcile(existing, requested_status, requested_parent):
            return existing

        def reconcile(prompt: dict[str, Any]) -> dict[str, Any] | None:
            return self._reconcile_followup_document(
                prompt,
                contributor_id,
                requested_status,
                requested_parent,
                timestamp,
            )

        updated = await _mutate_prompt_async(self._documents, prompt_id, chronicle_id, reconcile)
        return updated if updated is not None else existing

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
        resolved_id = read_string(prompt, "id")
        if resolved_id is None or not resolved_id.strip():
            return prompt
        outcome: list[dict[str, Any] | None] = []

        def deliver(candidate: dict[str, Any]) -> dict[str, Any] | None:
            if read_string(candidate, "contributorId") != contributor_id:
                outcome.append(None)
                return None
            status = read_string(candidate, "status")
            if status in {
                self.STATUS_DELIVERED,
                self.STATUS_RESPONDING,
                self.STATUS_RESPONDED,
            }:
                outcome.append(dict(candidate))
                return None
            if status != self.STATUS_PENDING:
                outcome.append(None)
                return None
            candidate["status"] = self.STATUS_DELIVERED
            candidate["deliveredAt"] = iso(timestamp)
            candidate["updatedAt"] = iso(timestamp)
            outcome.append(dict(candidate))
            return candidate

        await _mutate_prompt_async(self._documents, resolved_id, chronicle_id, deliver)
        return outcome[-1] if outcome and outcome[-1] is not None else None

    @staticmethod
    def response_request_key(
        chronicle_id: str,
        contributor_id: str,
        prompt_id: str,
        message: str,
    ) -> str:
        from ..persistence.uuid5 import Uuid5

        return str(
            Uuid5.create(f"prompt-response|{chronicle_id}|{contributor_id}|{prompt_id}|{message}")
        )

    async def get_prompt_async(
        self, chronicle_id: str, contributor_id: str, prompt_id: str
    ) -> dict[str, Any] | None:
        prompt = await self._documents.get_async("prompts", prompt_id, chronicle_id)
        if prompt is None:
            return None
        if read_string(prompt, "contributorId") != contributor_id:
            return None
        if read_string(prompt, "chronicleId") != chronicle_id:
            return None
        return prompt

    def _claim_outcome(
        self,
        prompt: dict[str, Any],
        contributor_id: str,
        request_key: str,
        claim_id: str,
        timestamp: datetime,
    ) -> PromptResponseClaim:
        if read_string(prompt, "contributorId") != contributor_id:
            return PromptResponseClaim("not_found")
        status = read_string(prompt, "status")
        if status == self.STATUS_RESPONDED:
            outcome = (
                "idempotent"
                if read_string(prompt, "responseRequestKey") == request_key
                else "conflict"
            )
            return PromptResponseClaim(outcome, dict(prompt))
        previous = self._claimable_previous_status(prompt, status, timestamp)
        if previous is None:
            outcome = "busy" if status == self.STATUS_RESPONDING else "conflict"
            return PromptResponseClaim(outcome, dict(prompt))
        self._mark_claiming(prompt, previous, request_key, claim_id, timestamp)
        return PromptResponseClaim("claimed", dict(prompt), claim_id, previous)

    def _claimable_previous_status(
        self, prompt: dict[str, Any], status: str | None, timestamp: datetime
    ) -> str | None:
        if status in {self.STATUS_PENDING, self.STATUS_DELIVERED}:
            return status
        if status != self.STATUS_RESPONDING:
            return None
        claimed_at = _parse_date(prompt.get("responseClaimedAt"))
        if claimed_at is not None and timestamp - claimed_at < self.CLAIM_TIMEOUT:
            return None
        return read_string(prompt, "responseClaimPreviousStatus") or self.STATUS_DELIVERED

    def _mark_claiming(
        self,
        prompt: dict[str, Any],
        previous_status: str,
        request_key: str,
        claim_id: str,
        timestamp: datetime,
    ) -> None:
        prompt["status"] = self.STATUS_RESPONDING
        prompt["responseClaimId"] = claim_id
        prompt["responseClaimRequestKey"] = request_key
        prompt["responseClaimedAt"] = iso(timestamp)
        prompt["responseClaimPreviousStatus"] = previous_status
        prompt["updatedAt"] = iso(timestamp)

    async def claim_response_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        prompt_id: str,
        request_key: str,
        now: datetime | None = None,
    ) -> PromptResponseClaim:
        timestamp = now or utc_now()
        claim_id = str(uuid.uuid4())
        outcome: list[PromptResponseClaim] = []

        def claim(prompt: dict[str, Any]) -> dict[str, Any] | None:
            result = self._claim_outcome(prompt, contributor_id, request_key, claim_id, timestamp)
            outcome.append(result)
            return prompt if result.outcome == "claimed" else None

        await _mutate_prompt_async(self._documents, prompt_id, chronicle_id, claim)
        return outcome[-1] if outcome else PromptResponseClaim("not_found")

    async def finalize_response_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        prompt_id: str,
        claim_id: str,
        memory_id: str,
        request_key: str,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        timestamp = now or utc_now()
        outcome: list[dict[str, Any] | None] = []

        def finalize(prompt: dict[str, Any]) -> dict[str, Any] | None:
            if (
                read_string(prompt, "status") != self.STATUS_RESPONDING
                or read_string(prompt, "responseClaimId") != claim_id
                or read_string(prompt, "contributorId") != contributor_id
            ):
                outcome.append(None)
                return None
            prompt["status"] = self.STATUS_RESPONDED
            prompt["respondedAt"] = iso(timestamp)
            prompt["responseMemoryId"] = memory_id
            prompt["responseRequestKey"] = request_key
            prompt.setdefault("deliveredAt", iso(timestamp))
            prompt["updatedAt"] = iso(timestamp)
            for field in self.CLAIM_FIELDS:
                prompt.pop(field, None)
            outcome.append(dict(prompt))
            return prompt

        await _mutate_prompt_async(self._documents, prompt_id, chronicle_id, finalize)
        return outcome[-1] if outcome else None

    async def release_response_claim_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        prompt_id: str,
        claim_id: str,
        now: datetime | None = None,
    ) -> bool:
        timestamp = now or utc_now()
        outcome: list[bool] = []

        def release(prompt: dict[str, Any]) -> dict[str, Any] | None:
            if (
                read_string(prompt, "status") != self.STATUS_RESPONDING
                or read_string(prompt, "responseClaimId") != claim_id
                or read_string(prompt, "contributorId") != contributor_id
            ):
                outcome.append(False)
                return None
            prompt["status"] = (
                read_string(prompt, "responseClaimPreviousStatus") or self.STATUS_DELIVERED
            )
            prompt["updatedAt"] = iso(timestamp)
            for field in self.CLAIM_FIELDS:
                prompt.pop(field, None)
            outcome.append(True)
            return prompt

        await _mutate_prompt_async(self._documents, prompt_id, chronicle_id, release)
        return outcome[-1] if outcome else False

    async def find_followup_for_memory_async(
        self, chronicle_id: str, contributor_id: str, memory_id: str
    ) -> dict[str, Any] | None:
        prompts = await self._documents.list_async(
            "prompts",
            {"chronicleId": chronicle_id, "contributorId": contributor_id},
        )
        matches = [
            prompt for prompt in prompts if read_string(prompt, "triggerMemoryId") == memory_id
        ]
        if not matches:
            return None
        return max(
            matches,
            key=lambda prompt: _activity_at(prompt) or datetime.min.replace(tzinfo=UTC),
        )

    async def _resolve_responded_prompt_id(
        self, chronicle_id: str, contributor_id: str, prompt_id: str | None
    ) -> str | None:
        candidate = prompt_id
        if candidate is None or not candidate.strip():
            latest = await self.latest_respondable_async(chronicle_id, contributor_id)
            candidate = read_string(latest, "id") if latest is not None else None
        if candidate is None or not candidate.strip():
            return None
        return candidate

    def _mark_responded_fields(
        self,
        prompt: dict[str, Any],
        contributor_id: str,
        memory_id: str,
        timestamp: datetime,
    ) -> tuple[dict[str, Any] | None, bool]:
        if read_string(prompt, "contributorId") != contributor_id:
            return None, False
        status = read_string(prompt, "status")
        if status == self.STATUS_RESPONDED:
            same = read_string(prompt, "responseMemoryId") == memory_id
            return (dict(prompt), False) if same else (None, False)
        if status not in {self.STATUS_PENDING, self.STATUS_DELIVERED}:
            return None, False
        prompt["status"] = self.STATUS_RESPONDED
        prompt["respondedAt"] = iso(timestamp)
        prompt["responseMemoryId"] = memory_id
        prompt.setdefault("deliveredAt", iso(timestamp))
        prompt["updatedAt"] = iso(timestamp)
        return dict(prompt), True

    async def mark_responded_async(
        self,
        chronicle_id: str,
        contributor_id: str,
        memory_id: str,
        prompt_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        timestamp = now or utc_now()
        resolved_id = await self._resolve_responded_prompt_id(
            chronicle_id, contributor_id, prompt_id
        )
        if resolved_id is None:
            return None
        outcome: list[dict[str, Any] | None] = []

        def mark(prompt: dict[str, Any]) -> dict[str, Any] | None:
            result, changed = self._mark_responded_fields(
                prompt, contributor_id, memory_id, timestamp
            )
            outcome.append(result)
            return prompt if changed else None

        await _mutate_prompt_async(self._documents, resolved_id, chronicle_id, mark)
        return outcome[-1] if outcome else None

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
