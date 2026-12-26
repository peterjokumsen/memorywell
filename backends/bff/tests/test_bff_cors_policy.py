from memorywell_bff.http import BffCorsPolicy, BffHttpRequest, BffHttpResponse
from memorywell_core.security import CorsPolicySettings


def test_allows_only_configured_origins_and_never_wildcard() -> None:
    policy = BffCorsPolicy(CorsPolicySettings.from_value("https://family.example"))
    allowed = BffHttpResponse(204)
    assert policy.apply("GET", {"Origin": "https://family.example/"}, allowed)
    assert allowed.headers["Access-Control-Allow-Origin"] == "https://family.example"
    assert allowed.headers["Access-Control-Allow-Credentials"] == "true"
    rejected = BffHttpResponse(200)
    assert not policy.apply("GET", {"Origin": "https://evil.example"}, rejected)
    assert rejected.headers == {"Vary": "Origin"}
    assert not policy.apply("GET", {}, rejected)


def test_applies_explicit_cors_headers_for_allowed_preflight_origin() -> None:
    policy = BffCorsPolicy(CorsPolicySettings.from_value("https://family.example"))
    response = BffHttpResponse(204)
    assert policy.apply(
        "OPTIONS",
        {
            "Origin": "https://family.example",
            "Access-Control-Request-Headers": "X-Custom, Content-Type",
        },
        response,
    )
    assert response.headers["Access-Control-Allow-Methods"] == (
        "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    )
    assert response.headers["Access-Control-Allow-Headers"] == "X-Custom, Content-Type"
    assert response.headers["Access-Control-Max-Age"] == "600"


def test_uses_default_allow_headers_when_preflight_does_not_request_any() -> None:
    policy = BffCorsPolicy(CorsPolicySettings.from_value("https://family.example"))
    response = BffHttpResponse(204)
    policy.apply("OPTIONS", {"Origin": "https://family.example"}, response)
    assert response.headers["Access-Control-Allow-Headers"] == ("Content-Type, Authorization")
    assert BffHttpRequest("GET", "http://localhost/api/health").method == "GET"
