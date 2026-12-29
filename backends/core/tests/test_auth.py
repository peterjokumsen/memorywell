import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from memorywell_core.auth import (
    AccessTokenVerifier,
    AuthenticationError,
    EntraAuthSettings,
    JwksKeyProvider,
    bearer_token,
)

ISSUER = "https://memorywell.ciamlogin.com/tenant-123/v2.0"
AUDIENCE = "api-client-123"
TENANT = "tenant-123"


def rsa_keypair() -> tuple[Any, Any]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()


def jwk_for(public_key: Any, kid: str) -> dict[str, Any]:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(public_key, as_dict=True)
    return {**jwk, "kid": kid, "use": "sig", "alg": "RS256"}


class StaticJwks:
    def __init__(self, initial: list[dict[str, Any]]) -> None:
        self.keys = list(initial)
        self.calls = 0

    def __call__(self, _uri: str) -> dict[str, Any]:
        self.calls += 1
        return {"keys": list(self.keys)}


def token(
    private_key: Any,
    kid: str = "key-1",
    *,
    issuer: str = ISSUER,
    audience: str = AUDIENCE,
    subject: str = "subject-1",
    tenant: str = TENANT,
    scopes: str | None = "access_as_user memory.read",
    expires_in: int = 300,
    claims: dict[str, Any] | None = None,
) -> str:
    payload: dict[str, Any] = {
        "iss": issuer,
        "aud": audience,
        "sub": subject,
        "tid": tenant,
        "iat": int(time.time()),
        "exp": int(time.time()) + expires_in,
        "name": "Nana",
        "azp": "client-1",
    }
    if scopes is not None:
        payload["scp"] = scopes
    if claims:
        payload.update(claims)
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": kid})


def verifier(
    private_key: Any,
    jwks: StaticJwks | None = None,
) -> AccessTokenVerifier:
    provider = JwksKeyProvider(
        "https://issuer.test/keys",
        fetcher=jwks or StaticJwks([jwk_for(private_key.public_key(), "key-1")]),
    )
    settings = EntraAuthSettings(
        issuer=ISSUER,
        audience=AUDIENCE,
        tenant_id=TENANT,
    )
    return AccessTokenVerifier(settings, key_provider=provider)


def test_valid_delegated_token_maps_stable_issuer_subject_and_scopes() -> None:
    private, _public = rsa_keypair()
    verified = verifier(private).verify(token(private))
    principal = verified.principal
    assert principal.user_id == "subject-1"
    assert principal.identity_provider == ISSUER
    assert principal.issuer == ISSUER
    assert principal.scopes == ("access_as_user", "memory.read")
    assert principal.user_details == "Nana"
    assert principal.client_id == "client-1"
    assert principal.synthetic is False


@pytest.mark.parametrize(
    "override",
    [
        {"issuer": "https://evil.ciamlogin.com/tenant-123/v2.0"},
        {"audience": "other-api"},
        {"tenant": "other-tenant"},
        {"expires_in": -120},
        {"scopes": None},
        {"scopes": "memory.read", "claims": {"idtyp": "app"}},
    ],
)
def test_invalid_issuer_audience_tenant_expiry_scope_and_app_tokens_rejected(
    override: dict[str, Any],
) -> None:
    private, _public = rsa_keypair()
    claims = override.pop("claims", None)
    encoded = token(private, **override, claims=claims)
    with pytest.raises(AuthenticationError):
        verifier(private).verify(encoded)


def test_id_token_without_delegated_scope_is_rejected() -> None:
    private, _public = rsa_keypair()
    id_token = jwt.encode(
        {
            "iss": ISSUER,
            "aud": "spa-client",
            "sub": "subject-1",
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
            "nonce": "n",
        },
        private,
        algorithm="RS256",
        headers={"kid": "key-1"},
    )
    with pytest.raises(AuthenticationError):
        verifier(private).verify(id_token)


def test_unsigned_or_wrong_algorithm_token_is_rejected() -> None:
    private, _public = rsa_keypair()
    alg_none = jwt.encode(
        {"iss": ISSUER, "aud": AUDIENCE, "sub": "s", "iat": 1, "exp": 9999999999},
        key="",
        algorithm="none",
        headers={"kid": "key-1"},
    )
    with pytest.raises(AuthenticationError):
        verifier(private).verify(alg_none)
    hs = jwt.encode(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": "s",
            "scp": "memory.read",
            "iat": 1,
            "exp": 9999999999,
        },
        key="secret-key-for-test-only-32-bytes-min",
        algorithm="HS256",
        headers={"kid": "key-1"},
    )
    with pytest.raises(AuthenticationError):
        verifier(private).verify(hs)


def test_wrong_signing_key_is_rejected() -> None:
    private, _public = rsa_keypair()
    other, _other_public = rsa_keypair()
    with pytest.raises(AuthenticationError):
        verifier(private).verify(token(other))


def test_key_rotation_refreshes_jwks_on_unknown_kid() -> None:
    first_private, first_public = rsa_keypair()
    second_private, second_public = rsa_keypair()
    jwks = StaticJwks([jwk_for(first_public, "key-1")])
    provider = JwksKeyProvider("https://issuer.test/keys", fetcher=jwks, min_refresh_interval=0)
    settings = EntraAuthSettings(issuer=ISSUER, audience=AUDIENCE, tenant_id=TENANT)
    access = AccessTokenVerifier(settings, key_provider=provider)
    assert access.verify(token(first_private)).principal.user_id == "subject-1"
    jwks.keys = [jwk_for(first_public, "key-1"), jwk_for(second_public, "key-2")]
    rotated = access.verify(token(second_private, kid="key-2"))
    assert rotated.principal.user_id == "subject-1"
    assert jwks.calls >= 2


def test_missing_configuration_and_malformed_tokens_fail_closed() -> None:
    private, _public = rsa_keypair()
    with pytest.raises(AuthenticationError):
        AccessTokenVerifier({}).verify(token(private))
    with pytest.raises(AuthenticationError):
        verifier(private).verify("not-a-token")
    assert bearer_token("Bearer abc") == "abc"
    assert bearer_token("Basic abc") is None
    assert bearer_token(None) is None
    assert not EntraAuthSettings.from_settings({}).is_configured


def _fake_response(payload: object):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            import json as _json

            return _json.dumps(payload).encode()

    return Response()


def test_auth_settings_from_settings_aliases_and_clock_skew(monkeypatch) -> None:
    settings = EntraAuthSettings.from_settings(
        {
            "ENTRA_ISSUER": ISSUER + "/",
            "ENTRA_AUDIENCE": AUDIENCE,
            "ENTRA_CLOCK_SKEW_SECONDS": "15",
        }
    )
    assert settings.issuer == ISSUER
    assert settings.audience == AUDIENCE
    assert settings.leeway_seconds == 15
    for raw, expected in ((None, 60), ("", 60), ("bad", 60), ("-5", 60), ("0", 0)):
        configured = EntraAuthSettings.from_settings(
            {
                "ENTRA_EXTERNAL_ID_ISSUER": ISSUER,
                "ENTRA_API_CLIENT_ID": AUDIENCE,
                "ENTRA_CLOCK_SKEW_SECONDS": raw,
            }
        )
        assert configured.leeway_seconds == expected


def test_jwks_discovery_fetch_errors_and_metadata_resolution(monkeypatch) -> None:
    import memorywell_core.auth as auth_module

    original_fetch_json = auth_module._fetch_json
    settings = EntraAuthSettings(
        issuer=ISSUER,
        audience=AUDIENCE,
        discovery_url="https://issuer.test/discovery",
    )
    monkeypatch.setattr(
        auth_module.urllib.request,
        "urlopen",
        lambda *_a, **_k: _fake_response({"jwks_uri": " https://issuer.test/keys "}),
    )
    assert settings.resolved_jwks_uri() == "https://issuer.test/keys"
    explicit = EntraAuthSettings(
        issuer=ISSUER, audience=AUDIENCE, jwks_uri="https://issuer.test/explicit"
    )
    assert explicit.resolved_jwks_uri() == "https://issuer.test/explicit"

    def missing(_url):
        return {"other": True}

    monkeypatch.setattr(auth_module, "_fetch_json", missing)
    with pytest.raises(AuthenticationError, match="missing jwks_uri"):
        settings.resolved_jwks_uri()
    monkeypatch.setattr(auth_module, "_fetch_json", original_fetch_json)

    def boom(*_args, **_kwargs):
        raise OSError("offline")

    monkeypatch.setattr(auth_module.urllib.request, "urlopen", boom)
    with pytest.raises(AuthenticationError, match="Unable to fetch identity provider metadata"):
        auth_module._fetch_json("https://issuer.test/discovery")
    with pytest.raises(AuthenticationError, match="Unable to fetch signing keys"):
        auth_module.fetch_jwks("https://issuer.test/keys")

    monkeypatch.setattr(
        auth_module.urllib.request,
        "urlopen",
        lambda *_a, **_k: _fake_response(["not", "a", "dict"]),
    )
    with pytest.raises(AuthenticationError, match="Invalid identity provider metadata"):
        auth_module._fetch_json("https://issuer.test/discovery")
    with pytest.raises(AuthenticationError, match="Invalid signing key set"):
        auth_module.fetch_jwks("https://issuer.test/keys")


def test_jwks_provider_handles_callable_uri_cache_refresh_and_errors() -> None:
    private, public = rsa_keypair()
    jwk = jwk_for(public, "key-1")
    now = [0.0]
    calls = []

    def fetcher(uri: str) -> dict[str, Any]:
        calls.append(uri)
        return {"keys": [jwk]}

    def uri() -> str:
        return "https://issuer.test/dynamic-keys"

    provider = JwksKeyProvider(
        uri, fetcher=fetcher, cache_seconds=10, clock=lambda: now[0], min_refresh_interval=2
    )
    assert provider.get_key("key-1") is not None
    assert provider.get_key("key-1") is not None
    assert calls == ["https://issuer.test/dynamic-keys"]
    now[0] = 11.0
    assert provider.get_key("key-1") is not None
    assert len(calls) == 2
    with pytest.raises(AuthenticationError, match="missing a key id"):
        provider.get_key(None)
    with pytest.raises(AuthenticationError, match="Unknown signing key"):
        provider.get_key("missing")
    # Forced refresh is throttled inside the minimum refresh interval.
    now[0] = 12.0
    with pytest.raises(AuthenticationError, match="Unknown signing key"):
        provider.get_key("missing")
    assert len(calls) == 2

    invalid_shapes = [[], [{"kid": "x"}], [{"kid": "key-1", "kty": "RSA", "bad": True}]]
    for keys in invalid_shapes:
        bad = JwksKeyProvider(
            "https://issuer.test/keys", fetcher=lambda _uri, keys=keys: {"keys": keys}
        )
        with pytest.raises(AuthenticationError):
            bad.get_key("key-1")
    missing_keys = JwksKeyProvider("https://issuer.test/keys", fetcher=lambda _uri: {})
    with pytest.raises(AuthenticationError, match="Invalid signing key set"):
        missing_keys.get_key("key-1")
    empty = JwksKeyProvider("https://issuer.test/keys", fetcher=lambda _uri: {"keys": []})
    with pytest.raises(AuthenticationError, match="Signing key set is empty"):
        empty.get_key("key-1")


def test_token_header_malformed_and_claim_variants(monkeypatch) -> None:
    private, public = rsa_keypair()
    access = verifier(private)
    for malformed in ("not-a-token", "!!!.sig"):
        with pytest.raises(AuthenticationError, match="Malformed token"):
            access.verify(malformed)

    list_scope_token = token(
        private, scopes=None, claims={"scp": ["memory.read", "memory.read", " ", 3]}
    )
    verified = access.verify(list_scope_token)
    assert verified.principal.scopes == ("memory.read",)

    no_name = token(private, claims={"name": None})
    assert access.verify(no_name).principal.user_details == "subject-1"
    preferred = token(private, claims={"name": None, "preferred_username": "preferred"})
    assert access.verify(preferred).principal.user_details == "preferred"

    missing_subject = jwt.encode(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "tid": TENANT,
            "scp": "memory.read",
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
            "sub": "  ",
        },
        private,
        algorithm="RS256",
        headers={"kid": "key-1"},
    )
    with pytest.raises(AuthenticationError, match="missing subject"):
        access.verify(missing_subject)


def test_default_provider_is_lazily_constructed() -> None:
    private, public = rsa_keypair()
    settings = EntraAuthSettings(
        issuer=ISSUER, audience=AUDIENCE, tenant_id=TENANT, jwks_uri="https://issuer.test/keys"
    )
    access = AccessTokenVerifier(settings)
    assert access.is_configured
    access._key_provider = JwksKeyProvider(
        settings.jwks_uri, fetcher=lambda _uri: {"keys": [jwk_for(public, "key-1")]}
    )
    assert access.verify(token(private)).principal.user_id == "subject-1"
