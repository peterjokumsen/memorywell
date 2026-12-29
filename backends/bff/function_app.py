"""Azure Functions Python v2 entry point for the MemoryWell BFF."""

from __future__ import annotations

from typing import Any

import azure.functions as func

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
application: Any = None
handlers: Any = None


def _handlers() -> Any:
    global application, handlers
    if handlers is not None:
        return handlers
    from memorywell_bff.application import create_bff_application

    application = create_bff_application()
    handlers = application.handlers
    return handlers


def _request(req: func.HttpRequest) -> Any:
    from memorywell_bff.http import BffHttpRequest

    return BffHttpRequest(
        method=req.method,
        url=req.url,
        headers=dict(req.headers.items()),
        body=req.get_body() or b"",
    )


def _response(response: Any) -> func.HttpResponse:
    return func.HttpResponse(
        body=response.body,
        status_code=response.status_code,
        headers=response.headers,
    )


async def _handle(req: func.HttpRequest, action) -> func.HttpResponse:
    return _response(await action(_request(req)))


@app.route(route="session", methods=["GET", "OPTIONS"])
async def session(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().session_handler)


@app.route(route="households", methods=["GET", "POST", "OPTIONS"])
async def households_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("households", r))


@app.route(
    route="households/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def households_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("households", r))


@app.route(route="chronicles", methods=["GET", "POST", "OPTIONS"])
async def chronicles_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("chronicles", r))


@app.route(
    route="chronicles/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def chronicles_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("chronicles", r))


@app.route(route="contributors", methods=["GET", "POST", "OPTIONS"])
async def contributors_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("contributors", r))


@app.route(
    route="contributors/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def contributors_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("contributors", r))


@app.route(route="invites", methods=["GET", "POST", "OPTIONS"])
async def invites_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("invites", r))


@app.route(route="invites/claim", methods=["POST", "OPTIONS"])
async def invites_claim(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().invite_claim)


@app.route(
    route="invites/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def invites_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("invites", r))


@app.route(route="prompts", methods=["GET", "POST", "OPTIONS"])
async def prompts_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("prompts", r))


@app.route(route="prompts/generate", methods=["POST", "OPTIONS"])
async def prompts_generate(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().prompts_generate)


@app.route(route="prompts/chat", methods=["POST", "OPTIONS"])
async def prompts_chat(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().prompts_chat)


@app.route(route="prompts/pending", methods=["GET", "OPTIONS"])
async def prompts_pending(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().prompts_pending)


@app.route(
    route="prompts/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def prompts_item(req: func.HttpRequest) -> func.HttpResponse:
    request = _request(req)
    # Azure Functions can resolve the parameterized route ahead of the literal
    # prompts/pending route; reserve the static GET path at this boundary.
    if request.method.upper() == "GET" and request.path.rstrip("/").endswith("/prompts/pending"):
        return _response(await _handlers().prompts_pending(request))
    return _response(await _handlers().item("prompts", request))


@app.route(route="memories", methods=["GET", "POST", "OPTIONS"])
async def memories_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("memories", r))


@app.route(route="memories/record", methods=["POST", "OPTIONS"])
async def memories_record(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().memories_record)


@app.route(route="memories/chronicle/{chronicleId}", methods=["GET", "OPTIONS"])
async def memories_chronicle(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().memories_chronicle)


@app.route(
    route="memories/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def memories_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("memories", r))


@app.route(route="transcripts", methods=["GET", "POST", "OPTIONS"])
async def transcripts_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("transcripts", r))


@app.route(
    route="transcripts/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def transcripts_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("transcripts", r))


@app.route(route="flags", methods=["GET", "POST", "OPTIONS"])
async def flags_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("flags", r))


@app.route(
    route="flags/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def flags_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("flags", r))


@app.route(route="alias-history", methods=["GET", "POST", "OPTIONS"])
async def alias_history_collection(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().collection("aliasHistory", r))


@app.route(
    route="alias-history/{id}",
    methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def alias_history_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, lambda r: _handlers().item("aliasHistory", r))


@app.route(route="review/alias/{flagId}/apply", methods=["POST", "OPTIONS"])
async def review_alias_apply(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().review_alias_apply)


@app.route(route="uploads", methods=["POST", "OPTIONS"])
async def uploads(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().uploads_handler)


@app.route(route="media/{memoryId}", methods=["GET", "OPTIONS"])
async def media_item(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().media_handler)


@app.route(route="health", methods=["GET", "OPTIONS"])
async def health(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().health)


@app.route(route="ready", methods=["GET", "OPTIONS"])
async def ready(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().ready)


@app.route(route="openapi.json", methods=["GET"])
async def openapi(req: func.HttpRequest) -> func.HttpResponse:
    return await _handle(req, _handlers().openapi)
