"""BFF prompt generation endpoint."""

from __future__ import annotations

import json
from typing import Any

from memorywell_core.agents import (
    AiCallContext,
    PromptContext,
    PromptContextService,
    Prompter,
)
from memorywell_core.errors import AiQuotaExceededError, InvalidOperationError
from memorywell_core.security import AuthenticatedPrincipal

from .authorization import BffAuthorizationService
from .models import BffResult

_REQUIRED_STRING_FIELDS = ("chronicle_id", "contributor_id", "alias")


def _json_error(status: int, detail: str) -> BffResult:
    return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))


def _read_optional_string(body: dict[str, Any], name: str) -> str | None:
    value = body.get(name)
    return value if isinstance(value, str) else None


def _try_read_memories(body: dict[str, Any]) -> tuple[bool, list[str]]:
    if "memories" not in body:
        return True, []
    token = body["memories"]
    if not isinstance(token, list):
        return False, []
    values: list[str] = []
    for item in token:
        if not isinstance(item, str):
            return False, []
        values.append(item)
    return True, values


def _valid_prompt_body(body: dict[str, Any]) -> bool:
    for field in _REQUIRED_STRING_FIELDS:
        if not isinstance(body.get(field), str):
            return False
    for field in ("persona", "mode"):
        if field in body and body[field] is None:
            return False
    valid, _ = _try_read_memories(body)
    return valid


class BffPromptService:
    def __init__(
        self,
        prompt_context_service: PromptContextService,
        completion_client: Any,
        authorization: BffAuthorizationService,
    ) -> None:
        self._prompt_context_service = prompt_context_service
        self._completion_client = completion_client
        self._authorization = authorization

    async def generate_async(
        self, principal: AuthenticatedPrincipal | None, raw_body: str | None
    ) -> BffResult:
        if principal is None:
            return _json_error(401, "Unauthorized")
        try:
            body = json.loads(raw_body) if raw_body and raw_body.strip() else None
        except json.JSONDecodeError:
            return _json_error(400, "Invalid request body")
        if not isinstance(body, dict) or not _valid_prompt_body(body):
            return _json_error(422, "chronicle_id, contributor_id, and alias are required")
        _valid, memories = _try_read_memories(body)
        chronicle_id = body["chronicle_id"]
        contributor_id = body["contributor_id"]
        alias = body["alias"]
        household_id = _read_optional_string(body, "household_id")
        scope_document: dict[str, Any] = {"chronicleId": chronicle_id}
        if household_id is not None and household_id.strip():
            scope_document["householdId"] = household_id
        authorization = self._authorization.request_scope()
        decision = await authorization.authorize_async(
            principal, "prompts", "POST", household_id, scope_document
        )
        if not decision.allowed:
            return _json_error(decision.status_code, decision.message)
        context = PromptContext(
            chronicle_id,
            contributor_id,
            alias,
            _read_optional_string(body, "persona") or "warm-family",
            tuple(memories),
            _read_optional_string(body, "mode") or "checkin",
            _read_optional_string(body, "new_memory"),
            household_id,
        )
        try:
            with AiCallContext.begin(household_id or chronicle_id, "prompter"):
                context = await self._prompt_context_service.enrich_async(context)
                question = await Prompter.generate_question_async(context, self._completion_client)
            return BffResult.json_result(
                200,
                json.dumps({"question": question}, separators=(",", ":")),
            )
        except AiQuotaExceededError:
            return BffResult.json_result(
                429,
                json.dumps(
                    {
                        "detail": "AI usage quota exceeded for this household; "
                        "please try again later.",
                        "code": "ai_quota_exceeded",
                    },
                    separators=(",", ":"),
                ),
            )
        except InvalidOperationError:
            return BffResult.json_result(
                503,
                json.dumps(
                    {
                        "detail": "AI prompt generation is unavailable; please try again later.",
                        "code": "ai_unavailable",
                    },
                    separators=(",", ":"),
                ),
            )
