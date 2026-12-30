"""Versioned contributor REST API over shared MemoryWell domain services."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from memorywell_core.alias_rules import display_alias_for
from memorywell_core.domain import MemoryWriteRequest
from memorywell_core.integrations import (
    SCOPE_MEDIA_READ,
    SCOPE_MEDIA_WRITE,
    SCOPE_MEMORY_READ,
    SCOPE_MEMORY_WRITE,
    SCOPE_TRANSCRIPT_WRITE,
    GrantAuthorization,
    IntegrationGrantService,
    grant_client_matches,
)
from memorywell_core.persistence import Uuid5
from memorywell_core.security import AuthenticatedPrincipal, MemoryWellRole
from memorywell_core.time_util import iso, parse_iso, utc_now

from .adapters import BffDocumentStore
from .authorization import BffAuthorizationService
from .models import (
    BffResult,
    MemoryCollectionQuery,
    MemoryQueryVisibility,
    is_deleted,
    parse_memory_filter_time,
    read_string,
)

_FORBIDDEN_FIELDS = frozenset(
    {
        "id",
        "householdId",
        "chronicleId",
        "contributorId",
        "userId",
        "identityProvider",
        "authorAlias",
        "aliasAtWriteTime",
        "alias",
        "authorName",
        "authorRelation",
        "createdAt",
        "updatedAt",
        "deletedAt",
        "isDeleted",
        "embedding",
        "guardianStatus",
        "guardianFlagId",
        "source",
        "status",
        "createdBy",
        "scopes",
        "integrationId",
        "idempotencyDigest",
    }
)
_MEMORY_FIELDS = frozenset({"text", "date", "topic", "milestone", "tags", "isPrivate"})
_TRANSCRIPT_FIELDS = frozenset(
    {
        "text",
        "language",
        "durationSeconds",
        "source",
        "memoryId",
        "mediaContentHash",
        "sourceMediaHash",
        "mediaVersion",
    }
)
_TRANSCRIPT_FORBIDDEN_FIELDS = _FORBIDDEN_FIELDS - {"source"}
_HASH_PATTERN = re.compile(r"^[A-Fa-f0-9]{64}$")
_MEMORY_DTO_FIELDS = (
    "id",
    "householdId",
    "chronicleId",
    "contributorId",
    "text",
    "body",
    "topic",
    "milestone",
    "milestoneChapter",
    "date",
    "tags",
    "isPrivate",
    "authorAlias",
    "authorName",
    "authorRelation",
    "aliasAtWriteTime",
    "source",
    "createdAt",
    "updatedAt",
    "photoUrl",
    "photoMedia",
    "audioUrl",
    "audioMedia",
    "hasAudio",
    "aliasChangeRequested",
    "requestedAlias",
)
_TRANSCRIPT_DTO_FIELDS = (
    "id",
    "householdId",
    "chronicleId",
    "memoryId",
    "contributorId",
    "source",
    "text",
    "language",
    "durationSeconds",
    "status",
    "createdAt",
    "updatedAt",
    "mediaContentHash",
    "mediaContainer",
    "mediaBlobName",
    "sourceMemoryVersion",
)
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_IDEMPOTENCY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_MAX_TEXT = 10000
_MAX_TRANSCRIPT = 50000
_MAX_TAGS = 20
_MAX_TAG_LENGTH = 40
_MAX_LIMIT = 100
_DEFAULT_LIMIT = 20
_MAX_OFFSET = 100000
_DEFAULT_RATE_LIMIT = 120
_IDEMPOTENCY_PENDING_SECONDS = 60
_INVALID_REQUEST_BODY = "Invalid request body"
_TEXT_REQUIRED = "text is required"
_INVALID_REQUEST = "Invalid request"
_NOT_FOUND = "Not found"
_OP_MEMORIES_CREATE = "memories.create"
_OP_MEMORIES_SEARCH = "memories.search"
_OP_MEMORIES_UPDATE = "memories.update"
_OP_MEDIA_ATTACH = "media.attach"
_OP_MEDIA_GET = "media.get"
_OP_TRANSCRIPT_SUBMIT = "transcript.submit"
_IDEMPOTENCY_OWNERSHIP_CHANGED = "Idempotent request ownership changed"


def _pending_lease_expired(document: dict[str, Any], now: datetime) -> bool:
    lease = parse_iso(read_string(document, "leaseExpiresAt"))
    if lease is not None and lease <= now:
        return True
    created = parse_iso(read_string(document, "createdAt"))
    if created is None:
        return False
    return (now - created).total_seconds() >= _IDEMPOTENCY_PENDING_SECONDS


def _new_lease_document(now: datetime, owner: str) -> dict[str, str]:
    return {
        "leaseOwner": owner,
        "leaseExpiresAt": iso(now + timedelta(seconds=_IDEMPOTENCY_PENDING_SECONDS)),
    }


def _idempotency_marker(doc_id: str | None, digest: str | None) -> str | None:
    if doc_id is None or digest is None:
        return None
    return f"{doc_id}:{digest}"


def _pending_idem_digest(idem: dict[str, Any] | None) -> str | None:
    if not isinstance(idem, dict):
        return None
    if "existing" in idem:
        existing = idem.get("existing")
        if (
            isinstance(existing, dict)
            and existing.get("status") == "pending"
            and existing.get("requestDigest") == idem.get("digest")
        ):
            digest = idem.get("digest")
            return digest if isinstance(digest, str) else None
        return None
    if idem.get("status") == "pending" and isinstance(idem.get("digest"), str):
        return idem["digest"]
    return None


def _pending_idem_lease(idem: dict[str, Any] | None) -> str | None:
    if not isinstance(idem, dict):
        return None
    owner = idem.get("leaseOwner")
    return owner if isinstance(owner, str) and owner.strip() else None


def _json_error(status: int, detail: str) -> BffResult:
    return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))


def _json_result(status: int, payload: Any, headers: dict[str, str] | None = None) -> BffResult:
    return BffResult(
        status,
        json.dumps(payload, separators=(",", ":")),
        "application/json",
        headers=headers or {},
    )


def _with_headers(result: BffResult, extra: dict[str, str]) -> BffResult:
    merged = dict(result.headers)
    merged.update(extra)
    return BffResult(
        result.status_code,
        result.body,
        result.content_type,
        result.retry_after_seconds,
        result.raw_body,
        merged,
    )


def _request_id(request: Any) -> str:
    raw = request.header("X-Request-Id") if hasattr(request, "header") else None
    if isinstance(raw, str) and _REQUEST_ID_PATTERN.match(raw.strip()):
        return raw.strip()
    return str(uuid.uuid4())


def _unquote_etag(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    if trimmed.startswith("W/"):
        trimmed = trimmed[2:].strip()
    if len(trimmed) >= 2 and trimmed[0] == '"' and trimmed[-1] == '"':
        trimmed = trimmed[1:-1]
    return trimmed or None


def _successful(status: int) -> bool:
    return 200 <= status < 300


def _project_dto(document: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: copy.deepcopy(document[field]) for field in fields if field in document}


def _memory_dto(document: dict[str, Any]) -> dict[str, Any]:
    return _project_dto(document, _MEMORY_DTO_FIELDS)


def _transcript_dto(document: dict[str, Any]) -> dict[str, Any]:
    return _project_dto(document, _TRANSCRIPT_DTO_FIELDS)


class ContributorRateLimiter:
    def __init__(
        self,
        max_requests: int = _DEFAULT_RATE_LIMIT,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.time,
        store: Any | None = None,
    ) -> None:
        self._max = max(1, max_requests)
        self._window = max(1.0, window_seconds)
        self._clock = clock
        self._store = store
        self._events: dict[str, deque[float]] = {}

    def check(self, key: str) -> tuple[bool, int]:
        now = self._clock()
        queue = self._events.setdefault(key, deque())
        cutoff = now - self._window
        while queue and queue[0] <= cutoff:
            queue.popleft()
        if len(queue) >= self._max:
            retry = max(1, int(self._window - (now - queue[0])) + 1)
            return False, retry
        queue.append(now)
        return True, 0

    async def check_async(self, key: str) -> tuple[bool, int]:
        if self._store is None or not getattr(self._store, "is_configured", False):
            return self.check(key)
        now = self._clock()
        window_start = int(now // self._window) * int(self._window)
        retry_after = max(1, int(window_start + self._window - now) + 1)
        bucket_id = str(Uuid5.create(f"ratelimit|{key}|{window_start}|{int(self._window)}"))
        created = await self._store.create_if_absent_async(
            "rateLimits",
            {
                "id": bucket_id,
                "windowStart": window_start,
                "count": 1,
                "updatedAt": iso(utc_now()),
            },
        )
        if created:
            return True, 0

        def increment(document: dict[str, Any]) -> dict[str, Any] | None:
            count = document.get("count")
            current = int(count) if isinstance(count, int | float) else 0
            if current >= self._max:
                return None
            document["count"] = current + 1
            document["updatedAt"] = iso(utc_now())
            return document

        updated = await self._store.mutate_entity_async(
            "rateLimits", bucket_id, bucket_id, increment
        )
        if updated is None:
            return False, retry_after
        return True, 0


def _replay_entry_validation_error(
    entry: dict[str, Any],
    existing: dict[str, Any],
    operation: str,
    resource_type: str,
) -> BffResult | None:
    if existing.get("requestDigest") != entry.get("digest"):
        return _json_error(409, "Idempotency-Key was reused with a different request")
    status = existing.get("status")
    if status == "pending":
        return _json_error(409, "Idempotent request is still being processed")
    if status != "completed":
        return _json_error(409, "Idempotent request is unavailable")
    stored_operation = existing.get("operation")
    if isinstance(stored_operation, str) and stored_operation.strip():
        if stored_operation != operation:
            return _json_error(409, "Idempotency-Key was reused with a different operation")
    stored_type = existing.get("resourceType")
    if isinstance(stored_type, str) and stored_type.strip():
        if stored_type != resource_type:
            return _json_error(409, "Idempotent resource type does not match")
    return None


class ContributorApiService:
    def __init__(
        self,
        store: Any,
        authorization: BffAuthorizationService,
        memory_writer: Any,
        upload: Any,
        media: Any,
        crud: Any,
        *,
        allowed_scopes: tuple[str, ...] | None = None,
        rate_limiter: ContributorRateLimiter | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._authorization = authorization
        self._memory_writer = memory_writer
        self._upload = upload
        self._media = media
        self._crud = crud
        self._grants = IntegrationGrantService(BffDocumentStore(store), allowed_scopes or ())
        self._rate = rate_limiter or ContributorRateLimiter(clock=clock, store=store)
        self._clock = clock

    @staticmethod
    def _scope_denied(principal: AuthenticatedPrincipal, scope: str) -> BffResult | None:
        if not principal.has_scope(scope):
            return _json_error(403, f"Insufficient scope: {scope}")
        return None

    async def _context_for_chronicle(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        scope: str,
    ) -> tuple[dict[str, Any] | None, BffResult | None]:
        denied = self._scope_denied(principal, scope)
        if denied is not None:
            return None, denied
        chronicle = await self._store.find_async("chronicles", chronicle_id, None)
        if chronicle is None or is_deleted(chronicle):
            return None, _json_error(404, "Chronicle not found")
        household_id = read_string(chronicle, "householdId")
        if not household_id or not household_id.strip():
            return None, _json_error(404, "Chronicle not found")
        membership = await self._authorization.request_scope().find_membership_async(
            principal, household_id
        )
        if membership is None:
            return None, _json_error(403, "Forbidden")
        grant = await self._grants.authorize_async(principal, household_id, chronicle_id, scope)
        if grant is None:
            return None, _json_error(403, "Missing active integration grant")
        return (
            {
                "chronicle": chronicle,
                "householdId": household_id,
                "membership": membership,
                "grant": grant,
            },
            None,
        )

    async def _audit(
        self,
        principal: AuthenticatedPrincipal | None,
        *,
        operation: str,
        result: BffResult,
        request_id: str,
        resource_type: str,
        resource_id: str | None,
        household_id: str | None,
        chronicle_id: str | None,
        grant_id: str | None = None,
    ) -> None:
        document = {
            "id": str(uuid.uuid4()),
            "timestamp": iso(utc_now()),
            "actorUserId": principal.user_id if principal else None,
            "actorIdentityProvider": principal.identity_provider if principal else None,
            "integrationClientId": principal.client_id if principal else None,
            "operation": operation,
            "resourceType": resource_type,
            "resourceId": resource_id,
            "householdId": household_id or "unknown",
            "chronicleId": chronicle_id,
            "statusCode": result.status_code,
            "result": "success" if _successful(result.status_code) else "error",
            "requestId": request_id,
            "grantId": grant_id,
        }
        await self._store.upsert_async("auditEvents", document)

    async def _finish(
        self,
        principal: AuthenticatedPrincipal | None,
        result: BffResult,
        request_id: str,
        *,
        operation: str,
        resource_type: str,
        resource_id: str | None,
        household_id: str | None,
        chronicle_id: str | None,
        grant_id: str | None = None,
        fail_closed: bool = False,
    ) -> BffResult:
        try:
            await self._audit(
                principal,
                operation=operation,
                result=result,
                request_id=request_id,
                resource_type=resource_type,
                resource_id=resource_id,
                household_id=household_id,
                chronicle_id=chronicle_id,
                grant_id=grant_id,
            )
        except Exception:
            if fail_closed or _successful(result.status_code):
                return _with_headers(
                    _json_error(500, "Audit persistence failed"),
                    {"X-Request-Id": request_id},
                )
        return _with_headers(result, {"X-Request-Id": request_id})

    async def _rate_or_error(self, principal: AuthenticatedPrincipal) -> BffResult | None:
        client = (principal.client_id or "").strip().casefold()
        allowed, retry = await self._rate.check_async(
            f"{principal.identity_provider.lower()}|{principal.user_id}|{client}"
        )
        if allowed:
            return None
        return BffResult(
            429,
            json.dumps({"detail": "Too many requests"}, separators=(",", ":")),
            "application/json",
            retry_after_seconds=retry,
        )

    @staticmethod
    def _parse_body(raw: str | bytes | None) -> tuple[dict[str, Any] | None, BffResult | None]:
        if raw is None or not raw:
            return None, _json_error(400, _INVALID_REQUEST_BODY)
        try:
            text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
            payload = json.loads(text)
        except json.JSONDecodeError:
            return None, _json_error(400, _INVALID_REQUEST_BODY)
        if not isinstance(payload, dict):
            return None, _json_error(400, _INVALID_REQUEST_BODY)
        return payload, None

    @staticmethod
    def _payload_guard(
        payload: dict[str, Any],
        allowed: frozenset[str],
        forbidden: frozenset[str] = _FORBIDDEN_FIELDS,
    ) -> BffResult | None:
        if any(field in payload for field in forbidden):
            return _json_error(403, "Caller-supplied ownership/security fields are forbidden")
        unknown = sorted(set(payload) - allowed)
        if unknown:
            return _json_error(422, f"Unsupported fields: {', '.join(unknown)}")
        return None

    @classmethod
    def _validate_memory_payload(
        cls,
        payload: dict[str, Any],
        *,
        creating: bool,
        role: MemoryWellRole,
    ) -> tuple[dict[str, Any] | None, BffResult | None]:
        guard = cls._payload_guard(payload, _MEMORY_FIELDS)
        if guard is not None:
            return None, guard
        normalized: dict[str, Any] = {}
        validators = (
            lambda: _validate_text_field(payload, normalized, creating),
            lambda: _validate_date(payload, normalized),
            lambda: _validate_tags(payload, normalized),
            lambda: _validate_optional_fields(payload, normalized),
            lambda: _validate_private_field(payload, normalized, role),
        )
        for validator in validators:
            error = validator()
            if error is not None:
                return None, error
        if creating and "text" not in normalized:
            return None, _json_error(422, _TEXT_REQUIRED)
        if not creating and not normalized:
            return None, _json_error(422, "At least one updatable field is required")
        return normalized, None

    @classmethod
    def _validate_transcript_payload(
        cls, payload: dict[str, Any], memory_id: str
    ) -> tuple[dict[str, Any] | None, BffResult | None]:
        guard = cls._payload_guard(payload, _TRANSCRIPT_FIELDS, _TRANSCRIPT_FORBIDDEN_FIELDS)
        if guard is not None:
            return None, guard
        normalized: dict[str, Any] = {}
        for validator in (
            _validate_transcript_text,
            _validate_transcript_language,
            _validate_transcript_source,
            _validate_transcript_duration,
        ):
            error = validator(payload, normalized)
            if error is not None:
                return None, error
        target_error = _validate_transcript_target(payload, normalized, memory_id)
        if target_error is not None:
            return None, target_error
        return normalized, None

    async def _begin_idempotency(
        self,
        principal: AuthenticatedPrincipal,
        request: Any,
        operation: str,
        body_for_hash: Any,
    ) -> tuple[str | None, str | None, dict[str, Any] | None, BffResult | None]:
        raw_key = request.header("Idempotency-Key") if hasattr(request, "header") else None
        if raw_key is None or not raw_key.strip():
            return None, None, None, None
        key = raw_key.strip()
        if not _IDEMPOTENCY_PATTERN.match(key):
            return None, None, None, _json_error(422, "Invalid Idempotency-Key")
        client_scope = (principal.client_id or "").strip().casefold()
        doc_id = str(
            Uuid5.create(
                f"idempotency|{principal.identity_provider.lower()}|{principal.user_id}|"
                f"{client_scope}|{key}"
            )
        )
        digest = hashlib.sha256(
            json.dumps(
                {"operation": operation, "body": body_for_hash},
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        existing = await self._store.find_async("idempotencyKeys", doc_id, principal.user_id)
        if existing is not None:
            return await self._existing_idempotency(
                existing, doc_id, principal, key, operation, digest
            )
        owner = str(uuid.uuid4())
        placeholder = self._pending_document(doc_id, principal, key, operation, digest, owner)
        created = await self._store.create_if_absent_async("idempotencyKeys", placeholder)
        if not created:
            existing = await self._store.find_async("idempotencyKeys", doc_id, principal.user_id)
            if existing is not None:
                return await self._existing_idempotency(
                    existing, doc_id, principal, key, operation, digest
                )
            return (
                key,
                doc_id,
                {"existing": existing, "digest": digest},
                None,
            )
        return (
            key,
            doc_id,
            {"digest": digest, "status": "pending", "leaseOwner": owner},
            None,
        )

    async def _existing_idempotency(
        self,
        existing: dict[str, Any],
        doc_id: str,
        principal: AuthenticatedPrincipal,
        key: str,
        operation: str,
        digest: str,
    ) -> tuple[str | None, str | None, dict[str, Any] | None, BffResult | None]:
        if existing.get("status") == "pending" and existing.get("requestDigest") == digest:
            recovered = await self._recover_stale_pending(
                existing, doc_id, principal, key, operation, digest
            )
            if recovered is not None:
                return key, doc_id, recovered, None
        return key, doc_id, {"existing": existing, "digest": digest}, None

    @staticmethod
    def _pending_document(
        doc_id: str,
        principal: AuthenticatedPrincipal,
        key: str,
        operation: str,
        digest: str,
        lease_owner: str,
    ) -> dict[str, Any]:
        now = utc_now()
        return {
            "id": doc_id,
            "userId": principal.user_id,
            "key": key,
            "operation": operation,
            "requestDigest": digest,
            "status": "pending",
            "createdAt": iso(now),
            **_new_lease_document(now, lease_owner),
        }

    async def _recover_stale_pending(
        self,
        existing: dict[str, Any],
        doc_id: str,
        principal: AuthenticatedPrincipal,
        key: str,
        operation: str,
        digest: str,
    ) -> dict[str, Any] | None:
        if existing.get("status") != "pending":
            return None
        if existing.get("requestDigest") != digest:
            return None
        now = utc_now()
        if not _pending_lease_expired(existing, now):
            return None
        owner = str(uuid.uuid4())

        def take_over(document: dict[str, Any]) -> dict[str, Any] | None:
            if document.get("status") != "pending" or document.get("requestDigest") != digest:
                return None
            if not _pending_lease_expired(document, now):
                return None
            replacement = dict(document)
            replacement["operation"] = operation
            replacement["key"] = key
            replacement["createdAt"] = iso(now)
            replacement["recoveredAt"] = iso(now)
            replacement.update(_new_lease_document(now, owner))
            return replacement

        recovered = await self._store.mutate_entity_async(
            "idempotencyKeys", doc_id, principal.user_id, take_over
        )
        if not isinstance(recovered, dict) or recovered.get("leaseOwner") != owner:
            return None
        return {
            "digest": digest,
            "status": "pending",
            "recovered": True,
            "leaseOwner": owner,
        }

    async def _claim_pending_for_recovery(
        self,
        existing: dict[str, Any],
        doc_id: str,
        principal: AuthenticatedPrincipal,
        key: str,
        operation: str,
        digest: str,
    ) -> dict[str, Any] | None:
        if existing.get("status") != "pending" or existing.get("requestDigest") != digest:
            return None
        observed_owner = read_string(existing, "leaseOwner")
        observed_expires = read_string(existing, "leaseExpiresAt")
        observed_created = read_string(existing, "createdAt")
        now = utc_now()
        owner = str(uuid.uuid4())

        def take_over(document: dict[str, Any]) -> dict[str, Any] | None:
            if document.get("status") != "pending" or document.get("requestDigest") != digest:
                return None
            if read_string(document, "leaseOwner") != observed_owner:
                return None
            if read_string(document, "leaseExpiresAt") != observed_expires:
                return None
            if read_string(document, "createdAt") != observed_created:
                return None
            replacement = dict(document)
            replacement["operation"] = operation
            replacement["key"] = key
            replacement["createdAt"] = iso(now)
            replacement["recoveredAt"] = iso(now)
            replacement.update(_new_lease_document(now, owner))
            return replacement

        recovered = await self._store.mutate_entity_async(
            "idempotencyKeys", doc_id, principal.user_id, take_over
        )
        if not isinstance(recovered, dict) or recovered.get("leaseOwner") != owner:
            return None
        return {
            "digest": digest,
            "status": "pending",
            "recovered": True,
            "leaseOwner": owner,
        }

    async def _prepare_recovery_lease(
        self,
        principal: AuthenticatedPrincipal,
        doc_id: str | None,
        idem: dict[str, Any] | None,
        operation: str,
        key: str | None,
        digest: str | None,
    ) -> str | None:
        if doc_id is None or key is None or digest is None:
            return None
        lease = _pending_idem_lease(idem)
        if lease is not None:
            return lease
        existing = idem.get("existing") if isinstance(idem, dict) else None
        if not isinstance(existing, dict):
            existing = await self._store.find_async("idempotencyKeys", doc_id, principal.user_id)
        if not isinstance(existing, dict):
            return None
        claimed = await self._claim_pending_for_recovery(
            existing, doc_id, principal, key, operation, digest
        )
        if claimed is None:
            return None
        owner = claimed.get("leaseOwner")
        if isinstance(owner, str) and isinstance(idem, dict):
            idem["leaseOwner"] = owner
            return owner
        return None

    async def _idempotency_lease_valid(
        self,
        principal: AuthenticatedPrincipal,
        doc_id: str | None,
        lease_owner: str | None,
    ) -> bool:
        if doc_id is None or lease_owner is None:
            return True
        current = await self._store.find_async("idempotencyKeys", doc_id, principal.user_id)
        if not isinstance(current, dict):
            return False
        return current.get("status") == "pending" and current.get("leaseOwner") == lease_owner

    async def _finalize_pending_idempotency(
        self,
        principal: AuthenticatedPrincipal,
        doc_id: str | None,
        digest: str | None,
        idem: dict[str, Any] | None,
        *,
        operation: str,
        resource_type: str,
        resource_id: str,
        status_code: int,
        resource_version: str | None = None,
        result_data: dict[str, Any] | None = None,
        parent_resource_id: str | None = None,
    ) -> BffResult | None:
        if not isinstance(idem, dict) or _pending_idem_digest(idem) is None:
            return None
        lease_owner = _pending_idem_lease(idem)
        if lease_owner is None or doc_id is None or digest is None:
            return _json_error(409, "Idempotent request ownership unavailable")
        try:
            completed = await self._complete_idempotency(
                principal,
                doc_id,
                digest,
                lease_owner=lease_owner,
                operation=operation,
                resource_type=resource_type,
                resource_id=resource_id,
                status_code=status_code,
                resource_version=resource_version,
                result_data=result_data,
                parent_resource_id=parent_resource_id,
            )
        except Exception:
            return _json_error(500, "Idempotency persistence failed")
        if not completed:
            return _json_error(409, _IDEMPOTENCY_OWNERSHIP_CHANGED)
        return None

    @staticmethod
    def _replay_entry_error(
        entry: dict[str, Any] | None,
        *,
        operation: str,
        resource_type: str,
    ) -> tuple[dict[str, Any] | None, str | None, BffResult | None]:
        if not entry or "existing" not in entry:
            return None, None, None
        existing = entry.get("existing")
        if not isinstance(existing, dict):
            return None, None, _json_error(409, "Idempotent request is still being processed")
        error = _replay_entry_validation_error(entry, existing, operation, resource_type)
        if error is not None:
            return None, None, error
        resource_id = existing.get("resourceId")
        if not isinstance(resource_id, str) or not resource_id.strip():
            return None, None, _json_error(409, "Idempotent resource is unavailable")
        return existing, resource_id.strip(), None

    async def _idempotency_replay(
        self,
        principal: AuthenticatedPrincipal,
        entry: dict[str, Any] | None,
        request_id: str,
        *,
        operation: str,
        context: dict[str, Any] | None,
        chronicle_id: str | None,
        resource_type: str,
    ) -> BffResult | None:
        if not entry or "existing" not in entry:
            return None
        existing, resource_id, invalid = self._replay_entry_error(
            entry, operation=operation, resource_type=resource_type
        )
        if invalid is not None:
            return invalid
        assert existing is not None and resource_id is not None
        replayed = await self._replay_resource(
            principal,
            existing,
            context=context,
            chronicle_id=chronicle_id,
            resource_type=resource_type,
            resource_id=resource_id,
        )
        if isinstance(replayed, BffResult):
            return replayed
        body, etag = replayed
        status_code = int(existing.get("statusCode", 200))
        if isinstance(existing.get("result"), dict) and resource_type == "media":
            body = existing["result"]
        result = _with_headers(_json_result(status_code, body), _etag_headers(etag))
        return await self._finish(
            principal,
            result,
            request_id,
            operation=f"{operation}.replay",
            resource_type=resource_type,
            resource_id=resource_id,
            household_id=context.get("householdId") if context else None,
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context.get("grant") if context else None),
        )

    async def _replay_resource(
        self,
        principal: AuthenticatedPrincipal,
        existing: dict[str, Any],
        *,
        context: dict[str, Any] | None,
        chronicle_id: str | None,
        resource_type: str,
        resource_id: str,
    ) -> tuple[dict[str, Any], str] | BffResult:
        if context is None or chronicle_id is None:
            return _json_error(403, "Forbidden")
        if resource_type == "media":
            return await self._replay_media(principal, existing, context, chronicle_id, resource_id)
        if resource_type == "memory":
            return await self._replay_memory(principal, context, chronicle_id, resource_id)
        return await self._replay_transcript(principal, context, chronicle_id, resource_id)

    async def _replay_media(
        self,
        principal: AuthenticatedPrincipal,
        existing: dict[str, Any],
        context: dict[str, Any],
        chronicle_id: str,
        resource_id: str,
    ) -> tuple[dict[str, Any], str] | BffResult:
        denied = await self._authorize_replay_memory(
            principal, context, chronicle_id, resource_id, "PATCH"
        )
        if denied is not None:
            return denied
        return dict(existing.get("result") or {}), ""

    async def _replay_memory(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        memory_id: str,
    ) -> tuple[dict[str, Any], str] | BffResult:
        current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if current is None or is_deleted(current.document):
            return _json_error(404, _NOT_FOUND)
        denied = await self._authorize_memory_document(
            principal,
            "memories",
            "PATCH",
            context.get("householdId"),
            current.document,
            chronicle_id,
        )
        if denied is not None:
            return denied
        return _memory_dto(current.document), current.version

    async def _replay_transcript(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        transcript_id: str,
    ) -> tuple[dict[str, Any], str] | BffResult:
        current = await self._store.find_versioned_async("transcripts", transcript_id, chronicle_id)
        if current is None or is_deleted(current.document):
            return _json_error(404, _NOT_FOUND)
        memory_id = read_string(current.document, "memoryId")
        if not memory_id:
            return _json_error(409, "Transcript source memory is unavailable")
        memory_current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if memory_current is None or is_deleted(memory_current.document):
            return _json_error(404, _NOT_FOUND)
        denied = await self._authorize_memory_document(
            principal,
            "memories",
            "PATCH",
            context.get("householdId"),
            memory_current.document,
            chronicle_id,
        )
        if denied is not None:
            return denied
        if current.document.get("mediaContentHash"):
            source_error = _validate_transcript_media_source(
                memory_current.document, memory_current.version, current.document
            )
            if source_error is not None:
                return source_error
        return _transcript_dto(current.document), current.version

    async def _authorize_replay_memory(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        memory_id: str,
        method: str,
    ) -> BffResult | None:
        memory = await self._store.find_async("memories", memory_id, chronicle_id)
        if memory is None or is_deleted(memory):
            return _json_error(404, _NOT_FOUND)
        return await self._authorize_memory_document(
            principal,
            "memories",
            method,
            context.get("householdId"),
            memory,
            chronicle_id,
        )

    async def _authorize_memory_document(
        self,
        principal: AuthenticatedPrincipal,
        entity: str,
        method: str,
        household_id: str | None,
        document: dict[str, Any],
        chronicle_id: str | None,
    ) -> BffResult | None:
        decision = await self._authorization.request_scope().authorize_async(
            principal, entity, method, household_id, document, chronicle_id
        )
        if decision.allowed:
            return None
        return _json_error(decision.status_code, decision.message)

    async def _complete_idempotency(
        self,
        principal: AuthenticatedPrincipal,
        doc_id: str | None,
        digest: str | None,
        *,
        lease_owner: str,
        operation: str,
        resource_type: str,
        resource_id: str,
        status_code: int,
        resource_version: str | None = None,
        result_data: dict[str, Any] | None = None,
        parent_resource_id: str | None = None,
    ) -> bool:
        if doc_id is None or digest is None or not lease_owner:
            return False

        def complete(document: dict[str, Any]) -> dict[str, Any] | None:
            if document.get("status") != "pending":
                return None
            if document.get("requestDigest") != digest:
                return None
            if document.get("leaseOwner") != lease_owner:
                return None
            updated = dict(document)
            updated.update(
                {
                    "operation": operation,
                    "resourceType": resource_type,
                    "status": "completed",
                    "resourceId": resource_id,
                    "statusCode": status_code,
                    "completedAt": iso(utc_now()),
                }
            )
            updated.pop("leaseExpiresAt", None)
            if resource_version:
                updated["resourceVersion"] = resource_version
            if parent_resource_id:
                updated["parentResourceId"] = parent_resource_id
            if result_data is not None:
                updated["result"] = result_data
            return updated

        updated = await self._store.mutate_entity_async(
            "idempotencyKeys", doc_id, principal.user_id, complete
        )
        return updated is not None

    async def _cancel_idempotency(
        self,
        doc_id: str | None,
        user_id: str,
        lease_owner: str | None = None,
    ) -> bool:
        if doc_id is None:
            return True
        if not lease_owner:
            return False
        for attempt in range(1, 6):
            current = await self._store.find_versioned_async("idempotencyKeys", doc_id, user_id)
            if current is None:
                return True
            document = current.document
            if document.get("status") != "pending" or document.get("leaseOwner") != lease_owner:
                return False
            if not current.version.strip():
                return False
            if await self._store.delete_if_version_async(
                "idempotencyKeys", doc_id, user_id, current.version
            ):
                return True
            if attempt < 5:
                await asyncio.sleep(0.01 * attempt)
        return False

    @staticmethod
    def _discovery_scopes(
        principal: AuthenticatedPrincipal, grant: dict[str, Any], allowed_scopes: set[str]
    ) -> set[str]:
        scopes = grant.get("scopes")
        if not isinstance(scopes, list):
            return set()
        return {
            scope
            for scope in scopes
            if isinstance(scope, str) and scope in allowed_scopes and principal.has_scope(scope)
        }

    async def _discovery_entry(
        self,
        principal: AuthenticatedPrincipal,
        grant: dict[str, Any],
        allowed_scopes: set[str],
        authorization: BffAuthorizationService,
    ) -> tuple[str, dict[str, Any]] | None:
        if not grant_client_matches(grant, principal):
            return None
        chronicle_id = read_string(grant, "chronicleId")
        household_id = read_string(grant, "householdId")
        granted_scopes = self._discovery_scopes(principal, grant, allowed_scopes)
        if not chronicle_id or not household_id or SCOPE_MEMORY_READ not in granted_scopes:
            return None
        chronicle = await self._store.find_async("chronicles", chronicle_id, None)
        if chronicle is None or is_deleted(chronicle):
            return None
        if read_string(chronicle, "householdId") != household_id:
            return None
        if await authorization.find_membership_async(principal, household_id) is None:
            return None
        return chronicle_id, {
            "id": chronicle_id,
            "name": read_string(chronicle, "name") or "",
            "householdId": household_id,
            "scopes": set(granted_scopes),
        }

    async def list_chronicles_async(
        self, principal: AuthenticatedPrincipal, request: Any
    ) -> BffResult:
        request_id = _request_id(request)
        denied = self._scope_denied(principal, SCOPE_MEMORY_READ)
        if denied is not None:
            return _with_headers(denied, {"X-Request-Id": request_id})
        rate_error = await self._rate_or_error(principal)
        if rate_error is not None:
            return _with_headers(rate_error, {"X-Request-Id": request_id})
        client_id = (principal.client_id or "").strip()
        grants = await self._grants.list_async(principal) if client_id else []
        allowed_scopes = set(self._grants.allowed_scopes)
        by_chronicle: dict[str, dict[str, Any]] = {}
        authorization = self._authorization.request_scope()
        for grant in grants:
            discovery = await self._discovery_entry(principal, grant, allowed_scopes, authorization)
            if discovery is None:
                continue
            chronicle_id, entry = discovery
            target = by_chronicle.setdefault(chronicle_id, entry)
            target["scopes"].update(entry["scopes"])
        chronicles = [
            {**entry, "scopes": sorted(entry["scopes"])} for entry in by_chronicles(by_chronicle)
        ]
        result = _json_result(200, {"chronicles": chronicles})
        return await self._finish(
            principal,
            result,
            request_id,
            operation="chronicles.list",
            resource_type="chronicle",
            resource_id=None,
            household_id=None,
            chronicle_id=None,
        )

    async def _write_context(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        scope: str,
    ) -> tuple[dict[str, Any] | None, BffResult | None]:
        context, error = await self._context_for_chronicle(principal, chronicle_id, scope)
        if error is not None or context is None:
            return None, error
        if not context["membership"].role.can_contribute:
            return None, _json_error(403, "Forbidden")
        rate_error = await self._rate_or_error(principal)
        if rate_error is not None:
            return None, rate_error
        return context, None

    async def _memory_write_input(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        request: Any,
        *,
        creating: bool,
    ) -> tuple[
        dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, BffResult | None
    ]:
        context, error = await self._write_context(principal, chronicle_id, SCOPE_MEMORY_WRITE)
        if error is not None or context is None:
            return None, None, None, error
        payload, body_error = self._parse_body(request.body)
        if body_error is not None or payload is None:
            return context, None, None, body_error or _json_error(400, _INVALID_REQUEST_BODY)
        normalized, validation_error = self._validate_memory_payload(
            payload, creating=creating, role=context["membership"].role
        )
        if validation_error is not None or normalized is None:
            return context, payload, None, validation_error or _json_error(422, _INVALID_REQUEST)
        return context, payload, normalized, None

    async def _update_target(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        household_id: str,
        request: Any,
    ) -> tuple[Any | None, BffResult | None]:
        current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if current is None:
            return None, _json_error(404, _NOT_FOUND)
        decision = await self._authorization.request_scope().authorize_async(
            principal, "memories", "PATCH", household_id, current.document, chronicle_id
        )
        if not decision.allowed:
            return None, _json_error(decision.status_code, decision.message)
        expected = _unquote_etag(request.header("If-Match") if hasattr(request, "header") else None)
        if expected is None:
            return None, _json_error(428, "If-Match header is required")
        if expected != current.version:
            return None, _json_error(412, "ETag conflict")
        return current, None

    async def _media_upload_request(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> tuple[dict[str, Any] | None, BffResult | None]:
        from .upload import BffMultipartParser

        context, error = await self._write_context(principal, chronicle_id, SCOPE_MEDIA_WRITE)
        if error is not None or context is None:
            return None, error
        memory_context, memory_error = await self._write_context(
            principal, chronicle_id, SCOPE_MEMORY_WRITE
        )
        if memory_error is not None or memory_context is None:
            return context, memory_error
        memory = await self._store.find_async("memories", memory_id, chronicle_id)
        if memory is None or is_deleted(memory):
            return context, _json_error(404, _NOT_FOUND)
        denied = await self._authorize_memory_document(
            principal,
            "memories",
            "PATCH",
            context["householdId"],
            memory,
            chronicle_id,
        )
        if denied is not None:
            return context, denied
        parsed = await BffMultipartParser.parse_async(request.header("Content-Type"), request.body)
        if parsed.too_large:
            return context, _json_error(413, "Upload exceeds maximum size")
        if parsed.form is None or parsed.form.file is None:
            return context, _json_error(422, "file is required")
        fields = parsed.form.fields
        if (fields.get("chronicle_id") or "").strip() != chronicle_id or (
            fields.get("memory_id") or ""
        ).strip() != memory_id:
            return context, _json_error(422, "chronicle_id and memory_id must match the path")
        return context, None

    async def _transcript_preflight(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, BffResult | None]:
        context, error = await self._write_context(principal, chronicle_id, SCOPE_TRANSCRIPT_WRITE)
        if error is not None or context is None:
            return None, None, error
        current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if current is None or is_deleted(current.document):
            return context, None, _json_error(404, _NOT_FOUND)
        denied = await self._authorize_memory_document(
            principal,
            "memories",
            "PATCH",
            context["householdId"],
            current.document,
            chronicle_id,
        )
        if denied is not None:
            return context, None, denied
        payload, body_error = self._parse_body(request.body)
        if body_error is not None or payload is None:
            return context, None, body_error or _json_error(400, _INVALID_REQUEST_BODY)
        normalized, validation_error = self._validate_transcript_payload(payload, memory_id)
        if validation_error is not None or normalized is None:
            return context, None, validation_error or _json_error(422, _INVALID_REQUEST)
        source_error = _validate_transcript_media_source(
            current.document, current.version, normalized
        )
        if source_error is not None:
            return context, None, source_error
        return context, {"payload": payload, "normalized": normalized}, None

    async def _finish_error(
        self,
        principal: AuthenticatedPrincipal | None,
        error: BffResult,
        request_id: str,
        *,
        operation: str,
        resource_type: str,
        resource_id: str | None,
        household_id: str | None,
        chronicle_id: str | None,
        grant_id: str | None = None,
    ) -> BffResult:
        return await self._finish(
            principal,
            error,
            request_id,
            operation=operation,
            resource_type=resource_type,
            resource_id=resource_id,
            household_id=household_id,
            chronicle_id=chronicle_id,
            grant_id=grant_id,
        )

    async def _finish_input_error(
        self,
        principal: AuthenticatedPrincipal,
        error: BffResult,
        request_id: str,
        *,
        operation: str,
        resource_type: str,
        resource_id: str | None,
        context: dict[str, Any] | None,
        chronicle_id: str | None,
    ) -> BffResult:
        household_id = context.get("householdId") if isinstance(context, dict) else None
        grant = context.get("grant") if isinstance(context, dict) else None
        return await self._finish_error(
            principal,
            error,
            request_id,
            operation=operation,
            resource_type=resource_type,
            resource_id=resource_id,
            household_id=household_id,
            chronicle_id=chronicle_id,
            grant_id=_grant_id(grant),
        )

    @staticmethod
    def _memory_id_for_key(principal: AuthenticatedPrincipal, key: str) -> str:
        return str(
            Uuid5.create(
                f"memory-idem|{principal.identity_provider.lower()}|{principal.user_id}|{key}"
            )
        )

    async def _recover_committed_create(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        key: str | None,
        doc_id: str | None,
        idem: dict[str, Any] | None,
        request_id: str,
    ) -> BffResult | None:
        digest = _pending_idem_digest(idem)
        if doc_id is None or key is None or digest is None:
            return None
        memory_id = self._memory_id_for_key(principal, key)
        current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if current is None or is_deleted(current.document):
            return None
        if read_string(current.document, "idempotencyDigest") != _idempotency_marker(
            doc_id, digest
        ):
            return None
        denied = await self._authorize_memory_document(
            principal,
            "memories",
            "PATCH",
            context["householdId"],
            current.document,
            chronicle_id,
        )
        if denied is not None:
            return await self._finish_input_error(
                principal,
                denied,
                request_id,
                operation=_OP_MEMORIES_CREATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        if (
            await self._prepare_recovery_lease(
                principal, doc_id, idem, _OP_MEMORIES_CREATE, key, digest
            )
            is None
        ):
            return None
        error = await self._finalize_pending_idempotency(
            principal,
            doc_id,
            digest,
            idem,
            operation=_OP_MEMORIES_CREATE,
            resource_type="memory",
            resource_id=memory_id,
            status_code=201,
            resource_version=current.version,
        )
        if error is not None:
            return await self._finish_input_error(
                principal,
                error,
                request_id,
                operation=_OP_MEMORIES_CREATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        response = _with_headers(
            _json_result(201, _memory_dto(current.document)), _etag_headers(current.version)
        )
        return await self._finish(
            principal,
            response,
            request_id,
            operation=_OP_MEMORIES_CREATE,
            resource_type="memory",
            resource_id=memory_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )

    async def _recover_committed_update(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        memory_id: str,
        key: str | None,
        doc_id: str | None,
        idem: dict[str, Any] | None,
        request_id: str,
    ) -> BffResult | None:
        digest = _pending_idem_digest(idem)
        if doc_id is None or key is None or digest is None:
            return None
        current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if current is None or is_deleted(current.document):
            return None
        if read_string(current.document, "idempotencyDigest") != _idempotency_marker(
            doc_id, digest
        ):
            return None
        denied = await self._authorize_memory_document(
            principal,
            "memories",
            "PATCH",
            context["householdId"],
            current.document,
            chronicle_id,
        )
        if denied is not None:
            return await self._finish_input_error(
                principal,
                denied,
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        if (
            await self._prepare_recovery_lease(
                principal, doc_id, idem, _OP_MEMORIES_UPDATE, key, digest
            )
            is None
        ):
            return None
        error = await self._finalize_pending_idempotency(
            principal,
            doc_id,
            digest,
            idem,
            operation=_OP_MEMORIES_UPDATE,
            resource_type="memory",
            resource_id=memory_id,
            status_code=200,
            resource_version=current.version,
        )
        if error is not None:
            return await self._finish_input_error(
                principal,
                error,
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        response = _with_headers(
            _json_result(200, _memory_dto(current.document)), _etag_headers(current.version)
        )
        return await self._finish(
            principal,
            response,
            request_id,
            operation=_OP_MEMORIES_UPDATE,
            resource_type="memory",
            resource_id=memory_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )

    async def _recover_committed_media(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        memory_id: str,
        content_hash: str,
        key: str | None,
        doc_id: str | None,
        idem: dict[str, Any] | None,
        request_id: str,
    ) -> BffResult | None:
        digest = _pending_idem_digest(idem)
        if doc_id is None or key is None or digest is None:
            return None
        current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if current is None or is_deleted(current.document):
            return None
        if read_string(current.document, "idempotencyDigest") != _idempotency_marker(
            doc_id, digest
        ):
            return None
        payload = _media_result_from_memory(current.document, content_hash)
        if payload is None:
            return None
        denied = await self._authorize_memory_document(
            principal,
            "memories",
            "PATCH",
            context["householdId"],
            current.document,
            chronicle_id,
        )
        if denied is not None:
            return await self._finish_input_error(
                principal,
                denied,
                request_id,
                operation=_OP_MEDIA_ATTACH,
                resource_type="media",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        if (
            await self._prepare_recovery_lease(
                principal, doc_id, idem, _OP_MEDIA_ATTACH, key, digest
            )
            is None
        ):
            return None
        error = await self._finalize_pending_idempotency(
            principal,
            doc_id,
            digest,
            idem,
            operation=_OP_MEDIA_ATTACH,
            resource_type="media",
            resource_id=memory_id,
            status_code=200,
            result_data=payload,
        )
        if error is not None:
            return await self._finish_input_error(
                principal,
                error,
                request_id,
                operation=_OP_MEDIA_ATTACH,
                resource_type="media",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        return await self._finish(
            principal,
            _json_result(200, payload),
            request_id,
            operation=_OP_MEDIA_ATTACH,
            resource_type="media",
            resource_id=memory_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )

    async def _recover_committed_transcript(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        memory_id: str,
        normalized: dict[str, Any],
        key: str | None,
        doc_id: str | None,
        idem: dict[str, Any] | None,
        request_id: str,
    ) -> BffResult | None:
        digest = _pending_idem_digest(idem)
        if doc_id is None or key is None or digest is None:
            return None
        transcript_id = _transcript_id(principal, chronicle_id, memory_id, normalized, key)
        versioned = await self._store.find_versioned_async(
            "transcripts", transcript_id, chronicle_id
        )
        if versioned is None or is_deleted(versioned.document):
            return None
        if read_string(versioned.document, "idempotencyDigest") != _idempotency_marker(
            doc_id, digest
        ):
            return None
        if (
            await self._prepare_recovery_lease(
                principal, doc_id, idem, _OP_TRANSCRIPT_SUBMIT, key, digest
            )
            is None
        ):
            return None
        error = await self._finalize_pending_idempotency(
            principal,
            doc_id,
            digest,
            idem,
            operation=_OP_TRANSCRIPT_SUBMIT,
            resource_type="transcript",
            resource_id=transcript_id,
            status_code=201,
            resource_version=versioned.version,
            parent_resource_id=memory_id,
        )
        if error is not None:
            return await self._finish_input_error(
                principal,
                error,
                request_id,
                operation=_OP_TRANSCRIPT_SUBMIT,
                resource_type="transcript",
                resource_id=transcript_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        response = _with_headers(
            _json_result(201, _transcript_dto(versioned.document)),
            _etag_headers(versioned.version),
        )
        return await self._finish(
            principal,
            response,
            request_id,
            operation=_OP_TRANSCRIPT_SUBMIT,
            resource_type="transcript",
            resource_id=transcript_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )

    async def create_memory_async(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        request: Any,
    ) -> BffResult:
        request_id = _request_id(request)
        context, payload, normalized, error = await self._memory_write_input(
            principal, chronicle_id, request, creating=True
        )
        if error is not None or context is None or payload is None or normalized is None:
            return await self._finish_input_error(
                principal,
                error or _json_error(422, _INVALID_REQUEST),
                request_id,
                operation=_OP_MEMORIES_CREATE,
                resource_type="memory",
                resource_id=None,
                context=context,
                chronicle_id=chronicle_id,
            )
        key, doc_id, idem, idem_error = await self._begin_idempotency(
            principal, request, _OP_MEMORIES_CREATE, {"chronicleId": chronicle_id, **payload}
        )
        if idem_error is not None:
            return await self._finish_input_error(
                principal,
                idem_error,
                request_id,
                operation=_OP_MEMORIES_CREATE,
                resource_type="memory",
                resource_id=None,
                context=context,
                chronicle_id=chronicle_id,
            )
        recovered = await self._recover_committed_create(
            principal, context, chronicle_id, key, doc_id, idem, request_id
        )
        if recovered is not None:
            return recovered
        replay = await self._idempotency_replay(
            principal,
            idem,
            request_id,
            operation=_OP_MEMORIES_CREATE,
            context=context,
            chronicle_id=chronicle_id,
            resource_type="memory",
        )
        if replay is not None:
            return replay
        digest = _pending_idem_digest(idem)
        lease = _pending_idem_lease(idem)
        if not await self._idempotency_lease_valid(principal, doc_id, lease):
            return await self._finish_input_error(
                principal,
                _json_error(409, _IDEMPOTENCY_OWNERSHIP_CHANGED),
                request_id,
                operation=_OP_MEMORIES_CREATE,
                resource_type="memory",
                resource_id=None,
                context=context,
                chronicle_id=chronicle_id,
            )
        marker = _idempotency_marker(doc_id, digest)
        write_request = await self._build_memory_write_request(
            principal, context, chronicle_id, normalized, key, marker
        )
        try:
            saved = await self._memory_writer.process_async(write_request)
        except Exception:
            await self._cancel_idempotency(doc_id, principal.user_id, lease)
            return await self._finish_input_error(
                principal,
                _json_error(500, "Memory persistence failed"),
                request_id,
                operation=_OP_MEMORIES_CREATE,
                resource_type="memory",
                resource_id=None,
                context=context,
                chronicle_id=chronicle_id,
            )
        versioned = await self._store.find_versioned_async("memories", saved.id, chronicle_id)
        document = versioned.document if versioned is not None else saved.to_dict()
        version = versioned.version if versioned is not None else ""
        error_result = await self._finalize_pending_idempotency(
            principal,
            doc_id,
            digest,
            idem,
            operation=_OP_MEMORIES_CREATE,
            resource_type="memory",
            resource_id=saved.id,
            status_code=201,
            resource_version=version,
        )
        if error_result is not None:
            return await self._finish_input_error(
                principal,
                error_result,
                request_id,
                operation=_OP_MEMORIES_CREATE,
                resource_type="memory",
                resource_id=saved.id,
                context=context,
                chronicle_id=chronicle_id,
            )
        result = _with_headers(_json_result(201, _memory_dto(document)), _etag_headers(version))
        return await self._finish(
            principal,
            result,
            request_id,
            operation=_OP_MEMORIES_CREATE,
            resource_type="memory",
            resource_id=saved.id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )

    async def _build_memory_write_request(
        self,
        principal: AuthenticatedPrincipal,
        context: dict[str, Any],
        chronicle_id: str,
        normalized: dict[str, Any],
        key: str | None,
        idempotency_digest: str | None,
    ) -> MemoryWriteRequest:
        contributor_id = context["membership"].contributor_id
        contributor = await self._store.find_async(
            "contributors", contributor_id, context["householdId"]
        )
        memory_id = self._memory_id_for_key(principal, key) if key else None
        return MemoryWriteRequest(
            chronicle_id=chronicle_id,
            contributor_id=contributor_id,
            alias=_contributor_alias(contributor, chronicle_id, principal),
            text=normalized["text"],
            household_id=context["householdId"],
            id=memory_id,
            date=normalized.get("date"),
            topic=normalized.get("topic"),
            milestone=normalized.get("milestone"),
            author_name=_contributor_name(contributor, principal),
            author_relation=_contributor_relation(contributor),
            is_private=bool(normalized.get("isPrivate", False)),
            tags=tuple(normalized.get("tags", ())),
            source="contributor-api",
            idempotency_digest=idempotency_digest,
        )

    async def list_memories_async(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        request: Any,
    ) -> BffResult:
        request_id = _request_id(request)
        context, error = await self._context_for_chronicle(
            principal, chronicle_id, SCOPE_MEMORY_READ
        )
        if error is not None or context is None:
            return await self._finish_input_error(
                principal,
                error or _json_error(403, "Forbidden"),
                request_id,
                operation=_OP_MEMORIES_SEARCH,
                resource_type="memory",
                resource_id=None,
                context=context,
                chronicle_id=chronicle_id,
            )
        rate_error = await self._rate_or_error(principal)
        if rate_error is not None:
            return await self._finish_input_error(
                principal,
                rate_error,
                request_id,
                operation=_OP_MEMORIES_SEARCH,
                resource_type="memory",
                resource_id=None,
                context=context,
                chronicle_id=chronicle_id,
            )
        filters, bounds_error = _parse_search_bounds(request.query())
        if bounds_error is not None:
            return await self._finish_input_error(
                principal,
                bounds_error,
                request_id,
                operation=_OP_MEMORIES_SEARCH,
                resource_type="memory",
                resource_id=None,
                context=context,
                chronicle_id=chronicle_id,
            )
        membership = context["membership"]
        store_query = MemoryCollectionQuery(
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            chronicle_ids=(chronicle_id,),
            contributor_filter=None,
            visibility=MemoryQueryVisibility(
                role=membership.role,
                contributor_id=membership.contributor_id,
                user_id=membership.user_id,
            ),
            include_deleted=False,
            since=None,
            offset=filters["offset"],
            limit=filters["limit"],
            search_text=filters["q"] or None,
            tag_filter=filters["tag"] or None,
            date_from=filters["from"],
            date_to=filters["to"],
        )
        documents = await self._store.query_memories_async(store_query)
        visible = []
        auth_scope = self._authorization.request_scope()
        for document in documents:
            if await auth_scope.can_read_document_async(principal, "memories", document):
                visible.append(_memory_dto(document))
        if hasattr(self._store, "count_memories_async"):
            total = await self._store.count_memories_async(store_query)
        else:
            total = store_query.offset + len(visible)
        offset, limit = filters["offset"], filters["limit"]
        response = _json_result(
            200,
            {
                "items": visible,
                "limit": limit,
                "offset": offset,
                "hasMore": offset + len(visible) < total,
                "total": total,
            },
        )
        return await self._finish(
            principal,
            response,
            request_id,
            operation=_OP_MEMORIES_SEARCH,
            resource_type="memory",
            resource_id=None,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
        )

    async def get_memory_async(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> BffResult:
        request_id = _request_id(request)
        context, error = await self._read_context(principal, chronicle_id, memory_id, request)
        if error is not None or context is None:
            return await self._finish_input_error(
                principal,
                error or _json_error(403, "Forbidden"),
                request_id,
                operation="memories.get",
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        current = await self._store.find_versioned_async("memories", memory_id, chronicle_id)
        if current is None or is_deleted(current.document):
            read = _json_error(404, _NOT_FOUND)
        else:
            denied = await self._authorize_memory_document(
                principal,
                "memories",
                "GET",
                context["householdId"],
                current.document,
                chronicle_id,
            )
            read = (
                denied
                if denied is not None
                else _with_headers(
                    _json_result(200, _memory_dto(current.document)),
                    _etag_headers(current.version),
                )
            )
        return await self._finish(
            principal,
            read,
            request_id,
            operation="memories.get",
            resource_type="memory",
            resource_id=memory_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
        )

    async def _read_context(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> tuple[dict[str, Any] | None, BffResult | None]:
        _ = memory_id
        context, error = await self._context_for_chronicle(
            principal, chronicle_id, SCOPE_MEMORY_READ
        )
        if error is not None:
            return None, error
        rate_error = await self._rate_or_error(principal)
        if rate_error is not None:
            return context, rate_error
        _ = request
        return context, None

    async def update_memory_async(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> BffResult:
        request_id = _request_id(request)
        context, payload, normalized, error = await self._memory_write_input(
            principal, chronicle_id, request, creating=False
        )
        if error is not None or context is None or payload is None or normalized is None:
            return await self._finish_input_error(
                principal,
                error or _json_error(422, _INVALID_REQUEST),
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        key, doc_id, idem, idem_error = await self._begin_idempotency(
            principal,
            request,
            _OP_MEMORIES_UPDATE,
            {"chronicleId": chronicle_id, "memoryId": memory_id, **payload},
        )
        if idem_error is not None:
            return await self._finish_input_error(
                principal,
                idem_error,
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        recovered = await self._recover_committed_update(
            principal, context, chronicle_id, memory_id, key, doc_id, idem, request_id
        )
        if recovered is not None:
            return recovered
        replay = await self._idempotency_replay(
            principal,
            idem,
            request_id,
            operation=_OP_MEMORIES_UPDATE,
            context=context,
            chronicle_id=chronicle_id,
            resource_type="memory",
        )
        if replay is not None:
            return replay
        digest = _pending_idem_digest(idem)
        lease = _pending_idem_lease(idem)
        current, target_error = await self._update_target(
            principal, chronicle_id, memory_id, context["householdId"], request
        )
        if target_error is not None or current is None:
            await self._cancel_idempotency(doc_id, principal.user_id, lease)
            return await self._finish_input_error(
                principal,
                target_error or _json_error(404, _NOT_FOUND),
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        candidate = dict(current.document)
        _apply_memory_updates(candidate, normalized)
        candidate.pop("_etag", None)
        candidate["updatedAt"] = iso(utc_now())
        marker = _idempotency_marker(doc_id, digest)
        if marker:
            candidate["idempotencyDigest"] = marker
        if not await self._idempotency_lease_valid(principal, doc_id, lease):
            return await self._finish_input_error(
                principal,
                _json_error(409, _IDEMPOTENCY_OWNERSHIP_CHANGED),
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        replaced = await self._store.replace_if_version_async(
            "memories", candidate, current.version
        )
        if replaced is None:
            await self._cancel_idempotency(doc_id, principal.user_id, lease)
            return await self._finish_input_error(
                principal,
                _json_error(409, "Concurrent update conflict"),
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        error_result = await self._finalize_pending_idempotency(
            principal,
            doc_id,
            digest,
            idem,
            operation=_OP_MEMORIES_UPDATE,
            resource_type="memory",
            resource_id=memory_id,
            status_code=200,
            resource_version=replaced.version,
        )
        if error_result is not None:
            return await self._finish_input_error(
                principal,
                error_result,
                request_id,
                operation=_OP_MEMORIES_UPDATE,
                resource_type="memory",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        response = _with_headers(
            _json_result(200, _memory_dto(replaced.document)), _etag_headers(replaced.version)
        )
        return await self._finish(
            principal,
            response,
            request_id,
            operation=_OP_MEMORIES_UPDATE,
            resource_type="memory",
            resource_id=memory_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )

    async def attach_media_async(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> BffResult:
        request_id = _request_id(request)
        context, media_error = await self._media_upload_request(
            principal, chronicle_id, memory_id, request
        )
        if media_error is not None or context is None:
            return await self._finish_input_error(
                principal,
                media_error or _json_error(422, "Invalid upload"),
                request_id,
                operation=_OP_MEDIA_ATTACH,
                resource_type="media",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        from .upload import BffMultipartParser

        parsed = await BffMultipartParser.parse_async(request.header("Content-Type"), request.body)
        assert parsed.form is not None and parsed.form.file is not None
        digest = hashlib.sha256(parsed.form.file.data).hexdigest()
        key, doc_id, idem, idem_error = await self._begin_idempotency(
            principal,
            request,
            _OP_MEDIA_ATTACH,
            {
                "chronicleId": chronicle_id,
                "memoryId": memory_id,
                "hash": digest,
                "size": parsed.form.file.size,
            },
        )
        if idem_error is not None:
            return await self._finish_input_error(
                principal,
                idem_error,
                request_id,
                operation=_OP_MEDIA_ATTACH,
                resource_type="media",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        recovered = await self._recover_committed_media(
            principal,
            context,
            chronicle_id,
            memory_id,
            digest,
            key,
            doc_id,
            idem,
            request_id,
        )
        if recovered is not None:
            return recovered
        replay = await self._idempotency_replay(
            principal,
            idem,
            request_id,
            operation=_OP_MEDIA_ATTACH,
            context=context,
            chronicle_id=chronicle_id,
            resource_type="media",
        )
        if replay is not None:
            return replay
        idem_digest = _pending_idem_digest(idem)
        lease = _pending_idem_lease(idem)
        if not await self._idempotency_lease_valid(principal, doc_id, lease):
            return await self._finish_input_error(
                principal,
                _json_error(409, _IDEMPOTENCY_OWNERSHIP_CHANGED),
                request_id,
                operation=_OP_MEDIA_ATTACH,
                resource_type="media",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        result = await self._upload.upload_async(
            principal,
            request.header("Content-Type"),
            request.body,
            idempotency_digest=_idempotency_marker(doc_id, idem_digest),
        )
        if result.status_code == 200:
            error_result = await self._finalize_pending_idempotency(
                principal,
                doc_id,
                idem_digest,
                idem,
                operation=_OP_MEDIA_ATTACH,
                resource_type="media",
                resource_id=memory_id,
                status_code=200,
                result_data=json.loads(result.body),
            )
            if error_result is not None:
                return await self._finish_input_error(
                    principal,
                    error_result,
                    request_id,
                    operation=_OP_MEDIA_ATTACH,
                    resource_type="media",
                    resource_id=memory_id,
                    context=context,
                    chronicle_id=chronicle_id,
                )
        else:
            await self._cancel_idempotency(doc_id, principal.user_id, lease)
        return await self._finish(
            principal,
            result,
            request_id,
            operation=_OP_MEDIA_ATTACH,
            resource_type="media",
            resource_id=memory_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )

    async def get_media_async(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> BffResult:
        request_id = _request_id(request)
        context, error = await self._context_for_chronicle(
            principal, chronicle_id, SCOPE_MEDIA_READ
        )
        if error is not None or context is None:
            return await self._finish_input_error(
                principal,
                error or _json_error(403, "Forbidden"),
                request_id,
                operation=_OP_MEDIA_GET,
                resource_type="media",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        rate_error = await self._rate_or_error(principal)
        if rate_error is not None:
            return await self._finish_input_error(
                principal,
                rate_error,
                request_id,
                operation=_OP_MEDIA_GET,
                resource_type="media",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        result = await self._media.get_async(
            principal,
            memory_id,
            {**request.query(), "chronicleId": chronicle_id},
            request.header("Range"),
        )
        return await self._finish(
            principal,
            result,
            request_id,
            operation=_OP_MEDIA_GET,
            resource_type="media",
            resource_id=memory_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
        )

    async def submit_transcript_async(
        self,
        principal: AuthenticatedPrincipal,
        chronicle_id: str,
        memory_id: str,
        request: Any,
    ) -> BffResult:
        request_id = _request_id(request)
        context, data, error = await self._transcript_preflight(
            principal, chronicle_id, memory_id, request
        )
        if error is not None or context is None or data is None:
            return await self._finish_input_error(
                principal,
                error or _json_error(422, "Invalid transcript"),
                request_id,
                operation=_OP_TRANSCRIPT_SUBMIT,
                resource_type="transcript",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        payload, normalized = data["payload"], data["normalized"]
        key, doc_id, idem, idem_error = await self._begin_idempotency(
            principal,
            request,
            _OP_TRANSCRIPT_SUBMIT,
            {"chronicleId": chronicle_id, "memoryId": memory_id, **payload},
        )
        if idem_error is not None:
            return await self._finish_input_error(
                principal,
                idem_error,
                request_id,
                operation=_OP_TRANSCRIPT_SUBMIT,
                resource_type="transcript",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        recovered = await self._recover_committed_transcript(
            principal,
            context,
            chronicle_id,
            memory_id,
            normalized,
            key,
            doc_id,
            idem,
            request_id,
        )
        if recovered is not None:
            return recovered
        replay = await self._idempotency_replay(
            principal,
            idem,
            request_id,
            operation=_OP_TRANSCRIPT_SUBMIT,
            context=context,
            chronicle_id=chronicle_id,
            resource_type="transcript",
        )
        if replay is not None:
            return replay
        digest = _pending_idem_digest(idem)
        lease = _pending_idem_lease(idem)
        if not await self._idempotency_lease_valid(principal, doc_id, lease):
            return await self._finish_input_error(
                principal,
                _json_error(409, _IDEMPOTENCY_OWNERSHIP_CHANGED),
                request_id,
                operation=_OP_TRANSCRIPT_SUBMIT,
                resource_type="transcript",
                resource_id=memory_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        transcript_id = _transcript_id(principal, chronicle_id, memory_id, normalized, key)
        transcript = _build_transcript(
            transcript_id,
            context,
            principal,
            chronicle_id,
            memory_id,
            normalized,
            idempotency_digest=_idempotency_marker(doc_id, digest),
        )
        created = await self._store.create_if_absent_async("transcripts", transcript)
        versioned = await self._store.find_versioned_async(
            "transcripts", transcript_id, chronicle_id
        )
        if versioned is None:
            await self._cancel_idempotency(doc_id, principal.user_id, lease)
            return await self._finish_input_error(
                principal,
                _json_error(500, "Transcript persistence failed"),
                request_id,
                operation=_OP_TRANSCRIPT_SUBMIT,
                resource_type="transcript",
                resource_id=transcript_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        status_code = 201 if created else 200
        error_result = await self._finalize_pending_idempotency(
            principal,
            doc_id,
            digest,
            idem,
            operation=_OP_TRANSCRIPT_SUBMIT,
            resource_type="transcript",
            resource_id=transcript_id,
            status_code=status_code,
            resource_version=versioned.version,
            parent_resource_id=memory_id,
        )
        if error_result is not None:
            return await self._finish_input_error(
                principal,
                error_result,
                request_id,
                operation=_OP_TRANSCRIPT_SUBMIT,
                resource_type="transcript",
                resource_id=transcript_id,
                context=context,
                chronicle_id=chronicle_id,
            )
        result = _with_headers(
            _json_result(status_code, _transcript_dto(versioned.document)),
            _etag_headers(versioned.version),
        )
        return await self._finish(
            principal,
            result,
            request_id,
            operation=_OP_TRANSCRIPT_SUBMIT,
            resource_type="transcript",
            resource_id=transcript_id,
            household_id=context["householdId"],
            chronicle_id=chronicle_id,
            grant_id=_grant_id(context["grant"]),
            fail_closed=True,
        )


def by_chronicles(values: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [values[key] for key in sorted(values)]


def _grant_id(grant: Any) -> str | None:
    if isinstance(grant, GrantAuthorization):
        return read_string(grant.grant, "id")
    return None


def _etag_headers(version: str | None) -> dict[str, str]:
    return {"ETag": f'"{version}"'} if version else {}


def _contributor_alias(
    contributor: dict[str, Any] | None, chronicle_id: str, principal: AuthenticatedPrincipal
) -> str:
    if contributor is not None:
        alias = display_alias_for(contributor.get("displayAlias"), chronicle_id)
        if alias:
            return alias
        name = read_string(contributor, "name")
        if name and name.strip():
            return name.strip()
    return principal.user_details.strip() or principal.user_id


def _contributor_name(contributor: dict[str, Any] | None, principal: AuthenticatedPrincipal) -> str:
    if contributor is not None:
        name = read_string(contributor, "name")
        if name and name.strip():
            return name.strip()
    return principal.user_details.strip() or principal.user_id


def _contributor_relation(contributor: dict[str, Any] | None) -> str:
    if contributor is None:
        return ""
    return (
        read_string(contributor, "canonicalRelation") or read_string(contributor, "relation") or ""
    )


def _validate_private_field(
    payload: dict[str, Any], normalized: dict[str, Any], role: MemoryWellRole
) -> BffResult | None:
    if "isPrivate" not in payload:
        return None
    if not isinstance(payload["isPrivate"], bool):
        return _json_error(422, "isPrivate must be a boolean")
    if role is not MemoryWellRole.OWNER:
        return _json_error(403, "Only Owners may set isPrivate")
    normalized["isPrivate"] = payload["isPrivate"]
    return None


def _validate_optional_fields(
    payload: dict[str, Any], normalized: dict[str, Any]
) -> BffResult | None:
    for field, limit in (("topic", 100), ("milestone", 200)):
        error = _validate_optional_text(payload, normalized, field, limit)
        if error is not None:
            return error
    return None


def _validate_transcript_text(
    payload: dict[str, Any], normalized: dict[str, Any]
) -> BffResult | None:
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        return _json_error(422, _TEXT_REQUIRED)
    if len(text) > _MAX_TRANSCRIPT:
        return _json_error(422, "text is too long")
    normalized["text"] = text
    return None


def _validate_transcript_language(
    payload: dict[str, Any], normalized: dict[str, Any]
) -> BffResult | None:
    language = payload.get("language")
    if language is None:
        return None
    if not isinstance(language, str) or not language.strip() or len(language.strip()) > 32:
        return _json_error(422, "language is invalid")
    normalized["language"] = language.strip()
    return None


def _validate_transcript_source(
    payload: dict[str, Any], normalized: dict[str, Any]
) -> BffResult | None:
    source = payload.get("source")
    if source is None:
        return None
    if not isinstance(source, str) or not source.strip() or len(source.strip()) > 64:
        return _json_error(422, "source is invalid")
    normalized["source"] = source.strip()
    return None


def _validate_transcript_duration(
    payload: dict[str, Any], normalized: dict[str, Any]
) -> BffResult | None:
    duration = payload.get("durationSeconds")
    if duration is None:
        return None
    if isinstance(duration, bool) or not isinstance(duration, int | float):
        return _json_error(422, "durationSeconds is invalid")
    if duration < 0 or duration > 86400:
        return _json_error(422, "durationSeconds is out of range")
    normalized["durationSeconds"] = float(duration)
    return None


def _validate_transcript_memory_id(payload: dict[str, Any], memory_id: str) -> BffResult | None:
    supplied_memory = payload.get("memoryId")
    if supplied_memory is None:
        return None
    if not isinstance(supplied_memory, str) or not supplied_memory.strip():
        return _json_error(422, "memoryId must be a non-empty string")
    if supplied_memory.strip() != memory_id:
        return _json_error(422, "memoryId must match the path")
    return None


def _validate_transcript_media_hash(
    payload: dict[str, Any], normalized: dict[str, Any]
) -> BffResult | None:
    candidates: list[str] = []
    for key in ("mediaContentHash", "sourceMediaHash"):
        if key not in payload:
            continue
        value = payload[key]
        if not isinstance(value, str) or not _HASH_PATTERN.match(value.strip()):
            return _json_error(422, f"{key} must be a SHA-256 hex digest")
        candidates.append(value.strip().lower())
    if not candidates:
        return _json_error(422, "mediaContentHash is required")
    if len(set(candidates)) > 1:
        return _json_error(422, "mediaContentHash and sourceMediaHash conflict")
    normalized["mediaContentHash"] = candidates[0]
    return None


def _validate_transcript_media_version(
    payload: dict[str, Any], normalized: dict[str, Any]
) -> BffResult | None:
    version = payload.get("mediaVersion")
    if version is None:
        return None
    if not isinstance(version, str) or not version.strip() or len(version.strip()) > 256:
        return _json_error(422, "mediaVersion is invalid")
    normalized["mediaVersion"] = version.strip()
    return None


def _validate_transcript_target(
    payload: dict[str, Any], normalized: dict[str, Any], memory_id: str
) -> BffResult | None:
    for validator in (
        lambda: _validate_transcript_memory_id(payload, memory_id),
        lambda: _validate_transcript_media_hash(payload, normalized),
        lambda: _validate_transcript_media_version(payload, normalized),
    ):
        error = validator()
        if error is not None:
            return error
    return None


def _audio_media(document: dict[str, Any]) -> dict[str, Any] | None:
    media = document.get("audioMedia")
    return dict(media) if isinstance(media, dict) else None


def _audio_media_hash(document: dict[str, Any]) -> str | None:
    media = _audio_media(document)
    if media is None:
        return None
    content_hash = media.get("contentHash")
    if isinstance(content_hash, str) and _HASH_PATTERN.match(content_hash.strip()):
        return content_hash.strip().lower()
    blob_name = media.get("blobName")
    if isinstance(blob_name, str):
        for part in re.split(r"[/\\.]", blob_name):
            if _HASH_PATTERN.match(part):
                return part.lower()
    return None


def _validate_transcript_media_source(
    memory: dict[str, Any], memory_version: str, normalized: dict[str, Any]
) -> BffResult | None:
    media_hash = _audio_media_hash(memory)
    if media_hash is None:
        return _json_error(422, "Memory has no source audio media")
    supplied_hash = normalized.get("mediaContentHash")
    if not isinstance(supplied_hash, str) or supplied_hash.lower() != media_hash:
        return _json_error(409, "Transcript source media does not match the memory")
    supplied_version = normalized.get("mediaVersion")
    if isinstance(supplied_version, str) and supplied_version not in {
        memory_version,
        media_hash,
    }:
        return _json_error(409, "Transcript source media version is stale")
    media = _audio_media(memory) or {}
    normalized["mediaContainer"] = read_string(media, "container")
    normalized["mediaBlobName"] = read_string(media, "blobName")
    if memory_version and memory_version.strip():
        normalized["sourceMemoryVersion"] = memory_version
    return None


def _transcript_id(
    _principal: AuthenticatedPrincipal,
    chronicle_id: str,
    memory_id: str,
    normalized: dict[str, Any],
    _key: str | None,
) -> str:
    digest = hashlib.sha256(normalized["text"].encode()).hexdigest()
    media_hash = normalized.get("mediaContentHash") or ""
    return str(Uuid5.create(f"transcript|{chronicle_id}|{memory_id}|{digest}|{media_hash}"))


def _media_payload_from_document(media: Mapping[str, Any], stored_hash: str) -> dict[str, Any]:
    derived = media.get("derived")
    derived_map = (
        {str(key): str(value) for key, value in derived.items()}
        if isinstance(derived, Mapping)
        else {}
    )
    payload: dict[str, Any] = {
        "filename": read_string(media, "originalFilename") or "",
        "size": media.get("size") if isinstance(media.get("size"), int) else 0,
        "content_type": read_string(media, "contentType") or "",
        "kind": read_string(media, "kind") or "",
        "content_hash": stored_hash,
        "container": read_string(media, "container") or "",
        "blob_name": read_string(media, "blobName") or "",
        "status": "stored",
        "derived_variants": sorted(derived_map),
    }
    if derived_map:
        payload["derived"] = derived_map
    return payload


def _media_result_from_memory(
    memory: Mapping[str, Any], content_hash: str
) -> dict[str, Any] | None:
    expected = content_hash.lower()
    for field in ("photoMedia", "audioMedia"):
        media = memory.get(field)
        if not isinstance(media, Mapping):
            continue
        stored_hash = read_string(media, "contentHash")
        if stored_hash is not None and stored_hash.lower() == expected:
            return _media_payload_from_document(media, stored_hash)
    return None


def _build_transcript(
    transcript_id: str,
    context: dict[str, Any],
    principal: AuthenticatedPrincipal,
    chronicle_id: str,
    memory_id: str,
    normalized: dict[str, Any],
    *,
    idempotency_digest: str | None = None,
) -> dict[str, Any]:
    now = iso(utc_now())
    transcript = {
        "id": transcript_id,
        "householdId": context["householdId"],
        "chronicleId": chronicle_id,
        "memoryId": memory_id,
        "contributorId": context["membership"].contributor_id,
        "userId": principal.user_id,
        "identityProvider": principal.identity_provider,
        "source": normalized.get("source") or "contributor",
        "text": normalized["text"],
        "language": normalized.get("language"),
        "durationSeconds": normalized.get("durationSeconds"),
        "mediaContentHash": normalized.get("mediaContentHash"),
        "mediaContainer": normalized.get("mediaContainer"),
        "mediaBlobName": normalized.get("mediaBlobName"),
        "sourceMemoryVersion": normalized.get("sourceMemoryVersion"),
        "status": "submitted",
        "createdAt": now,
        "updatedAt": now,
    }
    if idempotency_digest:
        transcript["idempotencyDigest"] = idempotency_digest
    return transcript


def _validate_text_field(
    payload: dict[str, Any], normalized: dict[str, Any], creating: bool
) -> BffResult | None:
    if "text" not in payload:
        if creating:
            return _json_error(422, _TEXT_REQUIRED)
        return None
    text = payload["text"]
    if not isinstance(text, str) or not text.strip():
        return _json_error(422, "text must be a non-empty string")
    if len(text) > _MAX_TEXT:
        return _json_error(422, "text is too long")
    normalized["text"] = text
    return None


def _validate_optional_text(
    payload: dict[str, Any], normalized: dict[str, Any], field: str, limit: int
) -> BffResult | None:
    if field not in payload:
        return None
    value = payload[field]
    if value is None:
        normalized[field] = None
        return None
    if not isinstance(value, str):
        return _json_error(422, f"{field} must be a string")
    if len(value) > limit:
        return _json_error(422, f"{field} is too long")
    normalized[field] = value.strip()
    return None


def _validate_date(payload: dict[str, Any], normalized: dict[str, Any]) -> BffResult | None:
    if "date" not in payload:
        return None
    value = payload["date"]
    if value is None:
        normalized["date"] = None
        return None
    if not isinstance(value, str) or not _DATE_PATTERN.match(value):
        return _json_error(422, "date must be YYYY-MM-DD")
    try:
        datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return _json_error(422, "date is invalid")
    normalized["date"] = value
    return None


def _validate_tags(payload: dict[str, Any], normalized: dict[str, Any]) -> BffResult | None:
    if "tags" not in payload:
        return None
    tags = payload["tags"]
    if not isinstance(tags, list):
        return _json_error(422, "tags must be a list")
    if len(tags) > _MAX_TAGS:
        return _json_error(422, "too many tags")
    normalized_tags: list[str] = []
    for item in tags:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > _MAX_TAG_LENGTH:
            return _json_error(422, "invalid tag")
        if item.strip() not in normalized_tags:
            normalized_tags.append(item.strip())
    normalized["tags"] = normalized_tags
    return None


def _parse_date_bound(query: dict[str, str], name: str) -> tuple[datetime | None, BffResult | None]:
    raw = (query.get(name) or "").strip()
    if not raw:
        return None, None
    parsed = parse_memory_filter_time(raw)
    if parsed is None:
        return None, _json_error(422, f"Invalid {name} date")
    return parsed, None


def _parse_paging_value(
    query: dict[str, str], name: str, default: int, minimum: int, maximum: int
) -> tuple[int, BffResult | None]:
    raw = (query.get(name) or "").strip()
    if not raw:
        return default, None
    if not raw.isdigit():
        return default, _json_error(422, f"Invalid {name}")
    value = int(raw)
    if value < minimum or value > maximum:
        return default, _json_error(422, f"Invalid {name}")
    return value, None


def _parse_search_bounds(query: dict[str, str]) -> tuple[dict[str, Any], BffResult | None]:
    q = (query.get("q") or "").strip()
    tag = (query.get("tag") or "").strip()
    if len(q) > 200 or len(tag) > 50:
        return {}, _json_error(422, "Search filter is too long")
    filters: dict[str, Any] = {
        "q": q,
        "tag": tag,
        "from": None,
        "to": None,
        "limit": _DEFAULT_LIMIT,
        "offset": 0,
    }
    for name in ("from", "to"):
        parsed, error = _parse_date_bound(query, name)
        if error is not None:
            return {}, error
        filters[name] = parsed
    limit, error = _parse_paging_value(query, "limit", _DEFAULT_LIMIT, 1, _MAX_LIMIT)
    if error is not None:
        return {}, error
    offset, error = _parse_paging_value(query, "offset", 0, 0, _MAX_OFFSET)
    if error is not None:
        return {}, error
    filters["limit"], filters["offset"] = limit, offset
    return filters, None


def _apply_memory_updates(document: dict[str, Any], normalized: dict[str, Any]) -> None:
    for field, value in normalized.items():
        if field == "text":
            document["text"] = value
            document["body"] = value
        elif field == "milestone":
            document["milestone"] = value
            document["milestoneChapter"] = value
        else:
            document[field] = value
