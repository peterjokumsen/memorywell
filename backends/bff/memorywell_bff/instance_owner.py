"""One-time initial owner bootstrap fencing over the instance store."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any

from memorywell_core.security import AuthenticatedPrincipal

from .models import BffVersionedDocument, read_string, utc_now_string


class OwnerInitializationStatus(Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ROLLED_BACK = "rolled_back"
    CLAIM_LOST = "claim_lost"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class OwnerInitializationStart:
    started: bool
    status_code: int = 200
    message: str = ""
    claim_token: str | None = None
    owner_version: str | None = None


class BffInstanceOwnerService:
    INSTANCE_ENTITY = "instance"
    OWNER_DOCUMENT_ID = "owner"
    PENDING_STATUS = "pending"
    INITIALIZING_STATUS = "initializing"
    CLAIMED_STATUS = "claimed"
    SETUP_CLAIM_MODE = "setup"

    def __init__(self, store: Any) -> None:
        self._store = store

    async def find_async(self) -> dict[str, Any] | None:
        return await self._store.find_async(
            self.INSTANCE_ENTITY, self.OWNER_DOCUMENT_ID, self.OWNER_DOCUMENT_ID
        )

    async def has_any_household_async(self) -> bool:
        households = await self._store.list_async("households", {})
        return len(households) > 0

    async def can_initialize_household_async(self, principal: AuthenticatedPrincipal) -> bool:
        owner = await self.find_async()
        if (
            owner is None
            or read_string(owner, "status") != self.PENDING_STATUS
            or not self.matches_identity(owner, principal)
        ):
            return False
        return not await self.has_any_household_async()

    async def try_start_initialization_async(
        self, principal: AuthenticatedPrincipal
    ) -> OwnerInitializationStart:
        versioned = await self._store.find_versioned_async(
            self.INSTANCE_ENTITY, self.OWNER_DOCUMENT_ID, self.OWNER_DOCUMENT_ID
        )
        if versioned is None or not self.matches_identity(versioned.document, principal):
            return OwnerInitializationStart(False, 403, "Forbidden")
        owner = versioned.document
        status = read_string(owner, "status")
        if status != self.PENDING_STATUS:
            return OwnerInitializationStart(
                False,
                409,
                "Owner initialization is already in progress"
                if status == self.INITIALIZING_STATUS
                else "Owner initialization is not pending",
            )
        if await self.has_any_household_async():
            return OwnerInitializationStart(False, 409, "Household already initialized")
        claim_token = uuid.uuid4().hex
        now = utc_now_string()
        updated = dict(owner)
        updated.update(
            {
                "status": self.INITIALIZING_STATUS,
                "claimToken": claim_token,
                "claimStartedAt": now,
                "claimMode": self.SETUP_CLAIM_MODE,
                "updatedAt": now,
            }
        )
        for field in ("householdId", "contributorId", "claimedAt", "lastOperationToken"):
            updated.pop(field, None)
        try:
            replaced = await self._store.replace_if_version_async(
                self.INSTANCE_ENTITY, updated, versioned.version
            )
        except Exception:
            replaced = await self._reconcile_start_async(principal, claim_token)
        if replaced is None:
            return OwnerInitializationStart(
                False,
                409,
                "Owner initialization is already in progress or the owner record changed",
            )
        return OwnerInitializationStart(
            True,
            claim_token=claim_token,
            owner_version=replaced.version,
        )

    async def _reconcile_start_async(
        self, principal: AuthenticatedPrincipal, claim_token: str
    ) -> BffVersionedDocument | None:
        try:
            current = await self._store.find_versioned_async(
                self.INSTANCE_ENTITY,
                self.OWNER_DOCUMENT_ID,
                self.OWNER_DOCUMENT_ID,
            )
        except Exception:
            return None
        if (
            current is None
            or read_string(current.document, "status") != self.INITIALIZING_STATUS
            or read_string(current.document, "claimToken") != claim_token
            or not self.matches_identity(current.document, principal)
        ):
            return None
        return current

    async def inspect_claim_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str | None,
        contributor_id: str | None,
    ) -> OwnerInitializationStatus:
        if not start.claim_token or not start.claim_token.strip() or not _text(start.owner_version):
            return OwnerInitializationStatus.CLAIM_LOST
        try:
            current = await self._store.find_versioned_async(
                self.INSTANCE_ENTITY,
                self.OWNER_DOCUMENT_ID,
                self.OWNER_DOCUMENT_ID,
            )
        except Exception:
            return OwnerInitializationStatus.UNCERTAIN
        if current is None:
            return OwnerInitializationStatus.CLAIM_LOST
        if self._matches_fenced_claim(current, principal, start):
            return OwnerInitializationStatus.ACTIVE
        if self._is_committed_completion(
            current.document, principal, start, household_id, contributor_id
        ):
            return OwnerInitializationStatus.COMPLETED
        return OwnerInitializationStatus.CLAIM_LOST

    async def try_complete_initialization_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str,
        contributor_id: str,
    ) -> OwnerInitializationStatus:
        if not _text(start.claim_token) or not _text(start.owner_version):
            return OwnerInitializationStatus.CLAIM_LOST
        try:
            current = await self._store.find_versioned_async(
                self.INSTANCE_ENTITY,
                self.OWNER_DOCUMENT_ID,
                self.OWNER_DOCUMENT_ID,
            )
        except Exception:
            return OwnerInitializationStatus.UNCERTAIN
        if current is None or not self._matches_fenced_claim(current, principal, start):
            return await self._reconcile_completion_async(
                principal, start, household_id, contributor_id
            )
        updated = dict(current.document)
        now = utc_now_string()
        updated.update(
            {
                "status": self.CLAIMED_STATUS,
                "householdId": household_id,
                "contributorId": contributor_id,
                "claimedAt": now,
                "updatedAt": now,
            }
        )
        for field in (
            "claimToken",
            "claimStartedAt",
            "claimMode",
            "lastOperationToken",
        ):
            updated.pop(field, None)
        try:
            replaced = await self._store.replace_if_version_async(
                self.INSTANCE_ENTITY, updated, start.owner_version or ""
            )
            if replaced is not None:
                return OwnerInitializationStatus.COMPLETED
        except Exception:
            pass
        return await self._reconcile_completion_async(
            principal, start, household_id, contributor_id
        )

    async def complete_initialization_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str,
        contributor_id: str,
    ) -> bool:
        return (
            await self.try_complete_initialization_async(
                principal, start, household_id, contributor_id
            )
            is OwnerInitializationStatus.COMPLETED
        )

    async def try_rollback_initialization_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str | None,
        contributor_id: str | None,
    ) -> OwnerInitializationStatus:
        if not _text(start.claim_token) or not _text(start.owner_version):
            return OwnerInitializationStatus.CLAIM_LOST
        try:
            current = await self._store.find_versioned_async(
                self.INSTANCE_ENTITY,
                self.OWNER_DOCUMENT_ID,
                self.OWNER_DOCUMENT_ID,
            )
        except Exception:
            return OwnerInitializationStatus.UNCERTAIN
        if current is None:
            return OwnerInitializationStatus.CLAIM_LOST
        if self._is_committed_completion(
            current.document, principal, start, household_id, contributor_id
        ):
            return OwnerInitializationStatus.COMPLETED
        if not self._matches_fenced_claim(current, principal, start):
            return OwnerInitializationStatus.CLAIM_LOST
        updated = dict(current.document)
        updated["status"] = self.PENDING_STATUS
        updated["updatedAt"] = utc_now_string()
        for field in (
            "claimToken",
            "claimStartedAt",
            "claimMode",
            "householdId",
            "contributorId",
            "claimedAt",
        ):
            updated.pop(field, None)
        updated["lastOperationToken"] = start.claim_token
        try:
            replaced = await self._store.replace_if_version_async(
                self.INSTANCE_ENTITY, updated, start.owner_version or ""
            )
            if replaced is not None:
                return OwnerInitializationStatus.ROLLED_BACK
        except Exception:
            pass
        return await self._reconcile_rollback_async(principal, start, household_id, contributor_id)

    async def rollback_initialization_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
    ) -> bool:
        return (
            await self.try_rollback_initialization_async(principal, start, None, None)
            is OwnerInitializationStatus.ROLLED_BACK
        )

    async def _reconcile_completion_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str,
        contributor_id: str,
    ) -> OwnerInitializationStatus:
        try:
            current = await self._store.find_versioned_async(
                self.INSTANCE_ENTITY,
                self.OWNER_DOCUMENT_ID,
                self.OWNER_DOCUMENT_ID,
            )
        except Exception:
            return OwnerInitializationStatus.UNCERTAIN
        if current is None:
            return OwnerInitializationStatus.CLAIM_LOST
        if self._is_committed_completion(
            current.document, principal, start, household_id, contributor_id
        ):
            return OwnerInitializationStatus.COMPLETED
        if self._matches_fenced_claim(current, principal, start):
            return OwnerInitializationStatus.ACTIVE
        return OwnerInitializationStatus.CLAIM_LOST

    async def _reconcile_rollback_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str | None,
        contributor_id: str | None,
    ) -> OwnerInitializationStatus:
        try:
            current = await self._store.find_versioned_async(
                self.INSTANCE_ENTITY,
                self.OWNER_DOCUMENT_ID,
                self.OWNER_DOCUMENT_ID,
            )
        except Exception:
            return OwnerInitializationStatus.UNCERTAIN
        if current is None:
            return OwnerInitializationStatus.CLAIM_LOST
        if self._is_committed_completion(
            current.document, principal, start, household_id, contributor_id
        ):
            return OwnerInitializationStatus.COMPLETED
        if self._matches_fenced_claim(current, principal, start):
            return OwnerInitializationStatus.ACTIVE
        if (
            read_string(current.document, "status") == self.PENDING_STATUS
            and read_string(current.document, "lastOperationToken") == start.claim_token
            and self.matches_identity(current.document, principal)
        ):
            return OwnerInitializationStatus.ROLLED_BACK
        return OwnerInitializationStatus.CLAIM_LOST

    def _matches_fenced_claim(
        self,
        current: BffVersionedDocument,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
    ) -> bool:
        return (
            _text(start.claim_token)
            and _text(start.owner_version)
            and current.version == start.owner_version
            and read_string(current.document, "status") == self.INITIALIZING_STATUS
            and read_string(current.document, "claimToken") == start.claim_token
            and self.matches_identity(current.document, principal)
        )

    def _is_committed_completion(
        self,
        document: dict[str, Any],
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str | None,
        contributor_id: str | None,
    ) -> bool:
        if (
            not _text(start.claim_token)
            or not _text(start.owner_version)
            or read_string(document, "status") != self.CLAIMED_STATUS
            or not self.matches_identity(document, principal)
        ):
            return False
        if household_id is not None and read_string(document, "householdId") != household_id:
            return False
        return contributor_id is None or read_string(document, "contributorId") == contributor_id

    @staticmethod
    def matches_identity(
        owner: dict[str, Any] | None,
        principal: AuthenticatedPrincipal,
    ) -> bool:
        if owner is None:
            return False
        user_id = read_string(owner, "userId")
        provider = read_string(owner, "identityProvider")
        return (
            _text(user_id)
            and _text(provider)
            and user_id == principal.user_id
            and provider is not None
            and provider.lower() == principal.identity_provider.lower()
        )


def _text(value: str | None) -> bool:
    return value is not None and bool(value.strip())
