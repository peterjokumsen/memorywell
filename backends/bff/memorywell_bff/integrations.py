"""Browser-scoped integration grant management over shared Core services."""

from __future__ import annotations

import json
from typing import Any

from memorywell_core.integrations import (
    BROWSER_SCOPE,
    GrantValidationError,
    IntegrationGrantService,
    configured_contributor_scopes,
)
from memorywell_core.security import AuthenticatedPrincipal

from .adapters import BffDocumentStore
from .authorization import BffAuthorizationService
from .models import BffResult, is_deleted, read_string

_UNAUTHORIZED = "Unauthorized"
_BROWSER_SCOPE_REQUIRED = "Browser session scope is required"
_COSMOS_NOT_CONFIGURED = "Cosmos not configured"
_FORBIDDEN = "Forbidden"
_NOT_FOUND = "Not found"


def _json_error(status: int, detail: str) -> BffResult:
    return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))


def _json_result(status: int, payload: Any) -> BffResult:
    return BffResult.json_result(status, json.dumps(payload, separators=(",", ":")))


class BffIntegrationService:
    def __init__(
        self,
        store: Any,
        authorization: BffAuthorizationService,
        allowed_scopes: tuple[str, ...] | None = None,
        settings: Any | None = None,
    ) -> None:
        self._store = store
        self._authorization = authorization
        self._settings = settings
        self._allowed_scopes = allowed_scopes or configured_contributor_scopes(settings)
        self._grants = IntegrationGrantService(BffDocumentStore(store), self._allowed_scopes)

    async def list_async(
        self, principal: AuthenticatedPrincipal | None, query: dict[str, str] | None = None
    ) -> BffResult:
        if principal is None:
            return _json_error(401, _UNAUTHORIZED)
        if not principal.has_scope(BROWSER_SCOPE):
            return _json_error(403, _BROWSER_SCOPE_REQUIRED)
        if not self._store.is_configured:
            return _json_error(503, _COSMOS_NOT_CONFIGURED)
        include_revoked = (query or {}).get("includeRevoked") == "true"
        grants = await self._grants.list_async(principal, include_revoked=include_revoked)
        return _json_result(200, {"grants": grants, "availableScopes": list(self._allowed_scopes)})

    async def create_async(
        self, principal: AuthenticatedPrincipal | None, raw_body: str
    ) -> BffResult:
        guard = self._browser_write_guard(principal)
        if guard is not None:
            return guard
        assert principal is not None
        payload = _parse_grant_payload(raw_body)
        if isinstance(payload, BffResult):
            return payload
        resolved = await self._resolve_chronicle_membership(principal, payload)
        if isinstance(resolved, BffResult):
            return resolved
        chronicle_id, household_id, membership = resolved
        try:
            grant = await self._grants.create_async(
                principal,
                household_id,
                chronicle_id,
                payload.get("scopes"),
                client_id=read_string(payload, "clientId"),
                expires_at=payload.get("expiresAt"),
                role=membership.role,
            )
        except GrantValidationError as error:
            return _json_error(422, str(error))
        return _json_result(201, grant)

    def _browser_write_guard(self, principal: AuthenticatedPrincipal | None) -> BffResult | None:
        if principal is None:
            return _json_error(401, _UNAUTHORIZED)
        if not principal.has_scope(BROWSER_SCOPE):
            return _json_error(403, _BROWSER_SCOPE_REQUIRED)
        if not self._store.is_configured:
            return _json_error(503, _COSMOS_NOT_CONFIGURED)
        return None

    async def _resolve_chronicle_membership(
        self, principal: AuthenticatedPrincipal, payload: dict[str, Any]
    ) -> tuple[str, str, Any] | BffResult:
        chronicle_id = read_string(payload, "chronicleId")
        if not chronicle_id or not chronicle_id.strip():
            return _json_error(422, "chronicleId is required")
        chronicle = await self._store.find_async("chronicles", chronicle_id.strip(), None)
        if chronicle is None or is_deleted(chronicle):
            return _json_error(404, "Chronicle not found")
        household_id = read_string(chronicle, "householdId")
        if not household_id or not household_id.strip():
            return _json_error(404, "Chronicle not found")
        membership = await self._authorization.request_scope().find_membership_async(
            principal, household_id
        )
        if membership is None:
            return _json_error(403, _FORBIDDEN)
        return chronicle_id.strip(), household_id, membership

    async def revoke_async(
        self, principal: AuthenticatedPrincipal | None, grant_id: str
    ) -> BffResult:
        if principal is None:
            return _json_error(401, _UNAUTHORIZED)
        if not principal.has_scope(BROWSER_SCOPE):
            return _json_error(403, _BROWSER_SCOPE_REQUIRED)
        if not self._store.is_configured:
            return _json_error(503, _COSMOS_NOT_CONFIGURED)
        if not grant_id or not grant_id.strip():
            return _json_error(400, "Missing grant id")
        grant = await self._grants.revoke_async(principal, grant_id.strip())
        if grant is None:
            return _json_error(404, _NOT_FOUND)
        return _json_result(200, grant)


def _parse_grant_payload(raw_body: str) -> dict[str, Any] | BffResult:
    try:
        payload = json.loads(raw_body) if raw_body.strip() else None
    except json.JSONDecodeError:
        return _json_error(400, "Invalid request body")
    if not isinstance(payload, dict):
        return _json_error(400, "Invalid request body")
    if any(
        key in payload
        for key in ("userId", "identityProvider", "householdId", "status", "revokedAt")
    ):
        return _json_error(403, "Caller-supplied ownership/status fields are forbidden")
    return payload
