"""Authenticated Prompter chat and prompt delivery endpoints."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from memorywell_core.persistence import MemoryWriteRequest, Uuid5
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


def _json_error(status: int, detail: str) -> BffResult:
    payload: dict[str, Any] = {"detail": detail}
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
    prompt_id, prompt_error = _read_prompt_id(body)
    if prompt_error is not None:
        return None, prompt_error
    return (
        {
            "chronicle_id": chronicle_id.strip(),
            "contributor_id": contributor_id.strip(),
            "message": message.strip(),
            "persona": persona.strip() if isinstance(persona, str) else None,
            "prompt_id": prompt_id,
        },
        None,
    )


def _read_prompt_id(body: Mapping[str, Any]) -> tuple[str | None, BffResult | None]:
    raw = body.get("promptId")
    if raw is None:
        raw = body.get("prompt_id")
    if raw is None:
        return None, None
    if not isinstance(raw, str) or not raw.strip():
        return None, _json_error(422, "promptId must be a non-empty string")
    return raw.strip(), None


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
    matched: str | None = None
    if isinstance(value, str):
        matched = _non_empty_text(value)
    elif isinstance(value, Mapping):
        matched = _mapping_alias(value, chronicle_id)
    return matched or _non_empty_text(read_string(contributor, "name"))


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
        writer = self._memory_writer
        if writer is None:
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
        active, error = await self._resolve_active_prompt(context, parsed["prompt_id"])
        if error is not None:
            return error
        if active is not None:
            return await self._respond_to_prompt(context, parsed, active, writer)
        return await self._send_chat_without_prompt(context, parsed, writer)

    async def _resolve_active_prompt(
        self, context: _ChatContext, prompt_id: str | None
    ) -> tuple[dict[str, Any] | None, BffResult | None]:
        if prompt_id is not None:
            prompt = await self._cadence_prompts.get_prompt_async(
                context.chronicle_id, context.contributor_id, prompt_id
            )
            if prompt is None:
                return None, _json_error(403, "Forbidden")
            return prompt, None
        return (
            await self._cadence_prompts.latest_respondable_async(
                context.chronicle_id, context.contributor_id
            ),
            None,
        )

    async def _respond_to_prompt(
        self,
        context: _ChatContext,
        parsed: dict[str, Any],
        active: Mapping[str, Any],
        writer: Any,
    ) -> BffResult:
        prompt_id = read_string(active, "id")
        if prompt_id is None or not prompt_id.strip():
            return _json_error(403, "Forbidden")
        request_key = self._cadence_prompts.response_request_key(
            context.chronicle_id,
            context.contributor_id,
            prompt_id,
            parsed["message"],
        )
        claim = await self._cadence_prompts.claim_response_async(
            context.chronicle_id,
            context.contributor_id,
            prompt_id,
            request_key,
        )
        if claim.outcome == "idempotent":
            return await self._idempotent_prompt_response(context, parsed, prompt_id, claim.prompt)
        if claim.outcome != "claimed" or claim.claim_id is None:
            detail = (
                "This prompt is already being answered."
                if claim.outcome == "busy"
                else "This prompt has already been answered."
            )
            return _json_error(409, detail)
        return await self._save_prompt_response(
            context, parsed, prompt_id, claim, request_key, writer
        )

    @staticmethod
    def _response_memory_id(request_key: str) -> str:
        return str(Uuid5.create(f"prompt-response-memory|{request_key}"))

    async def _existing_response_memory_id(
        self, context: _ChatContext, memory_id: str
    ) -> str | None:
        existing = await self._store.find_async("memories", memory_id, context.chronicle_id)
        if existing is None:
            return None
        return read_string(existing, "id") or memory_id

    async def _save_prompt_response(
        self,
        context: _ChatContext,
        parsed: dict[str, Any],
        prompt_id: str,
        claim: Any,
        request_key: str,
        writer: Any,
    ) -> BffResult:
        memory_id = self._response_memory_id(request_key)
        saved_id = await self._existing_response_memory_id(context, memory_id)
        if saved_id is None:
            try:
                saved = await writer.process_async(
                    self._memory_request(
                        context, parsed["message"], claim.prompt, memory_id=memory_id
                    )
                )
            except Exception:
                await self._cadence_prompts.release_response_claim_async(
                    context.chronicle_id,
                    context.contributor_id,
                    prompt_id,
                    claim.claim_id,
                )
                raise
            saved_id = saved.id
        try:
            finalized = await self._cadence_prompts.finalize_response_async(
                context.chronicle_id,
                context.contributor_id,
                prompt_id,
                claim.claim_id,
                saved_id,
                request_key,
            )
        except Exception:
            await self._cadence_prompts.release_response_claim_async(
                context.chronicle_id,
                context.contributor_id,
                prompt_id,
                claim.claim_id,
            )
            raise
        if finalized is None:
            return _json_error(
                409,
                "This prompt changed while saving your response. Please refresh and try again.",
            )
        followup = await self._schedule_followup(
            context,
            parsed["message"],
            memory_id=saved_id,
            parent_prompt_id=prompt_id,
        )
        return _chat_response(followup, saved_id)

    async def _idempotent_prompt_response(
        self,
        context: _ChatContext,
        parsed: dict[str, Any],
        prompt_id: str,
        prompt: Mapping[str, Any] | None,
    ) -> BffResult:
        memory_id = read_string(prompt, "responseMemoryId") if prompt is not None else None
        if memory_id is None or not memory_id.strip():
            return _json_error(409, "This prompt has already been answered.")
        followup = await self._schedule_followup(
            context,
            parsed["message"],
            memory_id=memory_id,
            parent_prompt_id=prompt_id,
        )
        return _chat_response(followup, memory_id)

    async def _send_chat_without_prompt(
        self, context: _ChatContext, parsed: dict[str, Any], writer: Any
    ) -> BffResult:
        saved = await writer.process_async(self._memory_request(context, parsed["message"], None))
        followup = await self._schedule_followup(
            context, parsed["message"], memory_id=saved.id, parent_prompt_id=None
        )
        return _chat_response(followup, saved.id)

    async def _schedule_followup(
        self,
        context: _ChatContext,
        message: str,
        *,
        memory_id: str,
        parent_prompt_id: str | None,
    ) -> dict[str, Any]:
        return await self._cadence_prompts.schedule_followup_async(
            context.chronicle_id,
            context.contributor_id,
            message,
            household_id=context.household_id,
            memory_id=memory_id,
            parent_prompt_id=parent_prompt_id,
            alias=context.alias,
            persona=context.persona,
            status="delivered",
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
        authorization = self._authorization.request_scope()
        memberships = await authorization.resolve_memberships_async(principal)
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
        context: _ChatContext,
        message: str,
        active: Mapping[str, Any] | None,
        *,
        memory_id: str | None = None,
    ) -> MemoryWriteRequest:
        prompt_id = read_string(active, "id") if active else None
        conversation_id = read_string(active, "conversationId") if active else None
        return MemoryWriteRequest(
            chronicle_id=context.chronicle_id,
            contributor_id=context.contributor_id,
            alias=context.alias,
            text=message,
            household_id=context.household_id,
            id=memory_id,
            prompt_id=prompt_id,
            conversation_id=conversation_id or prompt_id,
        )


def _chat_response(followup: Mapping[str, Any], memory_id: str) -> BffResult:
    reply = read_string(followup, "question") or _fallback_reply()
    payload: dict[str, Any] = {"reply": reply, "savedMemoryId": memory_id}
    followup_id = read_string(followup, "id")
    if followup_id is not None and followup_id.strip():
        payload["followupPromptId"] = followup_id
    return BffResult.json_result(
        200,
        json.dumps(payload, separators=(",", ":")),
    )


def _fallback_reply() -> str:
    return "Thank you for sharing that memory. What detail would you like to remember most?"
