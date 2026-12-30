"""HTTP request/response adapters, CORS policy and BFF route handlers."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit

from memorywell_core.config import Settings
from memorywell_core.security import (
    AuthenticatedPrincipal,
    CorsPolicySettings,
    PrincipalParser,
)

from .models import BffResult

if TYPE_CHECKING:
    from memorywell_core.invites import InviteClaimService

    from .auth import BffAuthentication
    from .contributor_api import ContributorApiService
    from .crud import BffCrudService
    from .integrations import BffIntegrationService
    from .legacy import BffLegacyMemoryService
    from .review import BffReviewService
    from .session import BffSessionService
    from .upload import BffUploadService

_INVALID_REQUEST_BODY = "Invalid request body"
_CONTRIBUTOR_API_NOT_CONFIGURED = "Contributor API not configured"


@dataclass
class BffHttpRequest:
    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""

    @property
    def path(self) -> str:
        return unquote(urlsplit(self.url).path)

    def query(self) -> dict[str, str]:
        parsed = parse_qs(urlsplit(self.url).query, keep_blank_values=True)
        return {key: values[0] if values else "" for key, values in parsed.items()}

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        for key, value in self.headers.items():
            if key.lower() == lowered:
                return value
        return None

    def principal(self) -> AuthenticatedPrincipal | None:
        return PrincipalParser.parse_from_headers(self.header)


@dataclass
class BffHttpResponse:
    status_code: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


class BffCorsPolicy:
    def __init__(self, settings: CorsPolicySettings) -> None:
        self.settings = settings

    @classmethod
    def from_environment(cls, is_development: bool = False) -> BffCorsPolicy:
        return cls(CorsPolicySettings.from_environment(is_development))

    def apply(self, method: str, headers: Mapping[str, str], response: BffHttpResponse) -> bool:
        origin_raw = _read_header(headers, "Origin")
        origin = origin_raw.strip().rstrip("/") if origin_raw is not None else None
        response.headers["Vary"] = "Origin"
        if origin is None or not self.settings.is_allowed(origin):
            return False
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Expose-Headers"] = (
            "ETag, X-Request-Id, Retry-After, Content-Type, Content-Range, Accept-Ranges"
        )
        if method.lower() == "options":
            response.headers["Access-Control-Allow-Methods"] = (
                "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            )
            requested = _read_header(headers, "Access-Control-Request-Headers")
            allowed_headers = (
                requested.strip()
                if requested is not None and requested.strip()
                else "Content-Type, Authorization"
            )
            response.headers["Access-Control-Allow-Headers"] = allowed_headers
            response.headers["Access-Control-Max-Age"] = "600"
        return True


def _read_header(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def _to_result(
    response: BffHttpResponse, result: BffResult, cors: BffCorsPolicy, request: BffHttpRequest
) -> BffHttpResponse:
    response.status_code = result.status_code
    response.headers["Cache-Control"] = "no-store"
    cors.apply(request.method, request.headers, response)
    if result.retry_after_seconds is not None and result.retry_after_seconds > 0:
        response.headers["Retry-After"] = str(result.retry_after_seconds)
    response.headers.update(result.headers)
    if result.raw_body is not None:
        if result.content_type:
            response.headers["Content-Type"] = result.content_type
        response.body = result.raw_body
    elif result.body:
        response.headers["Content-Type"] = result.content_type
        response.body = result.body.encode("utf-8")
    else:
        response.body = b""
    return response


class BffHandlers:
    def __init__(self, **deps: Any) -> None:
        self.crud: BffCrudService = deps["crud"]
        self.review: BffReviewService = deps["review"]
        self.cors: BffCorsPolicy = deps["cors"]
        self.invite_claims: InviteClaimService = deps["invite_claims"]
        self.session: BffSessionService = deps["session"]
        self.uploads: BffUploadService = deps["uploads"]
        self.media = deps.get("media")
        self.legacy: BffLegacyMemoryService = deps["legacy"]
        self.store = deps["store"]
        self.integrations: BffIntegrationService | None = deps.get("integrations")
        self.contributor: ContributorApiService | None = deps.get("contributor")
        self.mcp = deps.get("mcp")
        settings = deps.get("settings")
        self.settings = settings if isinstance(settings, Settings) else Settings()
        authentication = deps.get("authentication")
        if authentication is None:
            from .auth import BffAuthentication

            authentication = BffAuthentication()
        self.authentication: BffAuthentication = authentication

    def _principal(self, request: BffHttpRequest) -> Any:
        return self.authentication.authenticate(request)

    def _browser_principal(self, request: BffHttpRequest) -> tuple[Any, BffResult | None]:
        from .auth import browser_scope_denied

        principal = self._principal(request)
        if principal is not None and browser_scope_denied(principal):
            return None, BffResult.text(403, "Forbidden")
        return principal, None

    def response_for(self, request: BffHttpRequest, result: BffResult) -> BffHttpResponse:
        response = BffHttpResponse(result.status_code)
        return _to_result(response, result, self.cors, request)

    async def session_handler(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            result = BffResult(204)
        else:
            principal, denied = self._browser_principal(request)
            if denied is not None:
                return self.response_for(request, denied)
            result = await self.session.get_async(principal)
        return self.response_for(request, result)

    async def collection(self, entity: str, request: BffHttpRequest) -> BffHttpResponse:
        body, error = _read_body_async(request)
        if error is not None:
            return self.response_for(request, error)
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        result = await self.crud.collection_async(
            principal, entity, request.method.upper(), request.query(), body
        )
        return self.response_for(request, result)

    async def item(self, entity: str, request: BffHttpRequest) -> BffHttpResponse:
        segments = request.path.rstrip("/").split("/")
        document_id = unquote(segments[-1]) if segments else ""
        body, error = _read_body_async(request)
        if error is not None:
            return self.response_for(request, error)
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        result = await self.crud.item_async(
            principal,
            entity,
            document_id,
            request.method.upper(),
            request.query(),
            body,
        )
        return self.response_for(request, result)

    async def invite_claim(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        token, display_alias, error = _read_claim_payload_async(request)
        if error is not None:
            result = error
        else:
            claim = await self.invite_claims.claim_async(principal, token, display_alias)
            if claim.succeeded and claim.document is not None:
                result = BffResult.json_result(
                    200, json.dumps(claim.document, separators=(",", ":"))
                )
            else:
                result = BffResult(
                    claim.status_code,
                    claim.error or "We could not claim this invitation.",
                    retry_after_seconds=claim.retry_after_seconds,
                )
        return self.response_for(request, result)

    async def review_alias_apply(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        segments = request.path.rstrip("/").split("/")
        flag_id = unquote(segments[-2]) if len(segments) >= 2 else ""
        result = await self.review.apply_alias_async(principal, flag_id)
        return self.response_for(request, result)

    async def review_report(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        body = request.body.decode("utf-8", errors="replace")
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        result = await self.review.report_async(principal, body)
        return self.response_for(request, result)

    async def uploads_handler(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        result = await self.uploads.upload_async(
            principal, request.header("Content-Type"), request.body
        )
        return self.response_for(request, result)

    async def media_handler(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        segments = request.path.rstrip("/").split("/")
        memory_id = unquote(segments[-1]) if segments else ""
        if self.media is None:
            result = BffResult.text(503, "Media retrieval is not configured")
        else:
            result = await self.media.get_async(
                principal, memory_id, request.query(), request.header("Range")
            )
        return self.response_for(request, result)

    async def memories_record(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        body = request.body.decode("utf-8", errors="replace")
        result = await self.legacy.record_async(principal, body)
        return self.response_for(request, result)

    async def memories_chronicle(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        principal, denied = self._browser_principal(request)
        if denied is not None:
            return self.response_for(request, denied)
        segments = request.path.rstrip("/").split("/")
        chronicle_id = unquote(segments[-1]) if segments else ""
        result = await self.legacy.list_by_chronicle_async(principal, chronicle_id)
        return self.response_for(request, result)

    def _contributor_unauthorized(self) -> BffResult:
        return BffResult.json_result(401, '{"detail":"Unauthorized"}')

    def _contributor_segments(self, request: BffHttpRequest) -> list[str]:
        return [unquote(segment) for segment in request.path.rstrip("/").split("/") if segment]

    def _contributor_guard(self, request: BffHttpRequest) -> tuple[Any, BffHttpResponse | None]:
        if request.method.upper() == "OPTIONS":
            return None, self.response_for(request, BffResult(204))
        if self.contributor is None:
            return None, self.response_for(
                request, BffResult.text(503, _CONTRIBUTOR_API_NOT_CONFIGURED)
            )
        principal = self._principal(request)
        if principal is None:
            return None, self.response_for(request, self._contributor_unauthorized())
        return principal, None

    def _contributor_resource_ids(self, request: BffHttpRequest) -> tuple[str, str]:
        segments = self._contributor_segments(request)
        chronicle_id = segments[3] if len(segments) > 3 else ""
        memory_id = segments[5] if len(segments) > 5 else ""
        return chronicle_id, memory_id

    def _integrations_guard(self, request: BffHttpRequest) -> tuple[Any, BffHttpResponse | None]:
        if request.method.upper() == "OPTIONS":
            return None, self.response_for(request, BffResult(204))
        if self.integrations is None:
            return None, self.response_for(
                request, BffResult.text(503, "Integrations not configured")
            )
        return self._principal(request), None

    async def contributor_chronicles(self, request: BffHttpRequest) -> BffHttpResponse:
        principal, early = self._contributor_guard(request)
        if early is not None:
            return early
        assert self.contributor is not None
        result = await self.contributor.list_chronicles_async(principal, request)
        return self.response_for(request, result)

    async def contributor_memories_collection(self, request: BffHttpRequest) -> BffHttpResponse:
        principal, early = self._contributor_guard(request)
        if early is not None:
            return early
        assert self.contributor is not None
        chronicle_id, _ = self._contributor_resource_ids(request)
        if request.method.upper() == "GET":
            result = await self.contributor.list_memories_async(principal, chronicle_id, request)
        else:
            result = await self.contributor.create_memory_async(principal, chronicle_id, request)
        return self.response_for(request, result)

    async def contributor_memory_item(self, request: BffHttpRequest) -> BffHttpResponse:
        principal, early = self._contributor_guard(request)
        if early is not None:
            return early
        assert self.contributor is not None
        chronicle_id, memory_id = self._contributor_resource_ids(request)
        if request.method.upper() == "GET":
            result = await self.contributor.get_memory_async(
                principal, chronicle_id, memory_id, request
            )
        else:
            result = await self.contributor.update_memory_async(
                principal, chronicle_id, memory_id, request
            )
        return self.response_for(request, result)

    async def contributor_memory_media(self, request: BffHttpRequest) -> BffHttpResponse:
        principal, early = self._contributor_guard(request)
        if early is not None:
            return early
        assert self.contributor is not None
        chronicle_id, memory_id = self._contributor_resource_ids(request)
        if request.method.upper() == "GET":
            result = await self.contributor.get_media_async(
                principal, chronicle_id, memory_id, request
            )
        else:
            result = await self.contributor.attach_media_async(
                principal, chronicle_id, memory_id, request
            )
        return self.response_for(request, result)

    async def contributor_memory_transcript(self, request: BffHttpRequest) -> BffHttpResponse:
        principal, early = self._contributor_guard(request)
        if early is not None:
            return early
        assert self.contributor is not None
        chronicle_id, memory_id = self._contributor_resource_ids(request)
        result = await self.contributor.submit_transcript_async(
            principal, chronicle_id, memory_id, request
        )
        return self.response_for(request, result)

    def _mcp_resource_metadata_url(self, request: BffHttpRequest) -> str:
        from urllib.parse import urlsplit

        parsed = urlsplit(request.url)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}/api/.well-known/oauth-protected-resource"
        return "/api/.well-known/oauth-protected-resource"

    async def mcp_handler(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        if request.method.upper() != "POST":
            return self.response_for(
                request, BffResult.json_result(405, '{"detail":"Method not allowed"}')
            )
        principal = self._principal(request)
        if principal is None:
            metadata_url = self._mcp_resource_metadata_url(request)
            from memorywell_core.integrations import (
                configured_contributor_scopes,
            )

            scopes = " ".join(configured_contributor_scopes(self.settings))
            result = BffResult.json_result(
                401,
                '{"detail":"Unauthorized"}',
            )
            result = BffResult(
                401,
                result.body,
                result.content_type,
                headers={
                    "WWW-Authenticate": (
                        f'Bearer resource_metadata="{metadata_url}", scope="{scopes}"'
                    )
                },
            )
            return self.response_for(request, result)
        if self.mcp is None:
            return self.response_for(request, BffResult.text(503, "MCP adapter not configured"))
        result, status = await self.mcp.handle_async(
            principal, request, request.header("MCP-Protocol-Version")
        )
        if result is None:
            return self.response_for(request, BffResult(status))
        if result.status_code != status:
            result = BffResult(status, result.body, result.content_type, headers=result.headers)
        return self.response_for(request, result)

    async def mcp_metadata(self, request: BffHttpRequest) -> BffHttpResponse:
        await asyncio.sleep(0)
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        from .mcp import protected_resource_metadata

        metadata = protected_resource_metadata(request, self.settings)
        return self.response_for(
            request, BffResult.json_result(200, json.dumps(metadata, separators=(",", ":")))
        )

    async def integration_grants_collection(self, request: BffHttpRequest) -> BffHttpResponse:
        principal, early = self._integrations_guard(request)
        if early is not None:
            return early
        assert self.integrations is not None
        if request.method.upper() == "GET":
            result = await self.integrations.list_async(principal, request.query())
        else:
            result = await self.integrations.create_async(
                principal, request.body.decode("utf-8", errors="replace")
            )
        return self.response_for(request, result)

    async def integration_grant_revoke(self, request: BffHttpRequest) -> BffHttpResponse:
        principal, early = self._integrations_guard(request)
        if early is not None:
            return early
        assert self.integrations is not None
        segments = request.path.rstrip("/").split("/")
        grant_id = unquote(segments[-2]) if len(segments) >= 2 else ""
        result = await self.integrations.revoke_async(principal, grant_id)
        return self.response_for(request, result)

    async def health(self, request: BffHttpRequest) -> BffHttpResponse:
        await asyncio.sleep(0)
        result = (
            BffResult(204)
            if request.method.upper() == "OPTIONS"
            else BffResult.json_result(200, '{"status":"ok"}')
        )
        return self.response_for(request, result)

    async def ready(self, request: BffHttpRequest) -> BffHttpResponse:
        if request.method.upper() == "OPTIONS":
            return self.response_for(request, BffResult(204))
        ready = await self.store.is_ready_async()
        result = (
            BffResult.json_result(200, '{"status":"ok"}')
            if ready
            else BffResult.json_result(
                503,
                '{"status":"unavailable","detail":"Cosmos store is not ready"}',
            )
        )
        return self.response_for(request, result)

    async def openapi(self, request: BffHttpRequest) -> BffHttpResponse:
        from .openapi import OpenApiContract

        await asyncio.sleep(0)
        return self.response_for(request, BffResult.json_result(200, OpenApiContract.build()))


def _read_body_async(
    request: BffHttpRequest,
) -> tuple[dict[str, Any] | None, BffResult | None]:
    method = request.method.upper()
    if method in {"GET", "DELETE", "OPTIONS"}:
        return None, None
    raw = request.body.decode("utf-8", errors="replace")
    if not raw.strip():
        return None, None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None, BffResult.text(400, _INVALID_REQUEST_BODY)
    if not isinstance(parsed, dict):
        return None, BffResult.text(400, _INVALID_REQUEST_BODY)
    return parsed, None


def _read_claim_payload_async(
    request: BffHttpRequest,
) -> tuple[str | None, str | None, BffResult | None]:
    body: dict[str, Any] | None = None
    raw = request.body.decode("utf-8", errors="replace")
    if raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None, None, BffResult.text(400, _INVALID_REQUEST_BODY)
        if not isinstance(parsed, dict):
            return None, None, BffResult.text(400, _INVALID_REQUEST_BODY)
        body = parsed
    token = _string_or_none(body, "token") or _string_or_none(body, "code")
    display_alias = _string_or_none(body, "displayAlias")
    query = request.query()
    token = token or query.get("token") or query.get("code")
    display_alias = display_alias or query.get("displayAlias")
    if not token or not token.strip():
        return None, display_alias, BffResult.text(400, "Missing invite token")
    return token, display_alias, None


def _string_or_none(body: Mapping[str, Any] | None, key: str) -> str | None:
    if body is None:
        return None
    value = body.get(key)
    return value if isinstance(value, str) else None
