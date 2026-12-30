"""Delegated OAuth access-token verification for Microsoft Entra External ID."""

from __future__ import annotations

import base64
import json
import threading
import time
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import jwt
from jwt import PyJWK

from .config import Settings
from .security import AuthenticatedPrincipal

_ALLOWED_ALGORITHMS = ("RS256",)
_REQUIRED_CLAIMS = ("exp", "iat", "iss", "aud", "sub")
_DEFAULT_CACHE_SECONDS = 300
_DEFAULT_TIMEOUT_SECONDS = 5.0


class AuthenticationError(Exception):
    """Raised when a presented credential is missing, malformed or untrusted."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class EntraAuthSettings:
    issuer: str
    audience: str
    tenant_id: str | None = None
    jwks_uri: str | None = None
    discovery_url: str | None = None
    resource_metadata_url: str | None = None
    leeway_seconds: int = 60

    @classmethod
    def from_settings(
        cls, settings: Settings | Mapping[str, str | None] | None
    ) -> EntraAuthSettings:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        issuer = config.first_non_empty("ENTRA_EXTERNAL_ID_ISSUER", "ENTRA_ISSUER") or ""
        audience = (
            config.first_non_empty("ENTRA_API_CLIENT_ID", "ENTRA_AUDIENCE", "AZURE_API_CLIENT_ID")
            or ""
        )
        return cls(
            issuer=issuer.strip().rstrip("/"),
            audience=audience.strip(),
            tenant_id=(config.get("ENTRA_TENANT_ID") or "").strip() or None,
            jwks_uri=(config.get("ENTRA_JWKS_URI") or "").strip() or None,
            discovery_url=(config.get("ENTRA_DISCOVERY_URL") or "").strip() or None,
            resource_metadata_url=(config.get("ENTRA_RESOURCE_METADATA_URL") or "").strip() or None,
            leeway_seconds=_int_config(config.get("ENTRA_CLOCK_SKEW_SECONDS"), 60),
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.issuer and self.audience)

    def resolved_jwks_uri(self) -> str:
        if self.jwks_uri:
            return self.jwks_uri
        discovery = self.discovery_url or f"{self.issuer}/.well-known/openid-configuration"
        metadata = _fetch_json(discovery)
        jwks_uri = metadata.get("jwks_uri")
        if not isinstance(jwks_uri, str) or not jwks_uri.strip():
            raise AuthenticationError("Identity provider metadata is missing jwks_uri")
        return jwks_uri.strip()


def _parse_token_header(token: str) -> dict[str, Any]:
    try:
        encoded = token.split(".", 1)[0]
        padded = encoded + "=" * (-len(encoded) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        header = json.loads(decoded.decode("utf-8"))
    except ValueError:
        raise AuthenticationError("Malformed token") from None
    if not isinstance(header, dict):
        raise AuthenticationError("Malformed token")
    return header


def _int_config(raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value >= 0 else default


def _fetch_json(url: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=_DEFAULT_TIMEOUT_SECONDS) as response:  # noqa: S310
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        raise AuthenticationError("Unable to fetch identity provider metadata") from error
    if not isinstance(payload, dict):
        raise AuthenticationError("Invalid identity provider metadata")
    return payload


def fetch_jwks(jwks_uri: str) -> Mapping[str, Any]:
    try:
        with urllib.request.urlopen(jwks_uri, timeout=_DEFAULT_TIMEOUT_SECONDS) as response:  # noqa: S310
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        raise AuthenticationError("Unable to fetch signing keys") from error
    if not isinstance(payload, dict):
        raise AuthenticationError("Invalid signing key set")
    return payload


class JwksKeyProvider:
    """Caches public signing keys and refreshes on rotation or cache expiry."""

    def __init__(
        self,
        jwks_uri: str | Callable[[], str],
        fetcher: Callable[[str], Mapping[str, Any]] = fetch_jwks,
        cache_seconds: int = _DEFAULT_CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        min_refresh_interval: float = 5.0,
    ) -> None:
        self._jwks_uri = jwks_uri
        self._fetcher = fetcher
        self._cache_seconds = max(1, cache_seconds)
        self._clock = clock
        self._min_refresh_interval = min_refresh_interval
        self._lock = threading.Lock()
        self._keys: dict[str, Any] = {}
        self._expires_at = 0.0
        self._last_attempt = 0.0
        self._uri_cache: str | None = None

    def _uri(self) -> str:
        if callable(self._jwks_uri):
            if self._uri_cache is None:
                self._uri_cache = self._jwks_uri()
            return self._uri_cache
        return self._jwks_uri

    def _refresh(self, force: bool) -> None:
        now = self._clock()
        if not force and self._keys and now < self._expires_at:
            return
        if force and self._keys and now - self._last_attempt < self._min_refresh_interval:
            return
        self._last_attempt = now
        document = self._fetcher(self._uri())
        keys = document.get("keys")
        if not isinstance(keys, list):
            raise AuthenticationError("Invalid signing key set")
        parsed = self._parse_keys(keys)
        self._keys = parsed
        self._expires_at = now + self._cache_seconds

    @staticmethod
    def _parse_keys(keys: list[Any]) -> dict[str, Any]:
        parsed: dict[str, Any] = {}
        for item in keys:
            if not isinstance(item, dict):
                continue
            kid = item.get("kid")
            if not isinstance(kid, str) or not kid.strip():
                continue
            try:
                parsed[kid] = PyJWK.from_dict(item).key
            except Exception as error:  # pragma: no cover - malformed provider key
                raise AuthenticationError("Unsupported signing key") from error
        if not parsed:
            raise AuthenticationError("Signing key set is empty")
        return parsed

    def get_key(self, kid: str | None) -> Any:
        if not kid or not kid.strip():
            raise AuthenticationError("Token is missing a key id")
        with self._lock:
            self._refresh(force=False)
            key = self._keys.get(kid)
            if key is None:
                self._refresh(force=True)
                key = self._keys.get(kid)
            if key is None:
                raise AuthenticationError("Unknown signing key")
            return key


@dataclass(frozen=True)
class VerifiedToken:
    principal: AuthenticatedPrincipal
    claims: Mapping[str, Any]


class AccessTokenVerifier:
    """Validates delegated API access tokens from the configured issuer."""

    def __init__(
        self,
        settings: EntraAuthSettings | Settings | Mapping[str, str | None],
        key_provider: JwksKeyProvider | None = None,
    ) -> None:
        self.settings = (
            settings
            if isinstance(settings, EntraAuthSettings)
            else EntraAuthSettings.from_settings(settings)
        )
        self._key_provider = key_provider

    @property
    def is_configured(self) -> bool:
        return self.settings.is_configured

    def _provider(self) -> JwksKeyProvider:
        if self._key_provider is None:
            self._key_provider = JwksKeyProvider(self.settings.resolved_jwks_uri)
        return self._key_provider

    def verify(self, token: str) -> VerifiedToken:
        if not self.settings.is_configured:
            raise AuthenticationError("Authentication is not configured")
        if not token or not token.strip():
            raise AuthenticationError("Missing bearer token")
        header = _parse_token_header(token)
        algorithm = header.get("alg")
        if algorithm not in _ALLOWED_ALGORITHMS:
            raise AuthenticationError("Unsupported token algorithm")
        kid = header.get("kid") if isinstance(header.get("kid"), str) else None
        key = self._provider().get_key(kid)
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=list(_ALLOWED_ALGORITHMS),
                audience=self.settings.audience,
                issuer=self.settings.issuer,
                leeway=self.settings.leeway_seconds,
                options={"require": list(_REQUIRED_CLAIMS)},
            )
        except jwt.PyJWTError as error:
            raise AuthenticationError("Token validation failed") from error
        principal = self._principal_from_claims(claims)
        return VerifiedToken(principal, claims)

    def _principal_from_claims(self, claims: Mapping[str, Any]) -> AuthenticatedPrincipal:
        self._validate_tenant(claims)
        if claims.get("idtyp") == "app":
            raise AuthenticationError("Application tokens are not accepted")
        scopes = _parse_scopes(claims.get("scp"))
        if not scopes:
            raise AuthenticationError("Delegated scope is required")
        subject = claims.get("sub")
        issuer = claims.get("iss")
        if not isinstance(subject, str) or not subject.strip():
            raise AuthenticationError("Token is missing subject")
        if not isinstance(issuer, str) or not issuer.strip():
            raise AuthenticationError("Token is missing issuer")
        display = _display_name(claims, subject)
        client_id = _token_client_id(claims)
        if client_id is None:
            raise AuthenticationError("Token is missing an authorized client identifier")
        return AuthenticatedPrincipal(
            user_id=subject.strip(),
            user_details=display,
            identity_provider=issuer.strip(),
            scopes=scopes,
            client_id=client_id,
            issuer=issuer.strip(),
            synthetic=False,
        )

    def _validate_tenant(self, claims: Mapping[str, Any]) -> None:
        expected = self.settings.tenant_id
        if not expected:
            return
        actual = claims.get("tid")
        if not isinstance(actual, str) or actual.strip().lower() != expected.lower():
            raise AuthenticationError("Token tenant mismatch")


def _parse_scopes(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, str):
        values = [item.strip() for item in raw.split() if item.strip()]
    elif isinstance(raw, list):
        values = [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    else:
        values = []
    unique = tuple(dict.fromkeys(values))
    if not unique:
        return ()
    return unique


def _display_name(claims: Mapping[str, Any], fallback: str) -> str:
    for key in ("name", "preferred_username", "upn", "email"):
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def _token_client_id(claims: Mapping[str, Any]) -> str | None:
    for key in ("azp", "appid"):
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def bearer_token(authorization_header: str | None) -> str | None:
    if authorization_header is None or not authorization_header.strip():
        return None
    parts = authorization_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return parts[1].strip()
