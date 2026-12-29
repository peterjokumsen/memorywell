"""Server-authoritative BFF authorization based on stored memberships."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from memorywell_core.security import (
    AuthenticatedPrincipal,
    MemoryVisibility,
    MemoryWellRole,
)

from .models import (
    BffAccessDecision,
    BffMembership,
    is_deleted,
    read_non_empty,
    read_string,
)

_CONTRIBUTORS = "contributors"
_CHRONICLES = "chronicles"
_HOUSEHOLDS = "households"
_HOUSEHOLD_ID = "householdId"
_CHRONICLE_ID = "chronicleId"
_USER_ID = "userId"
_IDENTITY_PROVIDER = "identityProvider"
_CONTRIBUTOR_LOOKUP_FIELDS = (
    "id",
    "householdId",
    "userId",
    "identityProvider",
    "role",
    "isDeleted",
    "deletedAt",
)
_CHRONICLE_LOOKUP_FIELDS = ("id", "householdId", "isDeleted", "deletedAt")


@dataclass(frozen=True)
class _AuthorizedScope:
    household_id: str
    chronicle_id: str | None = None


def _scope_value_matches(authoritative: str | None, requested: str | None) -> bool:
    normalized = read_non_empty(requested)
    return normalized is None or (authoritative is not None and authoritative == normalized)


def _non_empty_allowed(requested: str | None) -> bool:
    return read_non_empty(requested) is None


@dataclass
class _AuthLookupCache:
    contributors_by_household: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    contributors_by_user: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    chronicles_by_id: dict[str, dict[str, Any] | None] = field(default_factory=dict)
    memberships_by_scope: dict[tuple[str, str, str], BffMembership | None] = field(
        default_factory=dict
    )
    resolved_memberships: dict[tuple[str, str], list[BffMembership]] = field(default_factory=dict)


class BffAuthorizationService:
    def __init__(self, store: Any, cache: _AuthLookupCache | None = None) -> None:
        self._store = store
        self._cache = cache or _AuthLookupCache()

    def request_scope(self) -> BffAuthorizationService:
        """Creates an isolated request-scoped cache; never share across requests."""
        return BffAuthorizationService(self._store, _AuthLookupCache())

    async def _list_contributors(
        self, filters: dict[str, str], by_user: bool
    ) -> list[dict[str, Any]]:
        value = next(iter(filters.values()))
        cache = (
            self._cache.contributors_by_user if by_user else self._cache.contributors_by_household
        )
        if value in cache:
            return cache[value]
        if hasattr(self._store, "list_projected_async"):
            documents = await self._store.list_projected_async(
                _CONTRIBUTORS, filters, _CONTRIBUTOR_LOOKUP_FIELDS
            )
        else:
            documents = await self._store.list_async(_CONTRIBUTORS, filters)
        cache[value] = documents
        return documents

    async def _find_chronicle_document(self, chronicle_id: str) -> dict[str, Any] | None:
        if chronicle_id in self._cache.chronicles_by_id:
            return self._cache.chronicles_by_id[chronicle_id]
        if hasattr(self._store, "find_projected_async"):
            document = await self._store.find_projected_async(
                _CHRONICLES, chronicle_id, None, _CHRONICLE_LOOKUP_FIELDS
            )
        else:
            document = await self._store.find_async(_CHRONICLES, chronicle_id, None)
        self._cache.chronicles_by_id[chronicle_id] = document
        return document

    async def authorize_async(
        self,
        principal: AuthenticatedPrincipal | None,
        entity: str,
        method: str,
        household_id: str | None,
        document: Mapping[str, Any] | None,
        chronicle_id: str | None = None,
    ) -> BffAccessDecision:
        if principal is None:
            return BffAccessDecision.unauthorized()
        scope, valid = await self._resolve_authoritative_scope(
            entity, household_id, chronicle_id, document
        )
        if not valid or scope is None:
            return BffAccessDecision.forbidden()
        membership = await self.find_membership_async(principal, scope.household_id)
        if membership is None:
            return BffAccessDecision.forbidden()
        role = membership.role
        read = method == "GET"
        if not self._is_operation_allowed(entity, read, role):
            return BffAccessDecision.forbidden()
        if entity == "memories" and not await self._is_memory_operation_allowed(
            role, read, scope.household_id, membership, document
        ):
            return BffAccessDecision.forbidden()
        return BffAccessDecision.allow(role)

    async def can_read_document_async(
        self,
        principal: AuthenticatedPrincipal | None,
        entity: str,
        document: Mapping[str, Any],
    ) -> bool:
        decision = await self.authorize_async(principal, entity, "GET", None, document)
        return decision.allowed

    async def resolve_memberships_async(
        self, principal: AuthenticatedPrincipal
    ) -> list[BffMembership]:
        scope_key = (principal.user_id, principal.identity_provider.lower())
        if scope_key in self._cache.resolved_memberships:
            return list(self._cache.resolved_memberships[scope_key])
        contributors = await self._list_contributors({_USER_ID: principal.user_id}, by_user=True)
        grouped: dict[str, list[BffMembership]] = {}
        for contributor in contributors:
            if not self._is_active_contributor(principal, contributor):
                continue
            membership = self._try_build_membership(contributor)
            if membership is None:
                continue
            grouped.setdefault(membership.household_id, []).append(membership)
        resolved: list[BffMembership] = []
        for group in grouped.values():
            unique = []
            seen: set[str] = set()
            for membership in group:
                if membership.contributor_id in seen:
                    continue
                seen.add(membership.contributor_id)
                unique.append(membership)
            if len(unique) == 1:
                resolved.append(unique[0])
        resolved.sort(key=lambda membership: membership.household_id)
        self._cache.resolved_memberships[scope_key] = resolved
        return list(resolved)

    async def find_membership_async(
        self, principal: AuthenticatedPrincipal, household_id: str | None
    ) -> BffMembership | None:
        if not household_id or not household_id.strip():
            return None
        scope_key = (household_id, principal.user_id, principal.identity_provider.lower())
        if scope_key in self._cache.memberships_by_scope:
            return self._cache.memberships_by_scope[scope_key]
        contributors = await self._list_contributors({_HOUSEHOLD_ID: household_id}, by_user=False)
        matches: list[BffMembership] = []
        seen: set[str] = set()
        for contributor in contributors:
            if not self._is_active_contributor(principal, contributor):
                continue
            membership = self._try_build_membership(contributor)
            if membership is None or membership.contributor_id in seen:
                continue
            seen.add(membership.contributor_id)
            matches.append(membership)
        result = matches[0] if len(matches) == 1 else None
        self._cache.memberships_by_scope[scope_key] = result
        return result

    async def resolve_household_id_for_query_async(
        self, household_id: str | None, chronicle_id: str | None
    ) -> str | None:
        if household_id and household_id.strip():
            return household_id
        if not chronicle_id or not chronicle_id.strip():
            return None
        chronicle = await self._find_chronicle_document(chronicle_id)
        return read_string(chronicle, _HOUSEHOLD_ID)

    async def _resolve_authoritative_scope(
        self,
        entity: str,
        requested_household_id: str | None,
        requested_chronicle_id: str | None,
        document: Mapping[str, Any] | None,
    ) -> tuple[_AuthorizedScope | None, bool]:
        if document is None:
            return await self._resolve_scope_from_requested_ids(
                entity, requested_household_id, requested_chronicle_id
            )
        document_household_id = read_string(document, _HOUSEHOLD_ID)
        document_chronicle_id = read_string(document, _CHRONICLE_ID)
        document_id = read_string(document, "id")
        if not self._has_authoritative_scope(
            entity, document_household_id, document_chronicle_id, document_id
        ):
            return await self._resolve_submitted_scope(
                entity,
                document_id,
                requested_household_id,
                requested_chronicle_id,
            )
        if entity == _HOUSEHOLDS:
            return self._resolve_household_document_scope(
                document_household_id,
                document_id,
                requested_household_id,
                requested_chronicle_id,
            )
        if entity == _CHRONICLES:
            return self._resolve_chronicle_document_scope(
                document_household_id,
                document_id,
                document_chronicle_id,
                requested_household_id,
                requested_chronicle_id,
            )
        return await self._resolve_child_document_scope(
            document_household_id,
            document_chronicle_id,
            requested_household_id,
            requested_chronicle_id,
        )

    @staticmethod
    def _has_authoritative_scope(
        entity: str,
        document_household_id: str | None,
        document_chronicle_id: str | None,
        document_id: str | None,
    ) -> bool:
        if document_household_id and document_household_id.strip():
            return True
        if document_chronicle_id and document_chronicle_id.strip():
            return True
        return entity == _HOUSEHOLDS and bool(document_id and document_id.strip())

    async def _resolve_submitted_scope(
        self,
        entity: str,
        document_id: str | None,
        requested_household_id: str | None,
        requested_chronicle_id: str | None,
    ) -> tuple[_AuthorizedScope | None, bool]:
        if document_id is not None:
            return (None, False)
        return await self._resolve_scope_from_requested_ids(
            entity, requested_household_id, requested_chronicle_id
        )

    @staticmethod
    def _resolve_household_document_scope(
        document_household_id: str | None,
        document_id: str | None,
        requested_household_id: str | None,
        requested_chronicle_id: str | None,
    ) -> tuple[_AuthorizedScope | None, bool]:
        scope_id = document_id if document_id is not None else document_household_id
        if (
            not scope_id
            or not scope_id.strip()
            or not _scope_value_matches(scope_id, requested_household_id)
            or not _non_empty_allowed(requested_chronicle_id)
        ):
            return (None, False)
        return (_AuthorizedScope(scope_id), True)

    @staticmethod
    def _resolve_chronicle_document_scope(
        document_household_id: str | None,
        document_id: str | None,
        document_chronicle_id: str | None,
        requested_household_id: str | None,
        requested_chronicle_id: str | None,
    ) -> tuple[_AuthorizedScope | None, bool]:
        if (
            not document_household_id
            or not document_household_id.strip()
            or not _scope_value_matches(document_household_id, requested_household_id)
            or not _scope_value_matches(
                document_id if document_id is not None else document_chronicle_id,
                requested_chronicle_id,
            )
        ):
            return (None, False)
        return (_AuthorizedScope(document_household_id), True)

    async def _resolve_child_document_scope(
        self,
        document_household_id: str | None,
        document_chronicle_id: str | None,
        requested_household_id: str | None,
        requested_chronicle_id: str | None,
    ) -> tuple[_AuthorizedScope | None, bool]:
        chronicle_household_id = await self._resolve_chronicle_household(document_chronicle_id)
        if document_chronicle_id is not None and chronicle_household_id is None:
            return (None, False)
        household_id = (
            document_household_id
            if document_household_id and document_household_id.strip()
            else chronicle_household_id
        )
        if (
            not household_id
            or not household_id.strip()
            or self._has_household_mismatch(document_household_id, chronicle_household_id)
        ):
            return (None, False)
        if not (
            _scope_value_matches(household_id, requested_household_id)
            and _scope_value_matches(document_chronicle_id, requested_chronicle_id)
        ):
            return (None, False)
        return (_AuthorizedScope(household_id, document_chronicle_id), True)

    @staticmethod
    def _has_household_mismatch(
        document_household_id: str | None, chronicle_household_id: str | None
    ) -> bool:
        return (
            document_household_id is not None
            and bool(document_household_id.strip())
            and chronicle_household_id is not None
            and document_household_id != chronicle_household_id
        )

    async def _resolve_scope_from_requested_ids(
        self,
        entity: str,
        requested_household_id: str | None,
        requested_chronicle_id: str | None,
    ) -> tuple[_AuthorizedScope | None, bool]:
        household_id = read_non_empty(requested_household_id)
        chronicle_id = read_non_empty(requested_chronicle_id)
        if entity == _HOUSEHOLDS:
            if household_id is None or chronicle_id is not None:
                return (None, False)
            return (_AuthorizedScope(household_id), True)
        if chronicle_id is not None:
            chronicle_household_id = await self._resolve_chronicle_household(chronicle_id)
            if chronicle_household_id is None:
                return (None, False)
            if household_id is not None and household_id != chronicle_household_id:
                return (None, False)
            household_id = chronicle_household_id
        if household_id is None:
            return (None, False)
        return (_AuthorizedScope(household_id, chronicle_id), True)

    async def _resolve_chronicle_household(self, chronicle_id: str | None) -> str | None:
        if chronicle_id is None or not chronicle_id.strip():
            return None
        chronicle = await self._find_chronicle_document(chronicle_id)
        if chronicle is None or is_deleted(chronicle):
            return None
        return read_non_empty(read_string(chronicle, _HOUSEHOLD_ID))

    @staticmethod
    def _is_operation_allowed(entity: str, read: bool, role: MemoryWellRole) -> bool:
        if entity == "flags":
            return role is MemoryWellRole.OWNER
        if read:
            return role in {
                MemoryWellRole.OWNER,
                MemoryWellRole.FULL_CONTRIBUTOR,
                MemoryWellRole.OBSERVER,
            }
        if entity in {_HOUSEHOLDS, _CHRONICLES, _CONTRIBUTORS, "invites"}:
            return role is MemoryWellRole.OWNER
        if entity in {"memories", "transcripts", "prompts", "aliasHistory", "uploads"}:
            return role in {MemoryWellRole.OWNER, MemoryWellRole.FULL_CONTRIBUTOR}
        return False

    async def _is_memory_operation_allowed(
        self,
        role: MemoryWellRole,
        read: bool,
        target_household_id: str | None,
        membership: BffMembership,
        document: Mapping[str, Any] | None,
    ) -> bool:
        if document is None:
            return True
        contributor_id = read_string(document, "contributorId")
        is_author = self._is_principal_contributor(contributor_id, membership)
        if not read:
            return role is not MemoryWellRole.FULL_CONTRIBUTOR or is_author
        if role not in {
            MemoryWellRole.OWNER,
            MemoryWellRole.FULL_CONTRIBUTOR,
            MemoryWellRole.OBSERVER,
        }:
            return False
        private_value = document.get("isPrivate")
        is_private = private_value if isinstance(private_value, bool) else False
        if not is_private:
            return True
        if role is MemoryWellRole.OBSERVER:
            return False
        if role is MemoryWellRole.FULL_CONTRIBUTOR:
            return is_author
        if is_author:
            return True
        author_is_owner = await self._is_contributor_owner(target_household_id, contributor_id)
        return MemoryVisibility.can_view(is_private, role, False, author_is_owner)

    async def _is_contributor_owner(
        self, target_household_id: str | None, contributor_id: str | None
    ) -> bool | None:
        if (
            contributor_id is None
            or not contributor_id.strip()
            or target_household_id is None
            or not target_household_id.strip()
        ):
            return None
        author = await self._find_contributor(target_household_id, contributor_id)
        if author is None:
            return None
        return MemoryWellRole.parse(read_string(author, "role")) is MemoryWellRole.OWNER

    async def _find_contributor(
        self, household_id: str, contributor_id: str
    ) -> Mapping[str, Any] | None:
        contributors = await self._list_contributors({_HOUSEHOLD_ID: household_id}, by_user=False)
        for candidate in contributors:
            if is_deleted(candidate):
                continue
            candidate_id = read_string(candidate, "id")
            user_id = read_string(candidate, _USER_ID)
            if (candidate_id is not None and candidate_id.lower() == contributor_id.lower()) or (
                user_id is not None and user_id.lower() == contributor_id.lower()
            ):
                return candidate
        return None

    @staticmethod
    def _is_principal_contributor(contributor_id: str | None, membership: BffMembership) -> bool:
        if contributor_id is None or not contributor_id.strip():
            return False
        return (
            contributor_id.lower() == membership.contributor_id.lower()
            or contributor_id == membership.user_id
        )

    @staticmethod
    def _is_active_contributor(
        principal: AuthenticatedPrincipal, contributor: Mapping[str, Any]
    ) -> bool:
        if is_deleted(contributor):
            return False
        user_id = read_string(contributor, _USER_ID)
        if user_id is None or user_id != principal.user_id:
            return False
        provider = read_string(contributor, _IDENTITY_PROVIDER)
        return (
            provider is None
            or not provider.strip()
            or provider.lower() == principal.identity_provider.lower()
        )

    @staticmethod
    def _try_build_membership(
        contributor: Mapping[str, Any],
    ) -> BffMembership | None:
        household_id = read_string(contributor, _HOUSEHOLD_ID)
        contributor_id = read_string(contributor, "id")
        user_id = read_string(contributor, _USER_ID)
        role = MemoryWellRole.parse(read_string(contributor, "role"))
        if (
            not household_id
            or not household_id.strip()
            or not contributor_id
            or not contributor_id.strip()
            or not user_id
            or not user_id.strip()
            or role is None
        ):
            return None
        return BffMembership(household_id, contributor_id, user_id, role)
