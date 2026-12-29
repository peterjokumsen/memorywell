"""Secure single-use household invite token validation and claiming."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import hmac
import logging
import os
import threading
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from .json_util import read_string
from .persistence.uuid5 import Uuid5
from .security import AuthenticatedPrincipal, MemoryWellRole
from .time_util import iso, utc_now

if TYPE_CHECKING:
    from .events.domain import IEventPublisher
    from .persistence.documents import IDocumentStore

INVALID_TOKEN_MESSAGE = "Invalid invite token."


class InviteToken:
    TOKEN_HASH_FIELD = "tokenHash"
    MAX_LENGTH = 256
    DEFAULT_EXPIRY_DAYS = 14

    @staticmethod
    def generate() -> str:
        raw = base64.b64encode(os.urandom(32)).decode("ascii").rstrip("=")
        return raw.replace("+", "-").replace("/", "_")

    @staticmethod
    def normalize(value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        trimmed = value.strip()
        return None if len(trimmed) > InviteToken.MAX_LENGTH else trimmed

    @staticmethod
    def hash(token: str) -> str:
        if not token or not token.strip():
            raise ValueError("Token is required.")
        return hashlib.sha256(token.strip().encode("utf-8")).hexdigest().lower()

    @staticmethod
    def matches(token: str, stored_hash: str | None) -> bool:
        if stored_hash is None or not stored_hash.strip():
            return False
        computed = InviteToken.hash(token).encode("ascii")
        stored = stored_hash.strip().lower().encode("ascii")
        return len(stored) == len(computed) and hmac.compare_digest(computed, stored)

    @staticmethod
    def matches_legacy_plaintext(token: str, stored: str | None) -> bool:
        if stored is None or not stored.strip():
            return False
        computed = token.strip().encode("utf-8")
        legacy = stored.strip().encode("utf-8")
        return len(computed) == len(legacy) and hmac.compare_digest(computed, legacy)

    @staticmethod
    def try_resolve_expiry(raw: str | None, now: datetime) -> tuple[bool, datetime | None, str]:
        if raw is None or not raw.strip():
            default_date = now.astimezone(UTC).date() + timedelta(
                days=InviteToken.DEFAULT_EXPIRY_DAYS
            )
            normalized = default_date.isoformat()
            return True, InviteToken._end_of_utc_day(default_date), normalized
        trimmed = raw.strip()
        try:
            parsed_date = datetime.strptime(trimmed, "%Y-%m-%d").date()
        except ValueError:
            parsed_date = None
        if parsed_date is not None and trimmed == parsed_date.isoformat():
            return True, InviteToken._end_of_utc_day(parsed_date), trimmed
        try:
            parsed_timestamp = datetime.fromisoformat(trimmed.replace("Z", "+00:00"))
        except ValueError:
            return False, None, ""
        if parsed_timestamp.tzinfo is None:
            parsed_timestamp = parsed_timestamp.replace(tzinfo=UTC)
        return True, parsed_timestamp.astimezone(UTC), trimmed

    @staticmethod
    def _end_of_utc_day(date_value: Any) -> datetime:
        return datetime.combine(date_value, time(23, 59, 59, 999000), tzinfo=UTC)


class InviteClaimRateLimiter:
    DEFAULT_MAX_ATTEMPTS = 10
    DEFAULT_WINDOW = timedelta(minutes=1)

    def __init__(
        self,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        window: timedelta = DEFAULT_WINDOW,
        time_provider: Callable[[], datetime] | None = None,
    ) -> None:
        if max_attempts <= 0:
            raise ValueError("max_attempts must be positive")
        if window <= timedelta(0):
            raise ValueError("window must be positive")
        self._max_attempts = max_attempts
        self._window = window
        self._time_provider = time_provider or utc_now
        self._gate = threading.Lock()
        self._attempts: dict[str, deque[datetime]] = {}

    def try_acquire(self, key: str) -> tuple[bool, timedelta]:
        now = self._time_provider()
        with self._gate:
            queue = self._attempts.setdefault(key, deque())
            cutoff = now - self._window
            while queue and queue[0] <= cutoff:
                queue.popleft()
            if len(queue) >= self._max_attempts:
                retry_after = queue[0] + self._window - now
                if retry_after <= timedelta(0):
                    retry_after = timedelta(seconds=1)
                return False, retry_after
            queue.append(now)
            return True, timedelta(0)


@dataclass(frozen=True)
class InviteClaimResult:
    status_code: int
    error: str | None = None
    document: dict[str, Any] | None = None
    retry_after_seconds: int | None = None

    @property
    def succeeded(self) -> bool:
        return 200 <= self.status_code < 300 and self.document is not None


@dataclass
class _ClaimContext:
    principal: AuthenticatedPrincipal
    invite_id: str
    household_id: str
    role: MemoryWellRole
    selected_alias: str
    chronicle_ids: list[str]
    now: datetime

    @property
    def now_iso(self) -> str:
        return iso(self.now)


@dataclass
class _ClaimWriteOutcome:
    failure: InviteClaimResult | None
    contributor_id: str
    updated_invite: dict[str, Any]


def _normalize_aliases(token: Any) -> dict[str, str]:
    result: dict[str, str] = {}
    if isinstance(token, str):
        alias = token.strip()
        if alias:
            result["*"] = alias
        return result
    if isinstance(token, Mapping):
        for key, value in token.items():
            if not isinstance(value, str):
                continue
            alias = value.strip()
            if alias:
                result[str(key)] = alias
    return result


def _is_deleted(document: Mapping[str, Any] | None) -> bool:
    if not isinstance(document, Mapping):
        return False
    return document.get("isDeleted") is True or bool(
        (read_string(document, "deletedAt") or "").strip()
    )


def _token_matches(invite: Mapping[str, Any], token: str) -> bool:
    for field in (InviteToken.TOKEN_HASH_FIELD, "codeHash"):
        stored = read_string(invite, field)
        if InviteToken.matches(token, stored):
            return True
    for field in ("code", "token"):
        legacy = read_string(invite, field)
        if InviteToken.matches_legacy_plaintext(token, legacy):
            return True
    return False


def _matches_principal(principal: AuthenticatedPrincipal, contributor: Mapping[str, Any]) -> bool:
    user_id = read_string(contributor, "userId")
    if not user_id or not user_id.strip() or user_id != principal.user_id:
        return False
    provider = read_string(contributor, "identityProvider")
    return (
        provider is None
        or not provider.strip()
        or provider.lower() == principal.identity_provider.lower()
    )


class InviteClaimService:
    def __init__(
        self,
        documents: IDocumentStore,
        events: IEventPublisher,
        rate_limiter: InviteClaimRateLimiter | None = None,
        logger: logging.Logger | None = None,
        time_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._documents = documents
        self._events = events
        self._rate_limiter = rate_limiter or InviteClaimRateLimiter()
        self._logger = logger
        self._time_provider = time_provider or utc_now
        self._claim_locks: dict[str, asyncio.Lock] = {}

    async def claim_async(
        self,
        principal: AuthenticatedPrincipal | None,
        token: str | None,
        display_alias: str | None,
    ) -> InviteClaimResult:
        if not self._documents.is_configured:
            return InviteClaimResult(503, "Invite service is not configured.")
        if principal is None or not principal.user_id.strip():
            return InviteClaimResult(401, "Unauthorized.")
        normalized_token = InviteToken.normalize(token)
        if normalized_token is None:
            self._log_warning("invite claim rejected: reason=missing-or-invalid-token")
            return InviteClaimResult(400, "Missing invite token.")
        allowed, retry_after = self._rate_limiter.try_acquire(principal.user_id.strip())
        if not allowed:
            self._log_warning("invite claim rejected: reason=rate-limited")
            return InviteClaimResult(
                429,
                "Too many invite claim attempts. Please try again later.",
                retry_after_seconds=max(1, int((retry_after.total_seconds() + 0.999999) // 1)),
            )
        invite = await self._lookup_invite(normalized_token)
        if invite is None:
            return InviteClaimResult(400, INVALID_TOKEN_MESSAGE)
        invite_id = read_string(invite, "id")
        if invite_id is None or not invite_id.strip():
            return InviteClaimResult(400, INVALID_TOKEN_MESSAGE)
        lock = self._claim_locks.setdefault(invite_id, asyncio.Lock())
        async with lock:
            return await self._claim_locked(principal, normalized_token, invite_id, display_alias)

    async def _lookup_invite(self, token: str) -> dict[str, Any] | None:
        try:
            hashed = InviteToken.hash(token)
            matches = await self._documents.list_async(
                "invites", {InviteToken.TOKEN_HASH_FIELD: hashed}
            )
            for invite in matches:
                if not _is_deleted(invite) and _token_matches(invite, token):
                    return invite
            all_invites = await self._documents.list_async("invites")
            for invite in all_invites:
                if not _is_deleted(invite) and _token_matches(invite, token):
                    return invite
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self._log_error("invite claim lookup failed", error)
            return None
        return None

    async def _claim_locked(
        self,
        principal: AuthenticatedPrincipal,
        token: str,
        invite_id: str,
        requested_alias: str | None,
    ) -> InviteClaimResult:
        invite = await self._documents.get_async("invites", invite_id, None)
        if invite is None or _is_deleted(invite) or not _token_matches(invite, token):
            self._log_warning("invite claim rejected: reason=invalid-token")
            return InviteClaimResult(400, INVALID_TOKEN_MESSAGE)
        now = self._time_provider()
        lifecycle_failure = self._validate_invite_lifecycle(invite, invite_id, now)
        if lifecycle_failure is not None:
            return lifecycle_failure
        parsed = self._read_invite_content(invite, invite_id)
        if parsed is None:
            return InviteClaimResult(400, INVALID_TOKEN_MESSAGE)
        household_id, role = parsed
        selected_alias = (requested_alias or "").strip()
        if not selected_alias:
            return InviteClaimResult(400, "Missing display alias.")
        contributors = await self._load_contributors(household_id)
        existing_contributor = next(
            (
                candidate
                for candidate in contributors
                if not _is_deleted(candidate) and _matches_principal(principal, candidate)
            ),
            None,
        )
        alias_failure = self._validate_alias(
            selected_alias, invite_id, contributors, existing_contributor
        )
        if alias_failure is not None:
            return alias_failure
        chronicle_ids = await self._load_chronicle_ids(household_id)
        context = _ClaimContext(
            principal,
            invite_id,
            household_id,
            role,
            selected_alias,
            chronicle_ids,
            now,
        )
        outcome = await self._write_claim(context, invite, existing_contributor, token)
        if outcome.failure is not None:
            return outcome.failure
        if self._logger is not None:
            self._logger.info(
                "invite claimed invite=%s household=%s contributor=%s role=%s",
                invite_id,
                household_id,
                outcome.contributor_id,
                role.display_name,
            )
        await self._publish_events(context, outcome.contributor_id, existing_contributor)
        return InviteClaimResult(
            200,
            document=self._build_response_document(outcome.updated_invite, selected_alias),
        )

    def _validate_invite_lifecycle(
        self, invite: Mapping[str, Any], invite_id: str, now: datetime
    ) -> InviteClaimResult | None:
        status = read_string(invite, "status") or "pending"
        claimed_at = read_string(invite, "claimedAt")
        if status == "claimed" or (claimed_at is not None and claimed_at.strip()):
            self._log_warning("invite claim rejected: reason=already-claimed invite=%s", invite_id)
            return InviteClaimResult(409, "This invitation has already been claimed.")
        if status == "revoked":
            self._log_warning("invite claim rejected: reason=revoked invite=%s", invite_id)
            return InviteClaimResult(410, "This invitation has been revoked.")
        if status != "pending":
            self._log_warning("invite claim rejected: reason=invalid-status invite=%s", invite_id)
            return InviteClaimResult(400, INVALID_TOKEN_MESSAGE)
        expires_raw = read_string(invite, "expiresAt")
        if expires_raw is None or not expires_raw.strip():
            return None
        ok, expires_at, _normalized = InviteToken.try_resolve_expiry(expires_raw, now)
        if not ok or expires_at is None:
            self._log_warning("invite claim rejected: reason=invalid-expiry invite=%s", invite_id)
            return InviteClaimResult(400, INVALID_TOKEN_MESSAGE)
        if now < expires_at:
            return None
        self._log_warning("invite claim rejected: reason=expired invite=%s", invite_id)
        return InviteClaimResult(410, "This invitation has expired.")

    def _read_invite_content(
        self, invite: Mapping[str, Any], invite_id: str
    ) -> tuple[str, MemoryWellRole] | None:
        household_id = read_string(invite, "householdId") or ""
        role = MemoryWellRole.parse(read_string(invite, "role"))
        if not household_id.strip() or role is None:
            self._log_warning("invite claim rejected: reason=malformed-invite invite=%s", invite_id)
            return None
        return household_id, role

    def _validate_alias(
        self,
        selected_alias: str,
        invite_id: str,
        contributors: list[dict[str, Any]],
        excluded: dict[str, Any] | None,
    ) -> InviteClaimResult | None:
        existing_aliases = self._collect_aliases(contributors, excluded)
        from .agents.guardian import Guardian

        ok, reason = Guardian.validate_alias(selected_alias, existing_aliases)
        if ok:
            return None
        if reason in {"not-unique", "conflict"}:
            self._log_warning("invite claim rejected: reason=alias-conflict invite=%s", invite_id)
            return InviteClaimResult(409, "That display alias is already in use in this household.")
        return InviteClaimResult(400, "Display alias is invalid.")

    @staticmethod
    def _collect_aliases(
        contributors: list[dict[str, Any]], excluded: dict[str, Any] | None
    ) -> set[str]:
        excluded_id = read_string(excluded, "id") if excluded is not None else None
        aliases: set[str] = set()
        for contributor in contributors:
            if excluded is not None and read_string(contributor, "id") == excluded_id:
                continue
            aliases.update(
                alias
                for alias in _normalize_aliases(contributor.get("displayAlias")).values()
                if alias.strip()
            )
        return aliases

    async def _load_contributors(self, household_id: str) -> list[dict[str, Any]]:
        return await self._documents.list_async("contributors", {"householdId": household_id})

    async def _load_chronicle_ids(self, household_id: str) -> list[str]:
        chronicles = await self._documents.list_async("chronicles", {"householdId": household_id})
        ids = {
            chronicle_id
            for chronicle in chronicles
            if (chronicle_id := read_string(chronicle, "id")) is not None and chronicle_id.strip()
        }
        return sorted(ids)

    async def _write_claim(
        self,
        context: _ClaimContext,
        invite: dict[str, Any],
        existing_contributor: dict[str, Any] | None,
        token: str,
    ) -> _ClaimWriteOutcome:
        original_invite = copy.deepcopy(invite)
        original_contributor = (
            copy.deepcopy(existing_contributor) if existing_contributor is not None else None
        )
        updated_contributor = self._build_contributor(context, invite, existing_contributor)
        contributor_id = read_string(updated_contributor, "id") or ""
        updated_invite = self._build_claimed_invite(context, invite, contributor_id, token)
        histories = self._build_alias_histories(context, contributor_id, existing_contributor)
        written = await self._write_documents(
            context,
            original_invite,
            updated_invite,
            updated_contributor,
            original_contributor,
            histories,
        )
        return _ClaimWriteOutcome(written[0], contributor_id, updated_invite)

    async def _write_documents(
        self,
        context: _ClaimContext,
        original_invite: dict[str, Any],
        updated_invite: dict[str, Any],
        updated_contributor: dict[str, Any],
        original_contributor: dict[str, Any] | None,
        histories: list[dict[str, Any]],
    ) -> tuple[InviteClaimResult | None]:
        invite_written = False
        contributor_written = False
        written_histories: list[dict[str, Any]] = []
        try:
            await self._documents.upsert_async("invites", updated_invite)
            invite_written = True
            await self._documents.upsert_async("contributors", updated_contributor)
            contributor_written = True
            for history in histories:
                await self._documents.upsert_async("aliasHistory", history)
                written_histories.append(history)
        except asyncio.CancelledError:
            await self._rollback(
                original_invite,
                invite_written,
                original_contributor,
                updated_contributor,
                contributor_written,
                written_histories,
            )
            raise
        except Exception as error:
            self._log_error(f"invite claim write failed invite={context.invite_id}", error)
            rolled_back = await self._rollback(
                original_invite,
                invite_written,
                original_contributor,
                updated_contributor,
                contributor_written,
                written_histories,
            )
            message = (
                "We could not claim this invitation. No changes were kept."
                if rolled_back
                else "We could not claim this invitation. Please try again."
            )
            return (InviteClaimResult(500, message),)
        return (None,)

    def _build_contributor(
        self,
        context: _ClaimContext,
        invite: Mapping[str, Any],
        existing: dict[str, Any] | None,
    ) -> dict[str, Any]:
        contributor = self._base_contributor(context, existing)
        contributor["userId"] = context.principal.user_id
        contributor["identityProvider"] = context.principal.identity_provider
        self._apply_name(contributor, context.principal)
        contributor["role"] = context.role.display_name
        self._apply_relation(contributor, invite)
        self._apply_aliases(contributor, context)
        self._apply_cadence(contributor, context)
        contributor["updatedAt"] = context.now_iso
        return contributor

    @staticmethod
    def _base_contributor(
        context: _ClaimContext, existing: dict[str, Any] | None
    ) -> dict[str, Any]:
        if existing is not None:
            return copy.deepcopy(existing)
        return {
            "id": str(
                Uuid5.create(f"contributor|{context.household_id}|{context.principal.user_id}")
            ),
            "householdId": context.household_id,
            "createdAt": context.now_iso,
            "cadence": "monthly",
            "status": "active",
        }

    @staticmethod
    def _apply_name(contributor: dict[str, Any], principal: AuthenticatedPrincipal) -> None:
        if (read_string(contributor, "name") or "").strip():
            return
        contributor["name"] = (
            principal.user_details.strip() if principal.user_details.strip() else principal.user_id
        )

    @staticmethod
    def _apply_relation(contributor: dict[str, Any], invite: Mapping[str, Any]) -> None:
        relation = read_string(invite, "canonicalRelation")
        if relation is not None and relation.strip():
            contributor["canonicalRelation"] = relation
            contributor["relation"] = relation
        elif contributor.get("canonicalRelation") is None:
            if contributor.get("relation") is not None:
                contributor["canonicalRelation"] = contributor["relation"]
        if contributor.get("status") is None:
            contributor["status"] = "active"

    @staticmethod
    def _apply_aliases(contributor: dict[str, Any], context: _ClaimContext) -> None:
        aliases = _normalize_aliases(contributor.get("displayAlias"))
        for chronicle_id in context.chronicle_ids:
            aliases[chronicle_id] = context.selected_alias
        aliases["*"] = context.selected_alias
        contributor["displayAlias"] = aliases

    @staticmethod
    def _apply_cadence(contributor: dict[str, Any], context: _ClaimContext) -> None:
        if not isinstance(contributor.get("promptCadence"), dict):
            default_cadence = contributor.get("cadence")
            if not isinstance(default_cadence, str):
                default_cadence = "monthly"
            contributor["promptCadence"] = dict.fromkeys(context.chronicle_ids, default_cadence)
        if not (read_string(contributor, "cadence") or "").strip():
            contributor["cadence"] = "monthly"

    @staticmethod
    def _build_claimed_invite(
        context: _ClaimContext,
        invite: dict[str, Any],
        contributor_id: str,
        token: str,
    ) -> dict[str, Any]:
        updated = copy.deepcopy(invite)
        updated["status"] = "claimed"
        updated["claimedAt"] = context.now_iso
        updated["claimedBy"] = context.principal.user_id
        updated["contributorId"] = contributor_id
        updated["displayAlias"] = context.selected_alias
        updated["updatedAt"] = context.now_iso
        updated[InviteToken.TOKEN_HASH_FIELD] = InviteToken.hash(token)
        for field in ("code", "token", "codeHash"):
            updated.pop(field, None)
        return updated

    @staticmethod
    def _build_alias_histories(
        context: _ClaimContext,
        contributor_id: str,
        existing_contributor: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        existing_aliases = _normalize_aliases(
            existing_contributor.get("displayAlias") if existing_contributor is not None else None
        )
        targets = context.chronicle_ids or ["*"]
        histories = []
        for chronicle_id in targets:
            previous = existing_aliases.get(chronicle_id)
            if previous is None:
                previous = existing_aliases.get("*")
            histories.append(
                {
                    "id": str(
                        Uuid5.create(f"alias-history|invite|{context.invite_id}|{chronicle_id}")
                    ),
                    "householdId": context.household_id,
                    "chronicleId": chronicle_id,
                    "contributorId": contributor_id,
                    "previousAlias": previous,
                    "newAlias": context.selected_alias,
                    "sourceInviteId": context.invite_id,
                    "sourceFlagId": None,
                    "changedAt": context.now_iso,
                    "createdAt": context.now_iso,
                }
            )
        return histories

    @staticmethod
    def _build_response_document(
        updated_invite: dict[str, Any], selected_alias: str
    ) -> dict[str, Any]:
        response = copy.deepcopy(updated_invite)
        for field in (
            InviteToken.TOKEN_HASH_FIELD,
            "code",
            "token",
            "codeHash",
        ):
            response.pop(field, None)
        response["displayAlias"] = selected_alias
        return response

    async def _rollback(
        self,
        original_invite: dict[str, Any],
        invite_written: bool,
        original_contributor: dict[str, Any] | None,
        updated_contributor: dict[str, Any],
        contributor_written: bool,
        written_histories: list[dict[str, Any]],
    ) -> bool:
        all_restored = True
        for history in reversed(written_histories):
            history_id = read_string(history, "id")
            chronicle_id = read_string(history, "chronicleId")
            if not history_id or not history_id.strip():
                continue
            all_restored &= await self._retry(
                lambda history_id=history_id,
                chronicle_id=chronicle_id: self._documents.delete_async(
                    "aliasHistory", history_id, chronicle_id
                ),
                "delete alias history",
            )
        if contributor_written:
            all_restored &= await self._restore_contributor(
                original_contributor, updated_contributor
            )
        if invite_written:
            all_restored &= await self._retry(
                lambda: self._documents.upsert_async("invites", copy.deepcopy(original_invite)),
                "restore invite",
            )
        return all_restored

    async def _restore_contributor(
        self,
        original_contributor: dict[str, Any] | None,
        updated_contributor: dict[str, Any],
    ) -> bool:
        if original_contributor is not None:
            return await self._retry(
                lambda: self._documents.upsert_async(
                    "contributors", copy.deepcopy(original_contributor)
                ),
                "restore contributor",
            )
        contributor_id = read_string(updated_contributor, "id")
        household_id = read_string(updated_contributor, "householdId")
        if not contributor_id or not contributor_id.strip():
            return True
        return await self._retry(
            lambda: self._documents.delete_async("contributors", contributor_id, household_id),
            "delete new contributor",
        )

    async def _retry(self, action: Callable[[], Any], step: str) -> bool:
        for attempt in range(3):
            try:
                await action()
                return True
            except Exception as error:
                if attempt < 2:
                    self._log_warning("invite claim rollback step %s failed; retrying", step, error)
                    await asyncio.sleep(0.025 * (attempt + 1))
                else:
                    self._log_error(f"invite claim rollback step {step} failed", error)
                    return False
        return False

    async def _publish_events(
        self,
        context: _ClaimContext,
        contributor_id: str,
        existing_contributor: dict[str, Any] | None,
    ) -> None:
        existing_aliases = _normalize_aliases(
            existing_contributor.get("displayAlias") if existing_contributor is not None else None
        )
        from .events.domain import DomainEvent

        invite_claimed = DomainEvent(
            "invite.claimed",
            f"invites/{context.invite_id}",
            {
                "invite_id": context.invite_id,
                "household_id": context.household_id,
                "contributor_id": contributor_id,
                "role": context.role.display_name,
                "claimed_by": context.principal.user_id,
                "claimed_at": context.now_iso,
            },
            id=str(Uuid5.create(f"invite.claimed|{context.invite_id}")),
            time=context.now,
        )
        targets = context.chronicle_ids or ["*"]
        try:
            await self._events.publish_async(invite_claimed)
            for chronicle_id in targets:
                previous = existing_aliases.get(chronicle_id)
                if previous is None:
                    previous = existing_aliases.get("*")
                data: dict[str, Any] = {
                    "contributor_id": contributor_id,
                    "display_alias": context.selected_alias,
                    "household_id": context.household_id,
                    "invite_id": context.invite_id,
                }
                if previous is not None:
                    data["previous_alias"] = previous
                if chronicle_id == "*":
                    subject = f"contributors/{contributor_id}/aliases"
                else:
                    data["chronicle_id"] = chronicle_id
                    subject = f"contributors/{contributor_id}/aliases/{chronicle_id}"
                await self._events.publish_async(
                    DomainEvent(
                        "alias.updated",
                        subject,
                        data,
                        id=str(
                            Uuid5.create(f"alias.updated|invite|{context.invite_id}|{chronicle_id}")
                        ),
                        time=context.now,
                    )
                )
        except Exception as error:
            self._log_error(
                f"invite claim event publication failed invite={context.invite_id}",
                error,
            )

    def _log_warning(self, message: str, *args: object) -> None:
        if self._logger is not None:
            self._logger.warning(message, *args)

    def _log_error(self, message: str, error: Exception) -> None:
        if self._logger is not None:
            self._logger.error("%s: %s", message, error)
