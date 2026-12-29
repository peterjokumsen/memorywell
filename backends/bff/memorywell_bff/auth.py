"""Fail-closed request authentication for bearer tokens and synthetic dev mode."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from memorywell_core.config import Settings
from memorywell_core.security import AuthenticatedPrincipal, PrincipalParser

if TYPE_CHECKING:
    from .http import BffHttpRequest

_DEV_ENVIRONMENTS = {"dev", "development"}


class BffAuthentication:
    def __init__(
        self,
        *,
        verifier: Any | None = None,
        synthetic_enabled: bool = False,
    ) -> None:
        self._verifier = verifier
        self._synthetic_enabled = synthetic_enabled

    @classmethod
    def from_settings(
        cls,
        settings: Settings | Mapping[str, str | None] | None,
        verifier: Any | None = None,
    ) -> BffAuthentication:
        config = settings if isinstance(settings, Settings) else Settings(settings)
        environment = (
            (config.first_non_empty("DEPLOYMENT_ENVIRONMENT", "AZURE_FUNCTIONS_ENVIRONMENT") or "")
            .strip()
            .lower()
        )
        enabled = environment in _DEV_ENVIRONMENTS and (
            config.get("DEV_SYNTHETIC_USERS_ENABLED") or ""
        ).strip().lower() in {"1", "true", "yes", "on"}
        return cls(verifier=verifier, synthetic_enabled=enabled)

    @property
    def synthetic_enabled(self) -> bool:
        return self._synthetic_enabled

    def _verifier_instance(self) -> Any:
        if self._verifier is None:
            from memorywell_core.auth import AccessTokenVerifier

            self._verifier = AccessTokenVerifier(Settings())
        return self._verifier

    def authenticate(self, request: BffHttpRequest) -> AuthenticatedPrincipal | None:
        authorization = request.header("Authorization")
        if authorization is not None and authorization.strip():
            from memorywell_core.auth import AuthenticationError, bearer_token

            token = bearer_token(authorization)
            if token is None:
                return None
            try:
                return self._verifier_instance().verify(token).principal
            except AuthenticationError:
                return None
        if not self._synthetic_enabled:
            return None
        return PrincipalParser.parse_from_headers(request.header)


def browser_scope_denied(principal: AuthenticatedPrincipal) -> bool:
    from memorywell_core.integrations import BROWSER_SCOPE

    return not principal.has_scope(BROWSER_SCOPE)


def has_required_scope(principal: AuthenticatedPrincipal, scope: str) -> bool:
    return principal.has_scope(scope)
