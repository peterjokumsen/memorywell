"""Azure Functions Python v2 entry point for the MemoryWell BFF."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

import azure.functions as func

if TYPE_CHECKING:
    from memorywell_bff.http import BffHttpRequest, BffHttpResponse

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
application: Any = None
_application_lock = threading.Lock()


class _LazyHandlers:
    def __getattr__(self, name: str) -> Any:
        return getattr(_resolve_handlers(), name)


handlers: Any = _LazyHandlers()


def _resolve_handlers() -> Any:
    global application, handlers
    if not isinstance(handlers, _LazyHandlers):
        return handlers
    with _application_lock:
        if isinstance(handlers, _LazyHandlers):
            from memorywell_bff.application import create_bff_application

            application = create_bff_application()
            handlers = application.handlers
    return handlers


def _request(req: func.HttpRequest) -> BffHttpRequest:
    from memorywell_bff.http import BffHttpRequest

    return BffHttpRequest(
        method=req.method,
        url=req.url,
        headers=dict(req.headers.items()),
        body=req.get_body() or b"",
    )


def _response(response: BffHttpResponse) -> func.HttpResponse:
    return func.HttpResponse(
        body=response.body,
        status_code=response.status_code,
        headers=response.headers,
    )


async def _handle(req: func.HttpRequest, action) -> func.HttpResponse:
    return _response(await action(_request(req)))


@app.route(route="session", methods=["GET", "OPTIONS"])
async def session(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.session_handler)


@app.route(route="households", methods=["GET", "POST", "OPTIONS"])
async def households_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("households", r))


@app.route(
    route="households/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def households_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("households", r))


@app.route(route="chronicles", methods=["GET", "POST", "OPTIONS"])
async def chronicles_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("chronicles", r))


@app.route(
    route="chronicles/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def chronicles_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("chronicles", r))


@app.route(route="contributors", methods=["GET", "POST", "OPTIONS"])
async def contributors_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("contributors", r))


@app.route(
    route="contributors/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def contributors_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("contributors", r))


@app.route(route="invites", methods=["GET", "POST", "OPTIONS"])
async def invites_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("invites", r))


@app.route(route="invites/claim", methods=["POST", "OPTIONS"])
async def invites_claim(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.invite_claim)


@app.route(
    route="invites/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def invites_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("invites", r))


@app.route(route="memories", methods=["GET", "POST", "OPTIONS"])
async def memories_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("memories", r))


@app.route(route="memories/record", methods=["POST", "OPTIONS"])
async def memories_record(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.memories_record)


@app.route(route="memories/chronicle/{chronicleId}", methods=["GET", "OPTIONS"])
async def memories_chronicle(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.memories_chronicle)


@app.route(
    route="memories/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def memories_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("memories", r))


@app.route(route="transcripts", methods=["GET", "POST", "OPTIONS"])
async def transcripts_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("transcripts", r))


@app.route(
    route="transcripts/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def transcripts_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("transcripts", r))


@app.route(route="flags", methods=["GET", "POST", "OPTIONS"])
async def flags_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("flags", r))


@app.route(
    route="flags/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def flags_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("flags", r))


@app.route(route="alias-history", methods=["GET", "POST", "OPTIONS"])
async def alias_history_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.collection("aliasHistory", r))


@app.route(
    route="alias-history/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def alias_history_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: handlers.item("aliasHistory", r))


@app.route(route="review/alias/{flagId}/apply", methods=["POST", "OPTIONS"])
async def review_alias_apply(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.review_alias_apply)


@app.route(route="review/report", methods=["POST", "OPTIONS"])
async def review_report(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.review_report)


@app.route(route="v1/chronicles", methods=["GET", "OPTIONS"])
async def contributor_chronicles(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.contributor_chronicles)


@app.route(
    route="v1/chronicles/{chronicleId}/memories", methods=["GET", "POST", "OPTIONS"]
)
async def contributor_memories_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.contributor_memories_collection)


@app.route(
    route="v1/chronicles/{chronicleId}/memories/{id}",
    methods=["GET", "PATCH", "OPTIONS"],
)
async def contributor_memory_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.contributor_memory_item)


@app.route(
    route="v1/chronicles/{chronicleId}/memories/{id}/media",
    methods=["GET", "POST", "OPTIONS"],
)
async def contributor_memory_media(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.contributor_memory_media)


@app.route(
    route="v1/chronicles/{chronicleId}/memories/{id}/transcript",
    methods=["POST", "OPTIONS"],
)
async def contributor_memory_transcript(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.contributor_memory_transcript)


@app.route(route="mcp", methods=["POST", "OPTIONS"])
async def mcp(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.mcp_handler)


@app.route(
    route=".well-known/oauth-protected-resource", methods=["GET", "OPTIONS"]
)
async def mcp_metadata(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.mcp_metadata)


@app.route(route="v1/grants", methods=["GET", "POST", "OPTIONS"])
async def integration_grants_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.integration_grants_collection)


@app.route(route="v1/grants/{id}/revoke", methods=["POST", "OPTIONS"])
async def integration_grant_revoke(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.integration_grant_revoke)


@app.route(route="uploads", methods=["POST", "OPTIONS"])
async def uploads(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.uploads_handler)


@app.route(route="media/{memoryId}", methods=["GET", "OPTIONS"])
async def media_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.media_handler)


@app.route(route="health", methods=["GET", "OPTIONS"])
async def health(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.health)


@app.route(route="ready", methods=["GET", "OPTIONS"])
async def ready(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.ready)


@app.route(route="openapi.json", methods=["GET"])
async def openapi(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, handlers.openapi)
