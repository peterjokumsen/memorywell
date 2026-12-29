"""Domain roles, visibility, trusted principal parsing and CORS policy."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .config import Settings
from .errors import InvalidOperationError

_NAME_IDENTIFIER_CLAIM = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier"
_NAME_CLAIM = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name"


class MemoryWellRole(Enum):
    OWNER = "Owner"
    FULL_CONTRIBUTOR = "Full Contributor"
    OBSERVER = "Observer"
    RECIPIENT = "Recipient"

    @property
    def display_name(self) -> str:
        return self.value

    @property
    def privilege(self) -> int:
        return {
            MemoryWellRole.OWNER: 4,
            MemoryWellRole.FULL_CONTRIBUTOR: 3,
            MemoryWellRole.RECIPIENT: 2,
            MemoryWellRole.OBSERVER: 1,
        }[self]

    @property
    def can_contribute(self) -> bool:
        return self in (MemoryWellRole.OWNER, MemoryWellRole.FULL_CONTRIBUTOR)

    @property
    def is_owner(self) -> bool:
        return self is MemoryWellRole.OWNER

    @property
    def can_manage_circle(self) -> bool:
        return self.is_owner

    @property
    def can_review_flags(self) -> bool:
        return self.is_owner

    @staticmethod
    def parse(value: str | None) -> MemoryWellRole | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip().lower()
        if normalized in {"owner", "admin", "administrator"}:
            return MemoryWellRole.OWNER
        if normalized in {
            "full contributor",
            "full-contributor",
            "full_contributor",
            "contributor",
        }:
            return MemoryWellRole.FULL_CONTRIBUTOR
        if normalized in {"observer", "guest", "viewer"}:
            return MemoryWellRole.OBSERVER
        if normalized == "recipient":
            return MemoryWellRole.RECIPIENT
        return None


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    user_id: str
    user_details: str
    identity_provider: str = "aad"
    raw_principal_header: str | None = None
    scopes: tuple[str, ...] = ()
    client_id: str | None = None
    issuer: str | None = None
    synthetic: bool = False

    def has_scope(self, scope: str) -> bool:
        return self.synthetic or scope in self.scopes


class MemoryVisibility:
    @staticmethod
    def can_view(
        is_private: bool,
        role: MemoryWellRole | None,
        is_author: bool,
        author_is_owner: bool | None = None,
    ) -> bool:
        if role is MemoryWellRole.FULL_CONTRIBUTOR:
            return is_author
        if role is MemoryWellRole.OBSERVER:
            return not is_private
        if role is MemoryWellRole.OWNER:
            return not is_private or is_author or author_is_owner is False
        return False

    @staticmethod
    def is_author(principal: AuthenticatedPrincipal, contributor_id: str | None) -> bool:
        return bool(contributor_id) and contributor_id == principal.user_id


def _read_claim_text(element: Any, key: str) -> str | None:
    if not isinstance(element, dict):
        return None
    value = element.get(key)
    return value if isinstance(value, str) else None


def _claim_pair(claim: Any) -> tuple[str, str] | None:
    if not isinstance(claim, dict):
        return None
    claim_type = _read_claim_text(claim, "typ") or _read_claim_text(claim, "type")
    value = _read_claim_text(claim, "val") or _read_claim_text(claim, "value")
    if claim_type is None or value is None:
        return None
    return claim_type.lower(), value


def _has_text(value: str | None) -> bool:
    return value is not None and bool(value.strip())


def _apply_identity_claims(
    root: dict[str, Any], user_id: str | None, user_details: str | None
) -> tuple[str | None, str | None]:
    claims = root.get("claims")
    if not isinstance(claims, list):
        return user_id, user_details
    for claim in claims:
        pair = _claim_pair(claim)
        if pair is None:
            continue
        claim_type, value = pair
        if claim_type == _NAME_IDENTIFIER_CLAIM and not _has_text(user_id):
            user_id = value
        elif claim_type in {_NAME_CLAIM, "name"} and not _has_text(user_details):
            user_details = value
    return user_id, user_details


def _has_header_injection(value: str | None) -> bool:
    return value is not None and ("\r" in value or "\n" in value)


class PrincipalParser:
    CLIENT_PRINCIPAL_HEADER = "x-ms-client-principal"
    CLIENT_PRINCIPAL_ID_HEADER = "x-ms-client-principal-id"
    CLIENT_PRINCIPAL_NAME_HEADER = "x-ms-client-principal-name"
    CLIENT_PRINCIPAL_IDP_HEADER = "x-ms-client-principal-idp"

    @staticmethod
    def parse_from_headers(
        get_header: Callable[[str], str | None],
    ) -> AuthenticatedPrincipal | None:
        encoded = get_header(PrincipalParser.CLIENT_PRINCIPAL_HEADER)
        if encoded is None or not encoded.strip():
            return None
        return PrincipalParser.parse_encoded(encoded)

    @staticmethod
    def parse_from_header_dict(
        headers: Mapping[str, str],
    ) -> AuthenticatedPrincipal | None:
        normalized = {key.lower(): value for key, value in headers.items()}
        return PrincipalParser.parse_from_headers(lambda name: normalized.get(name.lower()))

    @staticmethod
    def parse_encoded(encoded: str) -> AuthenticatedPrincipal | None:
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except ValueError:
            return None
        try:
            root = json.loads(decoded.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(root, dict):
            return None
        user_id = _read_claim_text(root, "userId") or _read_claim_text(root, "sub")
        user_details = _read_claim_text(root, "userDetails") or _read_claim_text(root, "name")
        identity_provider = (
            _read_claim_text(root, "identityProvider")
            or _read_claim_text(root, "auth_typ")
            or "aad"
        )
        user_id, user_details = _apply_identity_claims(root, user_id, user_details)
        if (
            user_id is None
            or not user_id.strip()
            or _has_header_injection(user_id)
            or _has_header_injection(user_details)
            or _has_header_injection(identity_provider)
        ):
            return None
        details = user_details.strip() if user_details and user_details.strip() else user_id.strip()
        return AuthenticatedPrincipal(
            user_id.strip(),
            details,
            identity_provider.strip(),
            encoded,
            synthetic=True,
        )

    @staticmethod
    def serialize(principal: AuthenticatedPrincipal) -> str:
        payload = {
            "identityProvider": principal.identity_provider,
            "userId": principal.user_id,
            "userDetails": principal.user_details,
        }
        return base64.b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()


class CorsPolicySettings:
    CONFIGURATION_KEY = "CORS_ALLOWED_ORIGINS"
    ENVIRONMENT_KEY = "CORS_ALLOWED_ORIGINS"
    LOCAL_DEVELOPMENT_ORIGINS = tuple(f"http://localhost:420{port}" for port in range(8))

    def __init__(self, allowed_origins: Iterable[str]) -> None:
        normalized = {
            origin
            for candidate in allowed_origins
            if (origin := self._normalize_origin(candidate)) is not None
        }
        self._allowed = tuple(sorted(normalized, key=str.lower))

    @property
    def allowed_origins(self) -> tuple[str, ...]:
        return self._allowed

    def is_allowed(self, origin: str | None) -> bool:
        if origin is None or not origin.strip():
            return False
        candidate = origin.strip().rstrip("/")
        return candidate.lower() in {item.lower() for item in self._allowed}

    @classmethod
    def from_configuration(
        cls, settings: Settings | Mapping[str, str | None] | None, is_development: bool = False
    ) -> CorsPolicySettings:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        return cls.from_value(config.get(cls.CONFIGURATION_KEY), is_development)

    @classmethod
    def from_environment(cls, is_development: bool = False) -> CorsPolicySettings:
        import os

        return cls.from_value(os.environ.get(cls.ENVIRONMENT_KEY), is_development)

    @classmethod
    def from_value(cls, raw: str | None, is_development: bool = False) -> CorsPolicySettings:
        origins = cls.parse_origins(raw)
        if not origins and is_development:
            origins = list(cls.LOCAL_DEVELOPMENT_ORIGINS)
        return cls(origins)

    @classmethod
    def parse_origins(cls, raw: str | None) -> list[str]:
        if raw is None or not raw.strip():
            return []
        origins: list[str] = []
        for part in raw.replace(";", ",").split(","):
            trimmed = part.strip()
            if not trimmed:
                continue
            if "*" in trimmed:
                raise InvalidOperationError(
                    f"{cls.CONFIGURATION_KEY} must list explicit origins; "
                    "wildcards are not allowed."
                )
            normalized = cls._normalize_origin(trimmed)
            if normalized is not None:
                origins.append(normalized)
        return origins

    @staticmethod
    def _normalize_origin(origin: str | None) -> str | None:
        if origin is None or not origin.strip():
            return None
        trimmed = origin.strip().rstrip("/")
        if trimmed == "*" or "*" in trimmed:
            return None
        return trimmed
