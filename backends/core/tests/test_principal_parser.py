import base64
import json

import pytest

from memorywell_core.errors import InvalidOperationError
from memorywell_core.security import (
    AuthenticatedPrincipal,
    CorsPolicySettings,
    MemoryVisibility,
    MemoryWellRole,
    PrincipalParser,
)


def _encode(value: object) -> str:
    return base64.b64encode(json.dumps(value).encode()).decode()


def test_parses_static_web_app_identity_and_ignores_legacy_roles() -> None:
    encoded = _encode(
        {
            "identityProvider": "aad",
            "userId": "user-1",
            "userDetails": "alice@example.com",
            "userRoles": ["authenticated", "Owner"],
        }
    )
    principal = PrincipalParser.parse_encoded(encoded)
    assert principal is not None
    assert principal.user_id == "user-1"
    assert principal.user_details == "alice@example.com"
    assert principal.identity_provider == "aad"
    assert "Owner" not in repr(principal)


def test_parses_easy_auth_identity_claims_and_ignores_role_and_scope_claims() -> None:
    encoded = _encode(
        {
            "auth_typ": "aad",
            "claims": [
                {
                    "typ": "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier",
                    "val": "user-2",
                },
                {"typ": "name", "val": "Bob"},
                {"typ": "roles", "val": "Owner"},
                {"typ": "householdId", "val": "h1,h2"},
                {"typ": "chronicleId", "val": '["c1"]'},
            ],
        }
    )
    principal = PrincipalParser.parse_encoded(encoded)
    assert principal is not None
    assert principal.user_id == "user-2"
    assert principal.user_details == "Bob"
    assert principal.identity_provider == "aad"


def test_parses_flat_scopes_are_ignored_and_header_dictionary_works() -> None:
    encoded = _encode(
        {
            "userId": "user-4",
            "userDetails": "Dana",
            "userRoles": ["authenticated", "Owner"],
            "households": ["h1", "h2"],
            "chronicleIds": ["c1", "c2"],
        }
    )
    principal = PrincipalParser.parse_from_header_dict(
        {PrincipalParser.CLIENT_PRINCIPAL_HEADER: encoded}
    )
    assert principal is not None
    assert principal.user_id == "user-4"
    assert principal.user_details == "Dana"
    assert principal.identity_provider == "aad"


def test_parses_name_claims_without_trusting_legacy_scope_json() -> None:
    encoded = _encode(
        {
            "claims": [
                {"typ": "nameidentifier", "val": "ignored"},
                {
                    "typ": "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier",
                    "val": "user-5",
                },
                {
                    "typ": "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
                    "val": "Erin",
                },
                {"typ": "roles", "val": "Owner"},
                {"typ": "householdId", "val": "[not-json"},
            ],
            "chronicles": "c1;c2",
        }
    )
    principal = PrincipalParser.parse_encoded(encoded)
    assert principal is not None
    assert principal.user_id == "user-5"
    assert principal.user_details == "Erin"


def test_missing_or_malformed_headers_return_none() -> None:
    assert PrincipalParser.parse_from_headers(lambda _name: None) is None
    assert PrincipalParser.parse_encoded("not-base64") is None
    assert PrincipalParser.parse_encoded(base64.b64encode(b"not json").decode()) is None
    assert (
        PrincipalParser.parse_from_headers(
            lambda name: "user-1" if name == PrincipalParser.CLIENT_PRINCIPAL_ID_HEADER else None
        )
        is None
    )
    assert (
        PrincipalParser.parse_encoded(
            _encode(
                {
                    "userId": "user\nforged",
                    "userDetails": "Alice",
                    "userRoles": ["authenticated", "Owner"],
                }
            )
        )
        is None
    )


def test_serializes_round_trippable_identity_only_header() -> None:
    principal = AuthenticatedPrincipal("user-3", "Carol", "github")
    serialized = PrincipalParser.serialize(principal)
    parsed = PrincipalParser.parse_encoded(serialized)
    assert parsed is not None
    assert parsed.user_id == "user-3"
    assert parsed.user_details == "Carol"
    assert parsed.identity_provider == "github"
    decoded = base64.b64decode(serialized).decode()
    for forbidden in ("role", "household", "chronicle"):
        assert forbidden not in decoded.lower()


def test_cors_policy_rejects_wildcards_and_uses_explicit_origins() -> None:
    settings = CorsPolicySettings.from_value("https://app.example/, http://localhost:4200")
    assert settings.is_allowed("https://app.example")
    assert settings.is_allowed("http://localhost:4200")
    assert not settings.is_allowed("https://evil.example")
    with pytest.raises(InvalidOperationError):
        CorsPolicySettings.from_value("*")
    with pytest.raises(InvalidOperationError):
        CorsPolicySettings.from_value("https://*.example.com")
    development = CorsPolicySettings.from_value(None, is_development=True)
    assert "http://localhost:4200" in development.allowed_origins


def test_roles_visibility_and_authorization_helpers() -> None:
    assert MemoryWellRole.parse("Full Contributor") is MemoryWellRole.FULL_CONTRIBUTOR
    assert MemoryWellRole.parse("contributor") is MemoryWellRole.FULL_CONTRIBUTOR
    assert MemoryWellRole.parse("Owner") is MemoryWellRole.OWNER
    assert MemoryWellRole.parse("viewer") is MemoryWellRole.OBSERVER
    assert MemoryWellRole.parse("nope") is None
    assert MemoryWellRole.OWNER.privilege == 4
    assert MemoryWellRole.OWNER.can_review_flags
    assert MemoryWellRole.FULL_CONTRIBUTOR.can_contribute
    assert not MemoryWellRole.OBSERVER.can_contribute
    principal = AuthenticatedPrincipal("u1", "Nana")
    assert MemoryVisibility.is_author(principal, "u1")
    assert not MemoryVisibility.is_author(principal, None)
    assert MemoryVisibility.can_view(True, MemoryWellRole.OWNER, True)
    assert not MemoryVisibility.can_view(True, MemoryWellRole.OBSERVER, True)
    assert MemoryVisibility.can_view(False, MemoryWellRole.OBSERVER, False)
    assert MemoryVisibility.can_view(False, MemoryWellRole.FULL_CONTRIBUTOR, True)
    assert not MemoryVisibility.can_view(True, MemoryWellRole.FULL_CONTRIBUTOR, False)
