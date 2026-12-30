"""Scoped, revocable contributor integration grants and scope contracts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Settings
from .json_util import read_string
from .persistence.documents import IDocumentStore
from .persistence.uuid5 import Uuid5
from .security import AuthenticatedPrincipal, MemoryWellRole
from .time_util import parse_iso, utc_now

BROWSER_SCOPE = "access_as_user"
SCOPE_MEMORY_READ = "memory.read"
SCOPE_MEMORY_WRITE = "memory.write"
SCOPE_MEDIA_READ = "media.read"
SCOPE_MEDIA_WRITE = "media.write"
SCOPE_TRANSCRIPT_WRITE = "transcript.write"
CONTRIBUTOR_SCOPES = (
    SCOPE_MEMORY_READ,
    SCOPE_MEMORY_WRITE,
    SCOPE_MEDIA_READ,
    SCOPE_MEDIA_WRITE,
    SCOPE_TRANSCRIPT_WRITE,
)
READ_SCOPES = frozenset({SCOPE_MEMORY_READ, SCOPE_MEDIA_READ})
WRITE_SCOPES = frozenset({SCOPE_MEMORY_WRITE, SCOPE_MEDIA_WRITE, SCOPE_TRANSCRIPT_WRITE})
MAX_GRANT_DAYS = 365
GRANT_CONTAINER = "integrationGrants"
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_CLIENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,200}$")


class GrantValidationError(ValueError):
    """Raised when an integration grant request is malformed or over-scoped."""


def configured_integration_clients(
    settings: Settings | Mapping[str, str | None] | None = None,
) -> tuple[str, ...]:
    config = settings if isinstance(settings, Settings) else Settings(settings)
    raw = config.get("INTEGRATION_ALLOWED_CLIENT_IDS")
    if raw is None or not raw.strip():
        return ()
    clients: list[str] = []
    for part in raw.split(","):
        value = part.strip()
        if not value:
            continue
        if not _CLIENT_ID_PATTERN.match(value):
            raise GrantValidationError("Invalid integration client identifier configuration")
        if value not in clients:
            clients.append(value)
    return tuple(clients)


def configured_contributor_scopes(
    settings: Settings | Mapping[str, str | None] | None = None,
) -> tuple[str, ...]:
    config = settings if isinstance(settings, Settings) else Settings(settings)
    raw = config.get("INTEGRATION_ALLOWED_SCOPES")
    if raw is None or not raw.strip():
        return CONTRIBUTOR_SCOPES
    requested = [item.strip() for item in raw.split(",") if item.strip()]
    invalid = [scope for scope in requested if scope not in CONTRIBUTOR_SCOPES]
    if invalid:
        raise GrantValidationError(
            "Unsupported integration scope configuration: " + ", ".join(sorted(invalid))
        )
    return tuple(dict.fromkeys(requested))


def validate_scope_subset(scopes: Any, allowed: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(scopes, list) or not scopes:
        raise GrantValidationError("scopes must be a non-empty list")
    normalized: list[str] = []
    for scope in scopes:
        if not isinstance(scope, str) or not scope.strip():
            raise GrantValidationError("scopes must contain non-empty strings")
        value = scope.strip()
        if value in {"admin", "delete", "owner", "membership"} or value.endswith(".admin"):
            raise GrantValidationError("Integration grants cannot include admin/delete scopes")
        if value not in allowed:
            raise GrantValidationError(f"Unsupported scope: {value}")
        if value not in normalized:
            normalized.append(value)
    return tuple(sorted(normalized))


def parse_expiry(raw: Any, now: datetime | None = None) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise GrantValidationError("expiresAt must be an ISO timestamp")
    expires = parse_iso(raw)
    if expires is None:
        raise GrantValidationError("expiresAt must be an ISO timestamp")
    current = now or utc_now()
    if expires <= current:
        raise GrantValidationError("expiresAt must be in the future")
    if expires > current + timedelta(days=MAX_GRANT_DAYS):
        raise GrantValidationError("expiresAt exceeds the maximum grant lifetime")
    return expires.astimezone(UTC).strftime(_TIMESTAMP_FORMAT)


@dataclass(frozen=True)
class GrantAuthorization:
    grant: dict[str, Any]
    household_id: str
    chronicle_id: str
    scope: str


def grant_is_active(grant: Mapping[str, Any], now: datetime | None = None) -> bool:
    if read_string(grant, "status") != "active":
        return False
    revoked_at = read_string(grant, "revokedAt")
    if revoked_at and revoked_at.strip():
        return False
    expires_raw = read_string(grant, "expiresAt")
    if expires_raw and expires_raw.strip():
        expires = parse_iso(expires_raw)
        if expires is None or expires <= (now or utc_now()):
            return False
    return True


def _grant_sort_key(grant: dict[str, Any]) -> str:
    return read_string(grant, "createdAt") or ""


def grant_matches_principal(grant: Mapping[str, Any], principal: AuthenticatedPrincipal) -> bool:
    user_id = read_string(grant, "userId")
    provider = read_string(grant, "identityProvider")
    if not user_id or user_id != principal.user_id:
        return False
    if not provider or not provider.strip():
        return False
    return provider.lower() == principal.identity_provider.lower()


def grant_client_matches(grant: Mapping[str, Any], principal: AuthenticatedPrincipal) -> bool:
    grant_client = read_string(grant, "clientId")
    principal_client = principal.client_id
    if not grant_client or not grant_client.strip():
        return False
    if not principal_client or not principal_client.strip():
        return False
    return grant_client.casefold() == principal_client.casefold()


def _normalize_client_id(
    requested: Any,
    principal: AuthenticatedPrincipal,
    allowed_clients: tuple[str, ...],
) -> str:
    candidate = requested if requested is not None else principal.client_id
    if not isinstance(candidate, str) or not candidate.strip():
        raise GrantValidationError("A verified OAuth client identifier is required")
    normalized = candidate.strip()
    if not _CLIENT_ID_PATTERN.match(normalized):
        raise GrantValidationError("Invalid integration client identifier")
    if allowed_clients and normalized not in allowed_clients:
        raise GrantValidationError("Integration client is not allowed by configuration")
    return normalized


class IntegrationGrantService:
    def __init__(
        self,
        documents: IDocumentStore,
        allowed_scopes: tuple[str, ...],
        allowed_clients: tuple[str, ...] = (),
    ) -> None:
        self._documents = documents
        self._allowed_scopes = allowed_scopes
        self._allowed_clients = allowed_clients

    @property
    def allowed_scopes(self) -> tuple[str, ...]:
        return self._allowed_scopes

    @property
    def allowed_clients(self) -> tuple[str, ...]:
        return self._allowed_clients

    async def create_async(
        self,
        principal: AuthenticatedPrincipal,
        household_id: str,
        chronicle_id: str,
        scopes: Any,
        *,
        client_id: Any = None,
        expires_at: Any = None,
        role: MemoryWellRole,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if role not in {MemoryWellRole.OWNER, MemoryWellRole.FULL_CONTRIBUTOR}:
            raise GrantValidationError("Only contributors who can write may grant access")
        normalized_scopes = validate_scope_subset(scopes, self._allowed_scopes)
        normalized_expiry = parse_expiry(expires_at, now)
        normalized_client = _normalize_client_id(client_id, principal, self._allowed_clients)
        timestamp = (now or utc_now()).astimezone(UTC)
        created_at = timestamp.strftime(_TIMESTAMP_FORMAT)
        grant_id = str(
            Uuid5.create(
                f"grant|{principal.identity_provider.lower()}|{principal.user_id}|"
                f"{household_id}|{chronicle_id}|{normalized_client}|{created_at}"
            )
        )
        grant: dict[str, Any] = {
            "id": grant_id,
            "userId": principal.user_id,
            "identityProvider": principal.identity_provider,
            "issuer": principal.identity_provider,
            "subject": principal.user_id,
            "householdId": household_id,
            "chronicleId": chronicle_id,
            "scopes": list(normalized_scopes),
            "clientId": normalized_client,
            "status": "active",
            "createdAt": created_at,
            "revokedAt": None,
            "expiresAt": normalized_expiry,
        }
        await self._documents.upsert_async(GRANT_CONTAINER, grant)
        return grant

    async def list_async(
        self,
        principal: AuthenticatedPrincipal,
        *,
        include_revoked: bool = False,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        grants = await self._documents.list_async(GRANT_CONTAINER, {"userId": principal.user_id})
        result = []
        for grant in grants:
            if not grant_matches_principal(grant, principal):
                continue
            if not include_revoked and not grant_is_active(grant, now):
                continue
            result.append(grant)
        result.sort(key=_grant_sort_key, reverse=True)
        return result

    async def revoke_async(
        self,
        principal: AuthenticatedPrincipal,
        grant_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        if not grant_id or not grant_id.strip():
            return None
        grant = await self._documents.get_async(GRANT_CONTAINER, grant_id.strip(), None)
        if grant is None or not grant_matches_principal(grant, principal):
            return None
        if read_string(grant, "status") == "revoked":
            return grant
        updated = dict(grant)
        updated["status"] = "revoked"
        updated["revokedAt"] = (now or utc_now()).astimezone(UTC).strftime(_TIMESTAMP_FORMAT)
        await self._documents.upsert_async(GRANT_CONTAINER, updated)
        return updated

    async def authorize_async(
        self,
        principal: AuthenticatedPrincipal,
        household_id: str,
        chronicle_id: str,
        scope: str,
        now: datetime | None = None,
    ) -> GrantAuthorization | None:
        if scope not in self._allowed_scopes:
            return None
        if not principal.has_scope(scope):
            return None
        if not principal.client_id or not principal.client_id.strip():
            return None
        grants = await self.list_async(principal, now=now)
        for grant in grants:
            if not grant_client_matches(grant, principal):
                continue
            if read_string(grant, "householdId") != household_id:
                continue
            if read_string(grant, "chronicleId") != chronicle_id:
                continue
            scopes = grant.get("scopes")
            if isinstance(scopes, list) and scope in scopes:
                return GrantAuthorization(grant, household_id, chronicle_id, scope)
        return None
