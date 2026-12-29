"""Deterministic alias validation, application and history."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..alias_rules import display_alias_for, normalize_display_aliases, validate_alias
from ..json_util import read_string
from ..persistence.documents import IDocumentStore, mutate_document_async
from ..persistence.memory import MemoryDocument
from ..persistence.uuid5 import Uuid5
from ..time_util import iso, utc_now


@dataclass(frozen=True)
class AliasProcessingResult:
    applied: bool
    reason: str | None
    flag_id: str | None
    history: dict[str, Any] | None


def _find_contributor(
    contributors: list[dict[str, Any]], contributor_id: str
) -> dict[str, Any] | None:
    for candidate in contributors:
        candidate_id = read_string(candidate, "id")
        user_id = read_string(candidate, "userId")
        if (candidate_id and candidate_id == contributor_id) or (
            user_id is not None and user_id == contributor_id
        ):
            return candidate
    return None


class AliasService:
    """Synchronous deterministic alias validation and application."""

    def __init__(self, documents: IDocumentStore) -> None:
        self._documents = documents

    async def process_memory_alias_async(self, memory: MemoryDocument) -> AliasProcessingResult:
        requested = (memory.requested_alias or "").strip()
        if not requested:
            return AliasProcessingResult(False, "empty", None, None)
        filters = (
            {"householdId": memory.household_id}
            if memory.household_id and memory.household_id.strip()
            else None
        )
        contributors = await self._documents.list_async("contributors", filters)
        contributor = _find_contributor(contributors, memory.contributor_id)
        existing: set[str] = set()
        for candidate in contributors:
            alias = display_alias_for(candidate.get("displayAlias"), memory.chronicle_id)
            if alias:
                existing.add(alias)
        own_current = (
            display_alias_for(contributor.get("displayAlias"), memory.chronicle_id)
            if contributor is not None
            else None
        ) or memory.alias_at_write_time
        ok, reason = validate_alias(requested, existing, own_current)
        if not ok:
            flag_id = await self._write_alias_flag(memory, requested, reason)
            return AliasProcessingResult(False, reason, flag_id, None)
        history = await self._apply_alias_async(
            memory.household_id,
            memory.contributor_id,
            memory.chronicle_id,
            requested,
            memory.id,
            source_flag_id=None,
        )
        return AliasProcessingResult(True, "ok", None, history)

    async def apply_approved_alias_async(
        self,
        household_id: str,
        contributor_id: str,
        chronicle_id: str,
        requested_alias: str,
        source_flag_id: str,
    ) -> dict[str, Any]:
        return await self._apply_alias_async(
            household_id,
            contributor_id,
            chronicle_id,
            requested_alias,
            None,
            source_flag_id=source_flag_id,
        )

    async def _write_alias_flag(
        self, memory: MemoryDocument, requested_alias: str, reason: str
    ) -> str:
        flag_id = str(Uuid5.create(f"flag|alias|{memory.id}"))
        existing = await self._documents.get_async("flags", flag_id, memory.chronicle_id)
        if existing is not None:
            return flag_id
        flag_document = {
            "id": flag_id,
            "householdId": memory.household_id,
            "chronicleId": memory.chronicle_id,
            "contributorId": memory.contributor_id,
            "memoryId": memory.id,
            "type": "alias",
            "status": "pending",
            "reason": reason,
            "score": 0,
            "authorAlias": memory.alias_at_write_time,
            "requestedAlias": requested_alias,
            "contentPreview": f"{memory.alias_at_write_time} → {requested_alias}",
            "timestamp": iso(utc_now()),
        }
        await self._documents.upsert_async("flags", flag_document)
        return flag_id

    async def _apply_alias_async(
        self,
        household_id: str | None,
        contributor_id: str,
        chronicle_id: str,
        requested_alias: str,
        memory_id: str | None,
        source_flag_id: str | None,
    ) -> dict[str, Any]:
        history_id = str(
            Uuid5.create(f"alias-history|{contributor_id}|{chronicle_id}|{requested_alias}")
        )
        existing = await self._documents.get_async("aliasHistory", history_id, chronicle_id)
        if existing is not None:
            return existing
        contributors = await self._documents.list_async(
            "contributors",
            {"householdId": household_id} if household_id else None,
        )
        contributor = _find_contributor(contributors, contributor_id)
        previous_alias: str | None = None
        if contributor is not None:
            previous_alias = display_alias_for(contributor.get("displayAlias"), chronicle_id)
            await self._update_contributor_alias_async(
                contributor, household_id, chronicle_id, requested_alias
            )
        history = {
            "id": history_id,
            "householdId": household_id,
            "chronicleId": chronicle_id,
            "contributorId": contributor_id,
            "previousAlias": previous_alias,
            "newAlias": requested_alias,
            "sourceMemoryId": memory_id,
            "sourceFlagId": source_flag_id,
            "changedAt": iso(utc_now()),
        }
        await self._documents.upsert_async("aliasHistory", history)
        return history

    async def _update_contributor_alias_async(
        self,
        contributor: dict[str, Any],
        household_id: str | None,
        chronicle_id: str,
        requested_alias: str,
    ) -> None:
        contributor_id = read_string(contributor, "id")
        if contributor_id is None or not contributor_id.strip():
            return
        target_household = household_id or read_string(contributor, "householdId")

        def apply_alias(document: dict[str, Any]) -> dict[str, Any]:
            aliases = document.get("displayAlias")
            if not isinstance(aliases, dict):
                aliases = normalize_display_aliases(aliases)
            aliases[chronicle_id] = requested_alias
            document["displayAlias"] = aliases
            return document

        await mutate_document_async(
            self._documents,
            "contributors",
            contributor_id,
            target_household,
            apply_alias,
        )
