"""Single-endpoint owner-approved alias review apply with compensation."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from memorywell_core.alias_rules import normalize_display_aliases
from memorywell_core.persistence import Uuid5
from memorywell_core.security import AuthenticatedPrincipal

from .authorization import BffAuthorizationService
from .models import BffResult, read_string, utc_now_string

_ROLLBACK_ATTEMPTS = 3
_NOT_FOUND = "Not found"


_normalize_display_alias = normalize_display_aliases


class BffReviewService:
    def __init__(
        self,
        store: Any,
        authorization: BffAuthorizationService,
        logger: logging.Logger | None = None,
    ) -> None:
        self._store = store
        self._authorization = authorization
        self._logger = logger
        self._apply_locks: dict[str, asyncio.Lock] = {}

    async def report_async(
        self, principal: AuthenticatedPrincipal | None, raw_body: str
    ) -> BffResult:
        if not self._store.is_configured:
            return BffResult.text(503, "Cosmos not configured")
        if principal is None:
            return BffResult.text(401, "Unauthorized")
        parsed = self._parse_report_body(raw_body)
        if isinstance(parsed, BffResult):
            return parsed
        memory_id, reason = parsed
        memory = await self._store.find_async("memories", memory_id, None)
        if memory is None or memory.get("isDeleted") is True:
            return BffResult.text(404, _NOT_FOUND)
        authorization = self._authorization.request_scope()
        decision = await authorization.authorize_async(principal, "memories", "GET", None, memory)
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        return await self._persist_report_async(principal, memory, memory_id, reason)

    @staticmethod
    def _parse_report_body(raw_body: str) -> tuple[str, str] | BffResult:
        try:
            payload = json.loads(raw_body) if raw_body.strip() else None
        except json.JSONDecodeError:
            return BffResult.text(400, "Invalid request body")
        if not isinstance(payload, dict):
            return BffResult.text(400, "Invalid request body")
        memory_id = read_string(payload, "memoryId")
        reason = read_string(payload, "reason")
        if not memory_id or not memory_id.strip() or not reason or not reason.strip():
            return BffResult.text(422, "memoryId and reason are required")
        if len(reason.strip()) > 500:
            return BffResult.text(422, "reason is too long")
        return memory_id.strip(), reason.strip()

    async def _persist_report_async(
        self,
        principal: AuthenticatedPrincipal,
        memory: dict[str, Any],
        memory_id: str,
        reason: str,
    ) -> BffResult:
        chronicle_id = read_string(memory, "chronicleId") or ""
        flag_id = str(Uuid5.create(f"flag|human|{memory_id}|{principal.user_id}"))
        existing = await self._store.find_async("flags", flag_id, chronicle_id or None)
        if existing is not None:
            return BffResult.json_result(200, json.dumps(existing, separators=(",", ":")))
        content = memory.get("text") or memory.get("body") or ""
        flag = {
            "id": flag_id,
            "householdId": read_string(memory, "householdId"),
            "chronicleId": chronicle_id,
            "contributorId": read_string(memory, "contributorId"),
            "memoryId": memory_id,
            "type": "memory",
            "status": "pending",
            "reason": f"Human report: {reason}",
            "score": 0,
            "reportedBy": principal.user_id,
            "authorAlias": read_string(memory, "authorAlias")
            or read_string(memory, "aliasAtWriteTime")
            or "",
            "contentPreview": content[:160] if isinstance(content, str) else "",
            "timestamp": utc_now_string(),
        }
        await self._store.upsert_async("flags", flag)
        return BffResult.json_result(201, json.dumps(flag, separators=(",", ":")))

    async def apply_alias_async(
        self, principal: AuthenticatedPrincipal | None, flag_id: str
    ) -> BffResult:
        if not self._store.is_configured:
            return BffResult.text(503, "Cosmos not configured")
        if principal is None:
            return BffResult.text(401, "Unauthorized")
        if not flag_id or not flag_id.strip():
            return BffResult.text(400, "Missing flag id")
        authorization = self._authorization.request_scope()
        flag = await self._store.find_async("flags", flag_id, None)
        if flag is None:
            return BffResult.text(404, _NOT_FOUND)
        household_id = await self._resolve_household_id_async(flag)
        decision = await authorization.authorize_async(
            principal, "flags", "POST", household_id, flag
        )
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        if self._read_alias_status(flag) == "approved":
            return BffResult.json_result(200, json.dumps(flag, separators=(",", ":")))
        validation = self._validate_pending_alias_flag(flag, household_id)
        if validation is not None:
            return validation
        contributor_id = read_string(flag, "contributorId")
        chronicle_id = read_string(flag, "chronicleId")
        target_household_id = read_string(flag, "householdId") or household_id or ""
        lock_key = f"{target_household_id}\u001f{contributor_id}\u001f{chronicle_id}"
        gate = self._apply_locks.setdefault(lock_key, asyncio.Lock())
        async with gate:
            return await self._apply_alias_locked_async(
                flag_id,
                target_household_id,
                contributor_id or "",
                chronicle_id or "",
            )

    async def _apply_alias_locked_async(
        self,
        flag_id: str,
        household_id: str,
        contributor_id: str,
        chronicle_id: str,
    ) -> BffResult:
        flag = await self._store.find_async("flags", flag_id, None)
        if flag is None:
            return BffResult.text(404, _NOT_FOUND)
        status = self._read_alias_status(flag)
        if status == "approved":
            return BffResult.json_result(200, json.dumps(flag, separators=(",", ":")))
        if status != "pending":
            return BffResult.text(409, "Alias request is no longer pending")
        requested_alias = (read_string(flag, "requestedAlias") or "").strip()
        if not requested_alias:
            return BffResult.text(400, "Alias request is missing requestedAlias")
        if (
            read_string(flag, "contributorId") != contributor_id
            or read_string(flag, "chronicleId") != chronicle_id
        ):
            return BffResult.text(409, "Alias request changed while applying")
        contributors = await self._store.list_async("contributors", {"householdId": household_id})
        contributor = next(
            (
                candidate
                for candidate in contributors
                if read_string(candidate, "id") == contributor_id
            ),
            None,
        )
        if contributor is None:
            return BffResult.text(404, "Contributor not found")
        original_contributor = copy.deepcopy(contributor)
        aliases = _normalize_display_alias(contributor.get("displayAlias"))
        previous_alias = aliases.get(chronicle_id, aliases.get("*"))
        aliases[chronicle_id] = requested_alias
        updated_contributor = copy.deepcopy(contributor)
        updated_contributor["displayAlias"] = aliases
        now = utc_now_string()
        history_id = str(Uuid5.create(f"alias-history|{flag_id}"))
        history = {
            "id": history_id,
            "createdAt": now,
            "householdId": household_id,
            "chronicleId": chronicle_id,
            "contributorId": contributor_id,
            "previousAlias": previous_alias,
            "newAlias": requested_alias,
            "sourceFlagId": flag_id,
            "changedAt": now,
        }
        updated_flag = copy.deepcopy(flag)
        updated_flag["status"] = "approved"
        contributor_written = False
        history_written = False
        try:
            await self._store.upsert_async("contributors", updated_contributor)
            contributor_written = True
            await self._store.upsert_async("aliasHistory", history)
            history_written = True
            await self._store.upsert_async("flags", updated_flag)
            return BffResult.json_result(200, json.dumps(updated_flag, separators=(",", ":")))
        except asyncio.CancelledError:
            await self._rollback_async(
                flag_id,
                contributor_written,
                original_contributor,
                history_written,
                history_id,
                chronicle_id,
            )
            raise
        except Exception as error:
            if self._logger is not None:
                self._logger.error("Alias apply failed for flag %s: %s", flag_id, error)
            rolled_back = await self._rollback_async(
                flag_id,
                contributor_written,
                original_contributor,
                history_written,
                history_id,
                chronicle_id,
            )
            return BffResult.text(
                500,
                "Alias apply failed; no changes were kept."
                if rolled_back
                else "Alias apply failed; rollback incomplete.",
            )

    async def _rollback_async(
        self,
        flag_id: str,
        contributor_written: bool,
        original_contributor: dict[str, Any],
        history_written: bool,
        history_id: str,
        chronicle_id: str,
    ) -> bool:
        history_removed = True
        if history_written:
            history_removed = await self._retry_async(
                lambda: self._store.delete_async("aliasHistory", history_id, chronicle_id),
                "delete alias history",
                flag_id,
            )
        contributor_restored = True
        if contributor_written:
            contributor_restored = await self._retry_async(
                lambda: self._store.upsert_async(
                    "contributors", copy.deepcopy(original_contributor)
                ),
                "restore contributor",
                flag_id,
            )
        return history_removed and contributor_restored

    async def _retry_async(
        self,
        action: Callable[[], Awaitable[Any]],
        step: str,
        flag_id: str,
    ) -> bool:
        for attempt in range(_ROLLBACK_ATTEMPTS):
            try:
                await action()
                return True
            except Exception as error:
                if attempt < _ROLLBACK_ATTEMPTS - 1:
                    if self._logger is not None:
                        self._logger.warning(
                            "Alias rollback step %s failed for flag %s; retrying: %s",
                            step,
                            flag_id,
                            error,
                        )
                    await asyncio.sleep(0.025 * (attempt + 1))
                else:
                    if self._logger is not None:
                        self._logger.error(
                            "Alias rollback step %s failed for flag %s: %s",
                            step,
                            flag_id,
                            error,
                        )
                    return False
        return False

    def _validate_pending_alias_flag(
        self, flag: dict[str, Any], resolved_household_id: str | None
    ) -> BffResult | None:
        if read_string(flag, "type") != "alias":
            return BffResult.text(400, "Not an alias flag")
        if self._read_alias_status(flag) != "pending":
            return BffResult.text(409, "Alias request is no longer pending")
        if not (read_string(flag, "contributorId") or "").strip():
            return BffResult.text(400, "Alias request is missing contributorId")
        if not (read_string(flag, "chronicleId") or "").strip():
            return BffResult.text(400, "Alias request is missing chronicleId")
        if not (read_string(flag, "requestedAlias") or "").strip():
            return BffResult.text(400, "Alias request is missing requestedAlias")
        if (
            not (read_string(flag, "householdId") or "").strip()
            and not (resolved_household_id or "").strip()
        ):
            return BffResult.text(400, "Alias request is missing householdId")
        return None

    async def _resolve_household_id_async(self, flag: dict[str, Any]) -> str | None:
        household_id = read_string(flag, "householdId")
        if household_id and household_id.strip():
            return household_id
        chronicle_id = read_string(flag, "chronicleId")
        if chronicle_id is None or not chronicle_id.strip():
            return None
        chronicle = await self._store.find_async("chronicles", chronicle_id, None)
        return read_string(chronicle, "householdId")

    @staticmethod
    def _read_alias_status(flag: dict[str, Any]) -> str:
        return read_string(flag, "status") or "pending"
