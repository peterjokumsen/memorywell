"""Authenticated Prompter chat and prompt delivery endpoints."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from memorywell_core.persistence import MemoryWriteRequest
from memorywell_core.security import AuthenticatedPrincipal, MemoryWellRole

from .authorization import BffAuthorizationService
from .models import BffResult, is_deleted, read_string

_CHAT_REQUIRED_MESSAGE = "chronicleId, contributorId, and message are required"
_PENDING_QUERY_MESSAGE = "chronicleId and contributorId are required"
_MAX_MESSAGE_LENGTH = 8000
_ALLOWED_ROLES = {MemoryWellRole.OWNER, MemoryWellRole.FULL_CONTRIBUTOR}


@dataclass(frozen=True)
class _ChatContext:
    chronicle_id: str
    contributor_id: str
    household_id: str
    alias: str
    persona: str


def _json_error(status: int, detail: str, *, code: str | None = None) -> BffResult:
    payload: dict[str, Any] = {"detail": detail}
    if code is not None:
        payload["code"] = code
    return BffResult.json_result(status, json.dumps(payload, separators=(",", ":")))


def _read_optional_alias(body: Mapping[str, Any], camel: str, snake: str) -> str | None:
    value = body.get(camel)
    if value is None:
        value = body.get(snake)
    return value if isinstance(value, str) else None


def _parse_chat_body(raw_body: str | None) -> tuple[dict[str, Any] | None, BffResult | None]:
    try:
        body = json.loads(raw_body) if raw_body and raw_body.strip() else None
    except json.JSONDecodeError:
        return None, _json_error(400, "Invalid request body")
    if not isinstance(body, dict):
        return None, _json_error(422, _CHAT_REQUIRED_MESSAGE)
    chronicle_id = _read_optional_alias(body, "chronicleId", "chronicle_id")
    contributor_id = _read_optional_alias(body, "contributorId", "contributor_id")
    message = body.get("message")
    persona = body.get("persona")
    if (
        not chronicle_id
        or not chronicle_id.strip()
        or not contributor_id
        or not contributor_id.strip()
        or not isinstance(message, str)
        or not message.strip()
    ):
        return None, _json_error(422, _CHAT_REQUIRED_MESSAGE)
    if len(message) > _MAX_MESSAGE_LENGTH:
        return None, _json_error(422, "message is too long")
    if persona is not None and (not isinstance(persona, str) or not persona.strip()):
        return None, _json_error(422, "persona must be a non-empty string")
    return (
        {
            "chronicle_id": chronicle_id.strip(),
            "contributor_id": contributor_id.strip(),
            "message": message.strip(),
            "persona": persona.strip() if isinstance(persona, str) else None,
        },
        None,
    )


def _non_empty_text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _mapping_alias(aliases: Mapping[str, Any], chronicle_id: str) -> str | None:
    for key in (chronicle_id, "*"):
        if matched := _non_empty_text(aliases.get(key)):
            return matched
    return next(
        (matched for value in aliases.values() if (matched := _non_empty_text(value))),
        None,
    )


def _display_alias(contributor: Mapping[str, Any], chronicle_id: str) -> str | None:
    value = contributor.get("displayAlias")
    if isinstance(value, str):
        return _non_empty_text(value)
    if isinstance(value, Mapping):
        return _mapping_alias(value, chronicle_id)
    return _non_empty_text(read_string(contributor, "name"))


def _matches_membership(requested: str, membership: Any) -> bool:
    return requested in {membership.contributor_id, membership.user_id} or (
        requested.lower() == membership.contributor_id.lower()
    )


class BffPromptChatService:
    def __init__(
        self,
        authorization: BffAuthorizationService,
        store: Any,
        cadence_prompts: Any,
        memory_writer: Any | None,
    ) -> None:
        self._authorization = authorization
        self._store = store
        self._cadence_prompts = cadence_prompts
        self._memory_writer = memory_writer

    async def chat_async(
        self, principal: AuthenticatedPrincipal | None, raw_body: str | None
    ) -> BffResult:
        if principal is None:
            return _json_error(401, "Unauthorized")
        if not self._store.is_configured:
            return _json_error(503, "Cosmos not configured")
        if self._memory_writer is None:
            return _json_error(503, "Memory writer not configured")
        parsed, error = _parse_chat_body(raw_body)
        if error is not None or parsed is None:
            return error or _json_error(400, "Invalid request body")
        context = await self._resolve_context(
            principal,
            parsed["chronicle_id"],
            parsed["contributor_id"],
            parsed["persona"],
        )
        if isinstance(context, BffResult):
            return context
        active = await self._cadence_prompts.latest_pending_async(
            context.chronicle_id, context.contributor_id
        )
        saved = await self._memory_writer.process_async(
            self._memory_request(context, parsed["message"], active)
        )
        if active is not None:
            await self._cadence_prompts.mark_responded_async(
                context.chronicle_id,
                context.contributor_id,
                saved.id,
                prompt_id=read_string(active, "id"),
            )
        followup = await self._cadence_prompts.schedule_followup_async(
            context.chronicle_id,
            context.contributor_id,
            parsed["message"],
            household_id=context.household_id,
            memory_id=saved.id,
            parent_prompt_id=read_string(active, "id") if active else None,
            alias=context.alias,
            persona=context.persona,
            status="delivered",
        )
        reply = read_string(followup, "question") or _fallback_reply()
        return BffResult.json_result(
            200,
            json.dumps(
                {"reply": reply, "savedMemoryId": saved.id},
                separators=(",", ":"),
            ),
        )

    async def pending_async(
        self,
        principal: AuthenticatedPrincipal | None,
        query: Mapping[str, str],
    ) -> BffResult:
        if principal is None:
            return _json_error(401, "Unauthorized")
        if not self._store.is_configured:
            return _json_error(503, "Cosmos not configured")
        chronicle_id = (query.get("chronicleId") or query.get("chronicle_id") or "").strip()
        contributor_id = (query.get("contributorId") or query.get("contributor_id") or "").strip()
        if not chronicle_id or not contributor_id:
            return _json_error(400, _PENDING_QUERY_MESSAGE)
        context = await self._resolve_context(principal, chronicle_id, contributor_id, None)
        if isinstance(context, BffResult):
            return context
        prompt = await self._cadence_prompts.deliver_pending_async(
            context.chronicle_id, context.contributor_id
        )
        return BffResult.json_result(
            200,
            json.dumps({"prompt": prompt}, separators=(",", ":")),
        )

    async def _resolve_context(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        contributor_id: str,
        persona_override: str | None,
    ) -> _ChatContext | BffResult:
        chronicle = await self._store.find_async("chronicles", chronicle_id, None)
        if chronicle is None or is_deleted(chronicle):
            return _json_error(403, "Forbidden")
        household_id = read_string(chronicle, "householdId")
        if not household_id or not household_id.strip():
            return _json_error(403, "Forbidden")
        memberships = await self._authorization.resolve_memberships_async(principal)
        membership = next((item for item in memberships if item.household_id == household_id), None)
        if membership is None or membership.role not in _ALLOWED_ROLES:
            return _json_error(403, "Forbidden")
        if not _matches_membership(contributor_id, membership):
            return _json_error(403, "Forbidden")
        contributor = (
            await self._store.find_async("contributors", membership.contributor_id, household_id)
            or {}
        )
        alias = (
            _display_alias(contributor, chronicle_id)
            or principal.user_details.strip()
            or principal.user_id
        )
        persona = persona_override or read_string(contributor, "persona") or "warm-family"
        return _ChatContext(
            chronicle_id=chronicle_id,
            contributor_id=membership.contributor_id,
            household_id=household_id,
            alias=alias.strip(),
            persona=persona.strip(),
        )

    @staticmethod
    def _memory_request(
        context: _ChatContext, message: str, active: Mapping[str, Any] | None
    ) -> MemoryWriteRequest:
        prompt_id = read_string(active, "id") if active else None
        conversation_id = read_string(active, "conversationId") if active else None
        return MemoryWriteRequest(
            chronicle_id=context.chronicle_id,
            contributor_id=context.contributor_id,
            alias=context.alias,
            text=message,
            household_id=context.household_id,
            prompt_id=prompt_id,
            conversation_id=conversation_id or prompt_id,
        )


def _fallback_reply() -> str:
    return "Thank you for sharing that memory. What detail would you like to remember most?"
