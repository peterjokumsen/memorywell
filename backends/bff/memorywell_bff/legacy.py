"""Legacy snake_case memory compatibility endpoints."""

from __future__ import annotations

import copy
import json
from typing import Any

from memorywell_core.security import AuthenticatedPrincipal

from .models import BffResult, read_string

_REQUIRED_FIELDS = ("chronicle_id", "contributor_id", "alias", "text")


def _legacy_response(document: dict[str, Any]) -> dict[str, Any]:
    def string(name: str) -> str | None:
        return read_string(document, name)

    return {
        "chronicle_id": string("chronicleId"),
        "contributor_id": string("contributorId"),
        "text": string("text") or string("body") or "",
        "topic": string("topic") or "",
        "milestone": string("milestone"),
        "date": string("date"),
        "alias_at_write_time": string("aliasAtWriteTime") or string("authorAlias") or "",
        "alias_change_requested": bool(document.get("aliasChangeRequested"))
        if isinstance(document.get("aliasChangeRequested"), bool)
        else False,
        "requested_alias": string("requestedAlias"),
        "is_private": bool(document.get("isPrivate"))
        if isinstance(document.get("isPrivate"), bool)
        else False,
    }


def _copy_field(body: dict[str, Any], source: str, target: str) -> None:
    if source in body and body[source] is not None and target not in body:
        body[target] = copy.deepcopy(body[source])


class BffLegacyMemoryService:
    def __init__(self, crud_service: Any) -> None:
        self._crud_service = crud_service

    async def record_async(
        self, principal: AuthenticatedPrincipal | None, raw_body: str | None
    ) -> BffResult:
        try:
            body = json.loads(raw_body) if raw_body and raw_body.strip() else None
        except json.JSONDecodeError:
            return _json_error(400, "Invalid request body")
        if not isinstance(body, dict) or not all(
            isinstance(body.get(field), str) for field in _REQUIRED_FIELDS
        ):
            return _json_error(422, "chronicle_id, contributor_id, alias, and text are required")
        normalized = copy.deepcopy(body)
        _copy_field(normalized, "chronicle_id", "chronicleId")
        _copy_field(normalized, "contributor_id", "contributorId")
        _copy_field(normalized, "household_id", "householdId")
        _copy_field(normalized, "is_private", "isPrivate")
        result = await self._crud_service.collection_async(
            principal, "memories", "POST", {}, normalized
        )
        if result.status_code != 201 or principal is None:
            return result
        saved = json.loads(result.body)
        return BffResult.json_result(
            200, json.dumps(_legacy_response(saved), separators=(",", ":"))
        )

    async def list_by_chronicle_async(
        self, principal: AuthenticatedPrincipal | None, chronicle_id: str
    ) -> BffResult:
        result = await self._crud_service.collection_async(
            principal,
            "memories",
            "GET",
            {"chronicleId": chronicle_id},
            None,
        )
        if result.status_code != 200:
            return result
        documents = json.loads(result.body)
        legacy = [_legacy_response(document) for document in documents]
        return BffResult.json_result(200, json.dumps(legacy, separators=(",", ":")))


def _json_error(status: int, detail: str) -> BffResult:
    return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))
