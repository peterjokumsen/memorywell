"""BFF entity CRUD routes, setup fencing, invites, memories and paging."""

from __future__ import annotations

import asyncio
import copy
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from memorywell_core.invites import InviteToken
from memorywell_core.persistence import Uuid5
from memorywell_core.security import AuthenticatedPrincipal, MemoryWellRole
from memorywell_core.time_util import utc_now

from .authorization import BffAuthorizationService
from .instance_owner import (
    BffInstanceOwnerService,
    OwnerInitializationStart,
    OwnerInitializationStatus,
)
from .models import (
    BffEntities,
    BffResult,
    EntityDefinition,
    MemoryCollectionQuery,
    MemoryQueryVisibility,
    is_deleted,
    memory_timestamp,
    parse_memory_filter_time,
    read_bool,
    read_string,
    utc_now_string,
)

_FILTER_FIELDS = ("householdId", "chronicleId", "contributorId")
_INVITE_PROFILES = {
    "tokenHash",
    "codeHash",
    "code",
    "token",
    "claimedAt",
    "claimedBy",
    "contributorId",
    "updatedAt",
}
_SETUP_NO_CHANGES = "We could not create the initial household. No changes were kept."
_SETUP_REPAIR = "We could not create the initial household. Some changes may need operator repair."
_SETUP_CLAIM_CHANGED = (
    "Owner initialization changed or was recovered. Existing changes were preserved."
)
_CONCURRENT_UPDATE_CONFLICT = (
    "That change conflicts with concurrent updates. Please refresh and try again."
)


class _SetupWriteStatus(Enum):
    WRITTEN = "written"
    NOT_WRITTEN = "not_written"
    UNCERTAIN = "uncertain"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class _SetupWriteResult:
    status: _SetupWriteStatus
    version: str | None = None


class _SetupRollbackStatus(Enum):
    ROLLED_BACK = "rolled_back"
    COMPLETED = "completed"
    NOT_OWNED = "not_owned"
    INCOMPLETE = "incomplete"
    UNCERTAIN = "uncertain"


@dataclass
class _InitialSetupContext:
    principal: AuthenticatedPrincipal
    start: OwnerInitializationStart
    created: dict[str, Any]
    response: dict[str, Any]
    contributor: dict[str, Any]
    household_id: str
    contributor_id: str
    operation_id: str


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


def _copy_fields(source: Mapping[str, Any], excluded: set[str]) -> dict[str, Any]:
    return {key: copy.deepcopy(value) for key, value in source.items() if key not in excluded}


class BffCrudService:
    def __init__(
        self,
        store: Any,
        authorization: BffAuthorizationService | None = None,
        memory_writer: Any | None = None,
        owners: BffInstanceOwnerService | None = None,
    ) -> None:
        self.store = store
        self._authorization = authorization or BffAuthorizationService(store)
        self._memory_writer = memory_writer
        self._owners = owners or BffInstanceOwnerService(store)

    async def collection_async(
        self,
        principal: AuthenticatedPrincipal | None,
        entity_name: str,
        method: str,
        query: Mapping[str, str],
        body: dict[str, Any] | None,
    ) -> BffResult:
        if method == "OPTIONS":
            return BffResult(204)
        if not self.store.is_configured:
            return BffResult.text(503, "Cosmos not configured")
        if principal is None:
            return BffResult.text(401, "Unauthorized")
        entity = BffEntities.get(entity_name)
        authorization = self._authorization.request_scope()
        if method == "GET":
            return await self._get_collection_async(principal, entity, query, authorization)
        if entity_name == "households" and method == "POST":
            return await self._create_initial_household_async(principal, body)
        return await self._route_collection_write_async(
            principal, entity_name, method, query, body, entity, authorization
        )

    async def _route_collection_write_async(
        self,
        principal: AuthenticatedPrincipal,
        entity_name: str,
        method: str,
        query: Mapping[str, str],
        body: dict[str, Any] | None,
        entity: EntityDefinition,
        authorization: BffAuthorizationService,
    ) -> BffResult:
        validation = self._validate_required_fields(entity, body)
        if validation is not None:
            return validation
        decision = await authorization.authorize_async(
            principal,
            entity_name,
            method,
            query.get("householdId"),
            body,
            query.get("chronicleId"),
        )
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        if entity_name == "memories" and method == "POST":
            return await self._create_memory_collection_async(principal, body, decision.role)
        if entity_name == "invites" and method == "POST":
            return await self._create_invite_async(principal, body)
        created = self._build_created_document(entity, body)
        await self.store.upsert_async(entity_name, created)
        return BffResult.json_result(201, _dumps(created))

    async def _create_memory_collection_async(
        self,
        principal: AuthenticatedPrincipal,
        body: dict[str, Any] | None,
        role: MemoryWellRole | None,
    ) -> BffResult:
        if self._memory_writer is None:
            return BffResult.text(503, "Memory writer not configured")
        return await self._create_memory_async(principal, body, role, self._memory_writer)

    async def item_async(
        self,
        principal: AuthenticatedPrincipal | None,
        entity_name: str,
        document_id: str,
        method: str,
        query: Mapping[str, str],
        body: dict[str, Any] | None,
    ) -> BffResult:
        if method == "OPTIONS":
            return BffResult(204)
        if not self.store.is_configured:
            return BffResult.text(503, "Cosmos not configured")
        if principal is None:
            return BffResult.text(401, "Unauthorized")
        entity = BffEntities.get(entity_name)
        household_id = query.get("householdId")
        chronicle_id = query.get("chronicleId")
        authorization = self._authorization.request_scope()
        if method == "GET":
            return await self._get_item_async(
                principal,
                entity,
                entity_name,
                document_id,
                household_id,
                chronicle_id,
                query,
                authorization,
            )
        return await self._mutate_item_async(
            principal,
            entity,
            entity_name,
            document_id,
            method,
            household_id,
            chronicle_id,
            body,
            authorization,
        )

    async def _mutate_item_async(
        self,
        principal: AuthenticatedPrincipal,
        entity: EntityDefinition,
        entity_name: str,
        document_id: str,
        method: str,
        household_id: str | None,
        chronicle_id: str | None,
        body: dict[str, Any] | None,
        authorization: BffAuthorizationService,
    ) -> BffResult:
        if entity_name in {"memories", "contributors"}:
            result, handled = await self._mutate_item_conditional_async(
                principal,
                entity,
                entity_name,
                document_id,
                method,
                household_id,
                chronicle_id,
                body,
                authorization,
            )
            if handled:
                return result
        partition_key = _item_partition_key(entity, document_id, household_id, chronicle_id)
        existing = await self.store.find_async(entity_name, document_id, partition_key)
        if existing is None:
            return await self._missing_item_async(
                principal, entity_name, method, household_id, body, authorization
            )
        decision = await authorization.authorize_async(
            principal, entity_name, method, household_id, existing, chronicle_id
        )
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        if method == "DELETE":
            return await self._delete_item_async(entity_name, existing)
        payload = body if body is not None else {}
        body_result = await self._authorize_body_async(
            principal, entity_name, method, existing, payload, decision.role, authorization
        )
        if body_result is not None:
            return body_result
        if method == "PUT":
            return await self._put_item_async(entity_name, document_id, entity, payload, existing)
        self._apply_patch_fields(existing, payload, entity_name)
        await self.store.upsert_async(entity_name, existing)
        response = (
            self._sanitize_invite_document(existing) if entity_name == "invites" else existing
        )
        return BffResult.json_result(200, _dumps(response))

    async def _conditional_mutation_candidate(
        self,
        principal: AuthenticatedPrincipal,
        entity: EntityDefinition,
        entity_name: str,
        document_id: str,
        method: str,
        household_id: str | None,
        chronicle_id: str | None,
        body: dict[str, Any] | None,
        existing: dict[str, Any],
        authorization: BffAuthorizationService,
    ) -> BffResult | dict[str, Any]:
        decision = await authorization.authorize_async(
            principal, entity_name, method, household_id, existing, chronicle_id
        )
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        if method == "DELETE":
            candidate = copy.deepcopy(existing)
            candidate["deletedAt"] = utc_now_string()
            candidate["isDeleted"] = True
            candidate.pop("_etag", None)
            return candidate
        payload = copy.deepcopy(body) if body is not None else {}
        body_result = await self._authorize_body_async(
            principal, entity_name, method, existing, payload, decision.role, authorization
        )
        if body_result is not None:
            return body_result
        if method == "PUT":
            candidate = self._replacement_document(
                entity_name, document_id, entity, payload, existing
            )
        else:
            candidate = copy.deepcopy(existing)
            self._apply_patch_fields(candidate, payload, entity_name)
        candidate.pop("_etag", None)
        return candidate

    def _conditional_mutation_response(
        self, entity_name: str, method: str, document: dict[str, Any]
    ) -> BffResult:
        if method == "DELETE":
            return BffResult(204)
        response = (
            self._sanitize_invite_document(document) if entity_name == "invites" else document
        )
        return BffResult.json_result(200, _dumps(response))

    async def _mutate_item_conditional_async(
        self,
        principal: AuthenticatedPrincipal,
        entity: EntityDefinition,
        entity_name: str,
        document_id: str,
        method: str,
        household_id: str | None,
        chronicle_id: str | None,
        body: dict[str, Any] | None,
        authorization: BffAuthorizationService,
    ) -> tuple[BffResult, bool]:
        partition_key = _item_partition_key(entity, document_id, household_id, chronicle_id)
        for attempt in range(1, 6):
            current = await self.store.find_versioned_async(entity_name, document_id, partition_key)
            if current is None:
                return (
                    await self._missing_item_async(
                        principal, entity_name, method, household_id, body, authorization
                    ),
                    True,
                )
            if not current.version.strip():
                return BffResult.text(500, "Conditional updates are unavailable."), False
            candidate = await self._conditional_mutation_candidate(
                principal,
                entity,
                entity_name,
                document_id,
                method,
                household_id,
                chronicle_id,
                body,
                copy.deepcopy(current.document),
                authorization,
            )
            if isinstance(candidate, BffResult):
                return candidate, True
            replaced = await self.store.replace_if_version_async(
                entity_name, candidate, current.version
            )
            if replaced is not None:
                return (
                    self._conditional_mutation_response(entity_name, method, replaced.document),
                    True,
                )
            if attempt < 5:
                await asyncio.sleep(0.01 * attempt)
        return BffResult.text(409, _CONCURRENT_UPDATE_CONFLICT), True

    @staticmethod
    def _apply_patch_fields(
        existing: dict[str, Any], payload: Mapping[str, Any], entity_name: str
    ) -> None:
        for key, value in payload.items():
            if key in {"id", "createdAt"}:
                continue
            if entity_name == "invites" and key in _INVITE_PROFILES:
                continue
            existing[key] = copy.deepcopy(value)

    async def _create_initial_household_async(
        self,
        principal: AuthenticatedPrincipal,
        body: dict[str, Any] | None,
    ) -> BffResult:
        entity = BffEntities.get("households")
        validation = self._validate_required_fields(entity, body)
        if validation is not None:
            return validation
        start = await self._owners.try_start_initialization_async(principal)
        if not start.started:
            return BffResult.text(start.status_code, start.message)
        created = self._build_created_document(entity, body)
        household_id = read_string(created, "id") or ""
        contributor_id = str(Uuid5.create(f"contributor|{household_id}|{principal.user_id}"))
        contributor = self._build_initial_owner_contributor(principal, household_id, contributor_id)
        operation_id = uuid.uuid4().hex
        self._mark_setup_document(created, operation_id, start)
        self._mark_setup_document(contributor, operation_id, start)
        response = copy.deepcopy(created)
        response.pop("setupOperationId", None)
        response.pop("setupOwnerVersion", None)
        context = _InitialSetupContext(
            principal,
            start,
            created,
            response,
            contributor,
            household_id,
            contributor_id,
            operation_id,
        )
        return await self._execute_initial_setup_async(context)

    @staticmethod
    def _build_initial_owner_contributor(
        principal: AuthenticatedPrincipal, household_id: str, contributor_id: str
    ) -> dict[str, Any]:
        now = utc_now_string()
        return {
            "id": contributor_id,
            "householdId": household_id,
            "userId": principal.user_id,
            "identityProvider": principal.identity_provider,
            "name": principal.user_details if principal.user_details.strip() else principal.user_id,
            "role": MemoryWellRole.OWNER.display_name,
            "status": "active",
            "createdAt": now,
            "updatedAt": now,
        }

    async def _execute_initial_setup_async(self, context: _InitialSetupContext) -> BffResult:
        household_write: _SetupWriteResult | None = None
        contributor_write: _SetupWriteResult | None = None
        try:
            claim_result = await self._ensure_active_claim_async(
                context.principal, context.start, None, None
            )
            if claim_result is not None:
                return claim_result
            household_write = await self._run_household_write_async(context)
            failure = await self._household_write_failure_async(context, household_write)
            if failure is not None:
                return failure
            claim_result = await self._ensure_active_claim_async(
                context.principal,
                context.start,
                context.household_id,
                context.contributor_id,
            )
            if claim_result is not None:
                return claim_result
            contributor_write = await self._run_contributor_write_async(context, household_write)
            failure = await self._contributor_write_failure_async(
                context, household_write, contributor_write
            )
            if failure is not None:
                return failure
            return await self._complete_initial_setup_async(
                context, household_write, contributor_write
            )
        except asyncio.CancelledError:
            await self._rollback_initial_household_async(
                context, household_write, contributor_write
            )
            raise
        except Exception:
            return await self._rollback_failure_result_async(
                context, household_write, contributor_write
            )

    async def _run_household_write_async(self, context: _InitialSetupContext) -> _SetupWriteResult:
        try:
            return await self._write_setup_document_async(
                "households",
                context.created,
                context.household_id,
                context.household_id,
                context.operation_id,
            )
        except asyncio.CancelledError:
            write = await self._reconcile_setup_document_async(
                "households",
                context.household_id,
                context.household_id,
                context.operation_id,
            )
            await self._rollback_initial_household_async(context, write, None)
            raise

    async def _run_contributor_write_async(
        self, context: _InitialSetupContext, household_write: _SetupWriteResult
    ) -> _SetupWriteResult:
        try:
            return await self._write_setup_document_async(
                "contributors",
                context.contributor,
                context.contributor_id,
                context.household_id,
                context.operation_id,
            )
        except asyncio.CancelledError:
            write = await self._reconcile_setup_document_async(
                "contributors",
                context.contributor_id,
                context.household_id,
                context.operation_id,
            )
            await self._rollback_initial_household_async(context, household_write, write)
            raise

    async def _ensure_active_claim_async(
        self,
        principal: AuthenticatedPrincipal,
        start: OwnerInitializationStart,
        household_id: str | None,
        contributor_id: str | None,
    ) -> BffResult | None:
        claim = await self._owners.inspect_claim_async(
            principal, start, household_id, contributor_id
        )
        if claim is OwnerInitializationStatus.ACTIVE:
            return None
        return self._non_active_claim_result(claim)

    async def _household_write_failure_async(
        self, context: _InitialSetupContext, write: _SetupWriteResult
    ) -> BffResult | None:
        if write.status is _SetupWriteStatus.NOT_WRITTEN:
            return await self._rollback_failure_result_async(context, write, None)
        if write.status is not _SetupWriteStatus.WRITTEN:
            return self._setup_write_failure_result(write.status)
        return None

    async def _contributor_write_failure_async(
        self,
        context: _InitialSetupContext,
        household_write: _SetupWriteResult,
        contributor_write: _SetupWriteResult,
    ) -> BffResult | None:
        if contributor_write.status is _SetupWriteStatus.NOT_WRITTEN:
            return await self._rollback_failure_result_async(
                context, household_write, contributor_write
            )
        if contributor_write.status is not _SetupWriteStatus.WRITTEN:
            return self._setup_write_failure_result(contributor_write.status)
        return None

    async def _complete_initial_setup_async(
        self,
        context: _InitialSetupContext,
        household_write: _SetupWriteResult,
        contributor_write: _SetupWriteResult,
    ) -> BffResult:
        completion = await self._owners.try_complete_initialization_async(
            context.principal,
            context.start,
            context.household_id,
            context.contributor_id,
        )
        if completion is OwnerInitializationStatus.COMPLETED:
            return BffResult.json_result(201, _dumps(context.response))
        if completion is OwnerInitializationStatus.UNCERTAIN:
            return BffResult.text(500, _SETUP_REPAIR)
        if completion is OwnerInitializationStatus.CLAIM_LOST:
            return BffResult.text(409, _SETUP_CLAIM_CHANGED)
        return await self._rollback_failure_result_async(
            context, household_write, contributor_write
        )

    @staticmethod
    def _non_active_claim_result(status: OwnerInitializationStatus) -> BffResult:
        if status is OwnerInitializationStatus.UNCERTAIN:
            return BffResult.text(500, _SETUP_REPAIR)
        return BffResult.text(409, _SETUP_CLAIM_CHANGED)

    @staticmethod
    def _setup_write_failure_result(status: _SetupWriteStatus) -> BffResult:
        if status is _SetupWriteStatus.UNCERTAIN:
            return BffResult.text(500, _SETUP_REPAIR)
        return BffResult.text(409, _SETUP_CLAIM_CHANGED)

    async def _rollback_failure_result_async(
        self,
        context: _InitialSetupContext,
        household_write: _SetupWriteResult | None,
        contributor_write: _SetupWriteResult | None,
    ) -> BffResult:
        rollback = await self._rollback_initial_household_async(
            context, household_write, contributor_write
        )
        if rollback is _SetupRollbackStatus.COMPLETED:
            return BffResult.json_result(201, _dumps(context.response))
        if rollback is _SetupRollbackStatus.ROLLED_BACK:
            return BffResult.text(500, _SETUP_NO_CHANGES)
        if rollback is _SetupRollbackStatus.NOT_OWNED:
            return BffResult.text(409, _SETUP_CLAIM_CHANGED)
        return BffResult.text(500, _SETUP_REPAIR)

    async def _rollback_initial_household_async(
        self,
        context: _InitialSetupContext,
        household_write: _SetupWriteResult | None,
        contributor_write: _SetupWriteResult | None,
    ) -> _SetupRollbackStatus:
        owner_rollback = await self._owners.try_rollback_initialization_async(
            context.principal,
            context.start,
            context.household_id,
            context.contributor_id,
        )
        if owner_rollback is OwnerInitializationStatus.COMPLETED:
            return _SetupRollbackStatus.COMPLETED
        if owner_rollback is OwnerInitializationStatus.UNCERTAIN:
            return _SetupRollbackStatus.UNCERTAIN
        if owner_rollback is not OwnerInitializationStatus.ROLLED_BACK:
            return _SetupRollbackStatus.NOT_OWNED
        contributor_removed = True
        if contributor_write is not None and contributor_write.status is _SetupWriteStatus.WRITTEN:
            contributor_removed = await self._delete_operation_document_async(
                "contributors",
                context.contributor_id,
                context.household_id,
                context.operation_id,
                contributor_write.version,
            )
        household_removed = True
        if household_write is not None and household_write.status is _SetupWriteStatus.WRITTEN:
            household_removed = await self._delete_operation_document_async(
                "households",
                context.household_id,
                context.household_id,
                context.operation_id,
                household_write.version,
            )
        return (
            _SetupRollbackStatus.ROLLED_BACK
            if contributor_removed and household_removed
            else _SetupRollbackStatus.INCOMPLETE
        )

    async def _write_setup_document_async(
        self,
        entity: str,
        document: dict[str, Any],
        document_id: str,
        partition_key: str,
        operation_id: str,
    ) -> _SetupWriteResult:
        try:
            await self.store.upsert_async(entity, document)
        except Exception:
            return await self._reconcile_setup_document_async(
                entity, document_id, partition_key, operation_id
            )
        try:
            current = await self.store.find_versioned_async(entity, document_id, partition_key)
        except Exception:
            return _SetupWriteResult(_SetupWriteStatus.WRITTEN)
        if current is None:
            return _SetupWriteResult(_SetupWriteStatus.WRITTEN)
        if not self._matches_setup_operation(current.document, operation_id):
            return _SetupWriteResult(_SetupWriteStatus.CONFLICT)
        return _SetupWriteResult(_SetupWriteStatus.WRITTEN, current.version)

    async def _reconcile_setup_document_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str,
        operation_id: str,
    ) -> _SetupWriteResult:
        try:
            current = await self.store.find_versioned_async(entity, document_id, partition_key)
        except Exception:
            return _SetupWriteResult(_SetupWriteStatus.UNCERTAIN)
        if current is None:
            return _SetupWriteResult(_SetupWriteStatus.NOT_WRITTEN)
        if not self._matches_setup_operation(current.document, operation_id):
            return _SetupWriteResult(_SetupWriteStatus.CONFLICT)
        return _SetupWriteResult(_SetupWriteStatus.WRITTEN, current.version)

    async def _delete_operation_document_async(
        self,
        entity: str,
        document_id: str,
        partition_key: str,
        operation_id: str,
        expected_version: str | None,
    ) -> bool:
        if expected_version is None or not expected_version.strip():
            return False
        try:
            current = await self.store.find_versioned_async(entity, document_id, partition_key)
        except Exception:
            return False
        if current is None:
            return True
        if (
            not self._matches_setup_operation(current.document, operation_id)
            or current.version != expected_version
        ):
            return False
        try:
            return bool(
                await self.store.delete_if_version_async(
                    entity, document_id, partition_key, current.version
                )
            )
        except Exception:
            return False

    @staticmethod
    def _mark_setup_document(
        document: dict[str, Any],
        operation_id: str,
        start: OwnerInitializationStart,
    ) -> None:
        document["setupOperationId"] = operation_id
        document["setupOwnerVersion"] = start.owner_version

    @staticmethod
    def _matches_setup_operation(document: Mapping[str, Any], operation_id: str) -> bool:
        return read_string(document, "setupOperationId") == operation_id

    async def _create_invite_async(
        self, principal: AuthenticatedPrincipal, body: dict[str, Any] | None
    ) -> BffResult:
        payload = body if body is not None else {}
        role_raw = payload.get("role") if isinstance(payload.get("role"), str) else None
        role = (
            MemoryWellRole.FULL_CONTRIBUTOR
            if role_raw is None or not role_raw.strip()
            else MemoryWellRole.parse(role_raw)
        )
        if role is None:
            return BffResult.text(400, "Invalid role")
        expires_raw = (
            payload.get("expiresAt") if isinstance(payload.get("expiresAt"), str) else None
        )
        ok, _expires_at, normalized = InviteToken.try_resolve_expiry(expires_raw, utc_now())
        if not ok:
            return BffResult.text(400, "Invalid expiresAt")
        created: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "createdAt": utc_now_string(),
            "householdId": copy.deepcopy(payload.get("householdId")),
            "status": "pending",
            "role": role.display_name,
            "expiresAt": normalized,
            "createdBy": principal.user_id,
        }
        excluded = {
            "id",
            "createdAt",
            "householdId",
            "status",
            "role",
            "expiresAt",
            "createdBy",
            *_INVITE_PROFILES,
        }
        created.update(_copy_fields(payload, excluded))
        if isinstance(created.get("canonicalRelation"), str):
            created["canonicalRelation"] = created["canonicalRelation"].strip()
        if isinstance(created.get("displayAlias"), str):
            display_alias = created["displayAlias"].strip()
            if not display_alias:
                created.pop("displayAlias", None)
            else:
                created["displayAlias"] = display_alias
        token = InviteToken.generate()
        created["tokenHash"] = InviteToken.hash(token)
        await self.store.upsert_async("invites", created)
        response = self._sanitize_invite_document(created)
        response["token"] = token
        return BffResult.json_result(201, _dumps(response))

    @staticmethod
    def _sanitize_invite_document(document: dict[str, Any]) -> dict[str, Any]:
        sanitized = copy.deepcopy(document)
        for field in ("tokenHash", "codeHash", "code", "token"):
            sanitized.pop(field, None)
        return sanitized

    async def _create_memory_async(
        self,
        principal: AuthenticatedPrincipal,
        body: dict[str, Any] | None,
        role: MemoryWellRole | None,
        writer: Any,
    ) -> BffResult:
        payload = body if body is not None else {}
        is_private = self._resolve_private(payload)
        if is_private and role is not MemoryWellRole.OWNER:
            return BffResult.text(403, "Forbidden")
        request = await self._build_memory_request(principal, payload, is_private)
        if isinstance(request, BffResult):
            return request
        saved = await writer.process_async(request)
        return BffResult.json_result(201, _dumps(saved.to_dict()))

    @staticmethod
    def _resolve_private(payload: Mapping[str, Any]) -> bool:
        private = read_bool(payload, "isPrivate")
        if private is None:
            private = read_bool(payload, "is_private")
        return bool(private) if private is not None else False

    async def _build_memory_request(
        self,
        principal: AuthenticatedPrincipal,
        payload: Mapping[str, Any],
        is_private: bool,
    ) -> Any:
        from memorywell_core.persistence import MemoryWriteRequest

        chronicle_id = read_string(payload, "chronicleId") or read_string(payload, "chronicle_id")
        if chronicle_id is None or not chronicle_id.strip():
            return BffResult.text(400, "Missing chronicleId")
        household_id = await self._resolve_memory_household(payload, chronicle_id)
        contributor_id = (
            read_string(payload, "contributorId")
            or read_string(payload, "contributor_id")
            or principal.user_id
        )
        alias = (
            read_string(payload, "alias")
            or read_string(payload, "authorAlias")
            or read_string(payload, "aliasAtWriteTime")
            or ""
        )
        text = read_string(payload, "text") or read_string(payload, "body") or ""
        alias_change = payload.get("aliasChangeRequested")
        return MemoryWriteRequest(
            chronicle_id,
            contributor_id,
            alias,
            text,
            household_id=household_id,
            date=read_string(payload, "date"),
            topic=read_string(payload, "topic"),
            milestone=read_string(payload, "milestone") or read_string(payload, "milestoneChapter"),
            alias_change_requested=alias_change if isinstance(alias_change, bool) else False,
            requested_alias=read_string(payload, "requestedAlias"),
            author_name=read_string(payload, "authorName"),
            author_relation=read_string(payload, "authorRelation"),
            prompt_id=read_string(payload, "promptId"),
            parent_memory_id=read_string(payload, "parentMemoryId"),
            turn_count=_read_int(payload, "turnCount"),
            conversation_id=read_string(payload, "conversationId"),
            is_private=is_private,
            tags=_read_tags(payload),
        )

    async def _resolve_memory_household(
        self, payload: Mapping[str, Any], chronicle_id: str
    ) -> str | None:
        household_id = read_string(payload, "householdId") or read_string(payload, "household_id")
        if household_id is not None and household_id.strip():
            return household_id
        chronicle = await self.store.find_async("chronicles", chronicle_id, None)
        return read_string(chronicle, "householdId")

    async def _get_collection_async(
        self,
        principal: AuthenticatedPrincipal,
        entity: EntityDefinition,
        query: Mapping[str, str],
        authorization: BffAuthorizationService,
    ) -> BffResult:
        requested_household_id = query.get("householdId")
        requested_chronicle_id = query.get("chronicleId")
        if entity.name == "households":
            return await self._get_households_async(
                principal, query, requested_household_id, authorization
            )
        decision = await authorization.authorize_async(
            principal,
            entity.name,
            "GET",
            requested_household_id,
            None,
            requested_chronicle_id,
        )
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        household_id = await authorization.resolve_household_id_for_query_async(
            requested_household_id, requested_chronicle_id
        )
        if entity.name == "memories" and household_id and household_id.strip():
            return await self._get_memories_collection_async(
                principal, authorization, decision, household_id, query
            )
        filters = {
            field: query[field] for field in _FILTER_FIELDS if field in query and query[field] != ""
        }
        documents = await self.store.list_async(entity.name, filters)
        if query.get("includeDeleted") != "true":
            documents = [doc for doc in documents if not is_deleted(doc)]
        documents = await self._filter_visible_async(principal, entity, documents, authorization)
        if entity.name == "invites":
            documents = [self._sanitize_invite_document(doc) for doc in documents]
        return BffResult.json_result(200, _dumps(documents))

    async def _get_memories_collection_async(
        self,
        principal: AuthenticatedPrincipal,
        authorization: BffAuthorizationService,
        decision: Any,
        household_id: str,
        query: Mapping[str, str],
    ) -> BffResult:
        since, offset, limit, error = _parse_memory_paging_params(query)
        if error is not None:
            return BffResult.text(400, error)
        role = decision.role
        if role is None:
            return BffResult.text(403, "Forbidden")
        membership = await authorization.find_membership_async(principal, household_id)
        if membership is None:
            return BffResult.text(403, "Forbidden")
        entity = BffEntities.get("memories")
        if not hasattr(self.store, "query_memories_async"):
            return await self._get_memories_fallback_async(
                principal, authorization, entity, household_id, query
            )
        chronicle_filter = query.get("chronicleId")
        requested_chronicle = (
            chronicle_filter if chronicle_filter and chronicle_filter.strip() else None
        )
        chronicle_ids = (
            (requested_chronicle,)
            if requested_chronicle is not None
            else tuple(await self._load_household_chronicle_ids_async(household_id, None))
        )
        contributor_filter = query.get("contributorId")
        store_query = MemoryCollectionQuery(
            household_id=household_id,
            chronicle_id=requested_chronicle,
            chronicle_ids=chronicle_ids,
            contributor_filter=(
                contributor_filter if contributor_filter and contributor_filter.strip() else None
            ),
            visibility=MemoryQueryVisibility(
                role=role,
                contributor_id=membership.contributor_id,
                user_id=membership.user_id,
            ),
            include_deleted=query.get("includeDeleted") == "true",
            since=since,
            offset=offset if role.value != "Owner" else 0,
            limit=limit if role.value != "Owner" else None,
        )
        documents = await self.store.query_memories_async(store_query)
        visible = await self._filter_visible_async(principal, entity, documents, authorization)
        if role.value != "Owner":
            return BffResult.json_result(200, _dumps(visible))
        paged, paging_error = self._apply_memory_paging(visible, query)
        if paging_error is not None:
            return BffResult.text(400, paging_error)
        return BffResult.json_result(200, _dumps(paged))

    async def _get_memories_fallback_async(
        self,
        principal: AuthenticatedPrincipal,
        authorization: BffAuthorizationService,
        entity: EntityDefinition,
        household_id: str,
        query: Mapping[str, str],
    ) -> BffResult:
        documents = await self._list_household_memories_async(household_id, query)
        if query.get("includeDeleted") != "true":
            documents = [doc for doc in documents if not is_deleted(doc)]
        documents = await self._filter_visible_async(principal, entity, documents, authorization)
        paged_documents, error = self._apply_memory_paging(documents, query)
        if error is not None:
            return BffResult.text(400, error)
        return BffResult.json_result(200, _dumps(paged_documents))

    async def _get_households_async(
        self,
        principal: AuthenticatedPrincipal,
        query: Mapping[str, str],
        requested_household_id: str | None,
        authorization: BffAuthorizationService,
    ) -> BffResult:
        memberships = await authorization.resolve_memberships_async(principal)
        permitted = {membership.household_id for membership in memberships}
        if (
            requested_household_id
            and requested_household_id.strip()
            and requested_household_id not in permitted
        ):
            return BffResult.text(403, "Forbidden")
        if not permitted:
            return BffResult.json_result(200, "[]")
        include_deleted = query.get("includeDeleted") == "true"
        if hasattr(self.store, "list_by_ids_async"):
            households = await self.store.list_by_ids_async("households", sorted(permitted))
        else:
            households = await self.store.list_async("households", {})
        visible = []
        for household in households:
            household_id = read_string(household, "id") or ""
            if household_id not in permitted:
                continue
            if (
                requested_household_id
                and requested_household_id.strip()
                and household_id != requested_household_id
            ):
                continue
            if not include_deleted and is_deleted(household):
                continue
            visible.append(household)
        return BffResult.json_result(200, _dumps(visible))

    async def _list_household_memories_async(
        self, household_id: str, query: Mapping[str, str]
    ) -> list[dict[str, Any]]:
        chronicle_filter = query.get("chronicleId")
        requested_chronicle = (
            chronicle_filter if chronicle_filter and chronicle_filter.strip() else None
        )
        chronicle_ids = await self._load_household_chronicle_ids_async(
            household_id, requested_chronicle
        )
        documents: dict[str, dict[str, Any]] = {}
        await self._add_chronicle_memories_async(chronicle_ids, documents)
        await self._add_direct_household_memories_async(
            household_id, requested_chronicle, documents
        )
        contributor_id = query.get("contributorId")
        values = list(documents.values())
        if contributor_id and contributor_id.strip():
            values = [
                document
                for document in values
                if read_string(document, "contributorId") == contributor_id
            ]
        return values

    async def _load_household_chronicle_ids_async(
        self, household_id: str, requested_chronicle: str | None
    ) -> list[str]:
        if hasattr(self.store, "list_projected_async"):
            chronicles = await self.store.list_projected_async(
                "chronicles", {"householdId": household_id}, ("id",)
            )
        else:
            chronicles = await self.store.list_async("chronicles", {"householdId": household_id})
        ids: list[str] = []
        for chronicle in chronicles:
            chronicle_id = read_string(chronicle, "id")
            if chronicle_id is None or not chronicle_id.strip() or chronicle_id in ids:
                continue
            if requested_chronicle is not None and chronicle_id != requested_chronicle:
                continue
            ids.append(chronicle_id)
        return ids

    async def _add_chronicle_memories_async(
        self, chronicle_ids: list[str], documents: dict[str, dict[str, Any]]
    ) -> None:
        for chronicle_id in chronicle_ids:
            items = await self.store.list_async("memories", {"chronicleId": chronicle_id})
            self._add_memories_by_id(items, documents)

    async def _add_direct_household_memories_async(
        self,
        household_id: str,
        requested_chronicle: str | None,
        documents: dict[str, dict[str, Any]],
    ) -> None:
        direct = await self.store.list_async("memories", {"householdId": household_id})
        matching = [
            item
            for item in direct
            if requested_chronicle is None
            or read_string(item, "chronicleId") == requested_chronicle
        ]
        self._add_memories_by_id(matching, documents)

    @staticmethod
    def _add_memories_by_id(
        items: list[dict[str, Any]], documents: dict[str, dict[str, Any]]
    ) -> None:
        for item in items:
            document_id = read_string(item, "id")
            if document_id is not None and document_id.strip():
                documents[document_id] = item

    def _apply_memory_paging(
        self, documents: list[dict[str, Any]], query: Mapping[str, str]
    ) -> tuple[list[dict[str, Any]], str | None]:
        since, offset, limit, error = _parse_memory_paging_params(query)
        if error is not None:
            return ([], error)
        result = list(documents)
        if since is not None:
            result = [document for document in result if memory_timestamp(document) >= since]
        sorted_docs = sorted(
            result,
            key=lambda document: (
                memory_timestamp(document),
                read_string(document, "id") or "",
            ),
            reverse=True,
        )
        end = None if limit is None else offset + limit
        return (sorted_docs[offset:end], None)

    async def _filter_visible_async(
        self,
        principal: AuthenticatedPrincipal,
        entity: EntityDefinition,
        documents: list[dict[str, Any]],
        authorization: BffAuthorizationService,
    ) -> list[dict[str, Any]]:
        visible = []
        for document in documents:
            if await authorization.can_read_document_async(principal, entity.name, document):
                visible.append(document)
        return visible

    @staticmethod
    def _validate_required_fields(
        entity: EntityDefinition, body: dict[str, Any] | None
    ) -> BffResult | None:
        payload = body if body is not None else {}
        for field in entity.required_fields:
            value = payload.get(field)
            missing = value is None or (isinstance(value, str) and not value.strip())
            if field not in payload or missing:
                return BffResult.text(400, f"Missing {field}")
        return None

    @staticmethod
    def _build_created_document(
        entity: EntityDefinition, body: dict[str, Any] | None
    ) -> dict[str, Any]:
        payload = body if body is not None else {}
        created: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "createdAt": utc_now_string(),
        }
        for key, value in entity.defaults.items():
            created[key] = copy.deepcopy(value)
        for key, value in payload.items():
            if key in {"id", "createdAt"}:
                continue
            created[key] = copy.deepcopy(value)
        return created

    async def _missing_item_async(
        self,
        principal: AuthenticatedPrincipal,
        entity_name: str,
        method: str,
        household_id: str | None,
        body: dict[str, Any] | None,
        authorization: BffAuthorizationService,
    ) -> BffResult:
        decision = await authorization.authorize_async(
            principal, entity_name, method, household_id, body
        )
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        return BffResult.text(404, "Not found")

    async def _authorize_body_async(
        self,
        principal: AuthenticatedPrincipal,
        entity_name: str,
        method: str,
        existing: dict[str, Any],
        body: dict[str, Any],
        role: MemoryWellRole | None,
        authorization: BffAuthorizationService,
    ) -> BffResult | None:
        if _has_scope_change(existing, body):
            return BffResult.text(403, "Forbidden")
        scope_failure = await self._authorize_body_scope_async(
            principal, entity_name, method, body, authorization
        )
        if scope_failure is not None:
            return scope_failure
        return _normalize_memory_privacy(entity_name, body, role)

    async def _authorize_body_scope_async(
        self,
        principal: AuthenticatedPrincipal,
        entity_name: str,
        method: str,
        body: dict[str, Any],
        authorization: BffAuthorizationService,
    ) -> BffResult | None:
        if "householdId" not in body and "chronicleId" not in body:
            return None
        body_household_id = read_string(body, "householdId")
        body_chronicle_id = read_string(body, "chronicleId")
        decision = await authorization.authorize_async(
            principal,
            entity_name,
            method,
            body_household_id,
            body,
            body_chronicle_id,
        )
        if decision.allowed:
            return None
        return BffResult.text(decision.status_code, decision.message)

    async def _get_item_async(
        self,
        principal: AuthenticatedPrincipal,
        entity: EntityDefinition,
        entity_name: str,
        document_id: str,
        household_id: str | None,
        chronicle_id: str | None,
        query: Mapping[str, str],
        authorization: BffAuthorizationService,
    ) -> BffResult:
        partition_key = _item_partition_key(entity, document_id, household_id, chronicle_id)
        document = await self.store.find_async(entity_name, document_id, partition_key)
        if (household_id is None or not household_id.strip()) and entity_name == "households":
            household_id = document_id
        decision = await authorization.authorize_async(
            principal,
            entity_name,
            "GET",
            household_id,
            document,
            chronicle_id,
        )
        if not decision.allowed:
            return BffResult.text(decision.status_code, decision.message)
        if document is None or (is_deleted(document) and query.get("includeDeleted") != "true"):
            return BffResult.text(404, "Not found")
        result = self._sanitize_invite_document(document) if entity_name == "invites" else document
        return BffResult.json_result(200, _dumps(result))

    async def _delete_item_async(self, entity_name: str, existing: dict[str, Any]) -> BffResult:
        existing["deletedAt"] = utc_now_string()
        existing["isDeleted"] = True
        await self.store.upsert_async(entity_name, existing)
        return BffResult(204)

    @staticmethod
    def _replacement_document(
        entity_name: str,
        document_id: str,
        entity: EntityDefinition,
        body: dict[str, Any],
        existing: dict[str, Any],
    ) -> dict[str, Any]:
        created_at = existing.get("createdAt")
        replacement: dict[str, Any] = {
            "id": document_id,
            "createdAt": copy.deepcopy(created_at) if created_at is not None else utc_now_string(),
        }
        excluded = {"id", "createdAt"}
        if entity_name == "invites":
            excluded = excluded | _INVITE_PROFILES
        replacement.update(_copy_fields(body, excluded))
        if entity_name == "invites" and existing.get("tokenHash") is not None:
            replacement["tokenHash"] = copy.deepcopy(existing["tokenHash"])
        field = entity.partition_key_field
        if field != "id" and replacement.get(field) is None and existing.get(field) is not None:
            replacement[field] = copy.deepcopy(existing[field])
        return replacement

    async def _put_item_async(
        self,
        entity_name: str,
        document_id: str,
        entity: EntityDefinition,
        body: dict[str, Any],
        existing: dict[str, Any],
    ) -> BffResult:
        replacement = self._replacement_document(entity_name, document_id, entity, body, existing)
        await self.store.upsert_async(entity_name, replacement)
        response = (
            self._sanitize_invite_document(replacement) if entity_name == "invites" else replacement
        )
        return BffResult.json_result(200, _dumps(response))


def _has_scope_change(existing: dict[str, Any], body: dict[str, Any]) -> bool:
    for field in ("householdId", "chronicleId"):
        if field not in body:
            continue
        if read_string(existing, field) != read_string(body, field):
            return True
    return False


def _normalize_memory_privacy(
    entity_name: str,
    body: dict[str, Any],
    role: MemoryWellRole | None,
) -> BffResult | None:
    if entity_name != "memories":
        return None
    camel_private = isinstance(body.get("isPrivate"), bool)
    snake_private = isinstance(body.get("is_private"), bool)
    if not camel_private and not snake_private:
        return None
    if role is not MemoryWellRole.OWNER:
        return BffResult.text(403, "Forbidden")
    if snake_private and "isPrivate" not in body:
        body["isPrivate"] = copy.deepcopy(body["is_private"])
    return None


def _parse_memory_paging_params(
    query: Mapping[str, str],
) -> tuple[datetime | None, int, int | None, str | None]:
    since_raw = query.get("since")
    since = None
    if since_raw and since_raw.strip():
        since = parse_memory_filter_time(since_raw)
        if since is None:
            return (None, 0, None, "Invalid since")
    offset_raw = query.get("offset")
    offset = 0
    if offset_raw and offset_raw.strip():
        if not _is_unsigned_digits(offset_raw):
            return (None, 0, None, "Invalid offset")
        offset = int(offset_raw)
    limit_raw = query.get("limit")
    limit: int | None = None
    if limit_raw and limit_raw.strip():
        if not _is_unsigned_digits(limit_raw) or int(limit_raw) <= 0:
            return (None, 0, None, "Invalid limit")
        limit = int(limit_raw)
    return (since, offset, limit, None)


def _item_partition_key(
    entity: EntityDefinition,
    document_id: str,
    household_id: str | None,
    chronicle_id: str | None,
) -> str | None:
    field = entity.partition_key_field
    if field == "id":
        return document_id
    if field == "householdId":
        return household_id
    if field == "chronicleId":
        return chronicle_id
    return None


def _is_unsigned_digits(value: str) -> bool:
    trimmed = value.strip()
    return bool(trimmed) and trimmed.isascii() and trimmed.isdigit()


def _read_int(document: Mapping[str, Any], key: str) -> int:
    value = document.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _read_tags(document: Mapping[str, Any]) -> tuple[str, ...]:
    value = document.get("tags")
    if not isinstance(value, list):
        return ()
    tags: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        tag = item.strip()
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    return tuple(tags)
