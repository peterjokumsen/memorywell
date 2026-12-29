"""OpenAPI 3.0 contract for the BFF API."""

from __future__ import annotations

import json
from typing import Any

APPLICATION_JSON = "application/json"
_NO_CONTENT = "No Content"
_UNAUTHORIZED = "Unauthorized"
_FORBIDDEN = "Forbidden"
_BAD_REQUEST = "Bad Request"
_UNPROCESSABLE_ENTITY = "Unprocessable Entity"
_NOT_FOUND = "Not Found"
_TOO_MANY_REQUESTS = "Too Many Requests"
_SERVICE_UNAVAILABLE = "Service Unavailable"
_ENTITIES = (
    ("households", ("name",)),
    ("chronicles", ("name", "householdId")),
    ("contributors", ("name", "householdId")),
    ("invites", ("householdId",)),
    ("memories", ("chronicleId",)),
    ("transcripts", ("chronicleId",)),
    ("flags", ("chronicleId",)),
    ("aliasHistory", ("chronicleId",)),
)


def _responses(*codes: tuple[str, str]) -> dict[str, Any]:
    return {code: {"description": description} for code, description in codes}


def _query_parameter(name: str) -> dict[str, Any]:
    return {"name": name, "in": "query", "schema": {"type": "string"}}


def _list_parameters() -> list[dict[str, Any]]:
    return [
        _query_parameter(name)
        for name in (
            "householdId",
            "chronicleId",
            "contributorId",
            "includeDeleted",
            "limit",
            "offset",
            "since",
        )
    ]


def _item_body(schema_name: str) -> dict[str, Any]:
    return {
        "required": True,
        "content": {APPLICATION_JSON: {"schema": {"$ref": f"#/components/schemas/{schema_name}"}}},
    }


def _entity_paths(paths: dict[str, Any], schemas: dict[str, Any]) -> None:
    for name, required in _ENTITIES:
        schema_name = name[0].upper() + name[1:]
        route_name = _to_kebab_case(name)
        properties: dict[str, Any] = {
            "id": {"type": "string"},
            "createdAt": {"type": "string", "format": "date-time"},
            "updatedAt": {"type": "string", "format": "date-time"},
            "isDeleted": {"type": "boolean"},
            "deletedAt": {"type": "string", "format": "date-time", "nullable": True},
        }
        for field in required:
            properties.setdefault(field, {"type": "string"})
        schemas[schema_name] = {
            "type": "object",
            "properties": properties,
            "required": list(dict.fromkeys(required)),
            "additionalProperties": True,
        }
        collection_path = f"/api/{route_name}"
        item_path = f"/api/{route_name}/{{id}}"
        paths[collection_path] = {
            "get": {
                "parameters": _list_parameters(),
                "responses": _responses(("200", "OK")),
            },
            "post": {
                "requestBody": _item_body(schema_name),
                "responses": _responses(("201", "Created")),
            },
            "options": {"responses": _responses(("204", _NO_CONTENT))},
        }
        item_parameter = [
            {
                "name": "id",
                "in": "path",
                "required": True,
                "schema": {"type": "string"},
            }
        ]
        paths[item_path] = {
            "get": {
                "parameters": item_parameter,
                "responses": _responses(("200", "OK"), ("404", _NOT_FOUND)),
            },
            "put": {
                "parameters": item_parameter,
                "requestBody": _item_body(schema_name),
                "responses": _responses(("200", "OK")),
            },
            "patch": {
                "parameters": item_parameter,
                "requestBody": _item_body(schema_name),
                "responses": _responses(("200", "OK")),
            },
            "delete": {
                "parameters": item_parameter,
                "responses": _responses(("204", _NO_CONTENT)),
            },
            "options": {"responses": _responses(("204", _NO_CONTENT))},
        }


def _add_invite_claim(paths: dict[str, Any]) -> None:
    paths["/api/invites/claim"] = {
        "post": {
            "requestBody": {
                "required": True,
                "content": {
                    APPLICATION_JSON: {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "token": {"type": "string"},
                                "displayAlias": {"type": "string"},
                            },
                            "required": ["token", "displayAlias"],
                        }
                    }
                },
            },
            "responses": _responses(
                ("200", "OK"),
                ("400", _BAD_REQUEST),
                ("401", _UNAUTHORIZED),
                ("409", "Conflict"),
                ("410", "Gone"),
                ("429", _TOO_MANY_REQUESTS),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _add_review_alias(paths: dict[str, Any]) -> None:
    paths["/api/review/alias/{flagId}/apply"] = {
        "post": {
            "parameters": [
                {
                    "name": "flagId",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string"},
                }
            ],
            "responses": _responses(
                ("200", "OK"),
                ("400", _BAD_REQUEST),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
                ("409", "Conflict"),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _add_review_report(paths: dict[str, Any]) -> None:
    paths["/api/review/report"] = {
        "post": {
            "requestBody": {
                "required": True,
                "content": {
                    APPLICATION_JSON: {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "memoryId": {"type": "string"},
                                "reason": {"type": "string"},
                            },
                            "required": ["memoryId", "reason"],
                        }
                    }
                },
            },
            "responses": _responses(
                ("201", "Created"),
                ("400", _BAD_REQUEST),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _add_integration_grants(paths: dict[str, Any]) -> None:
    paths["/api/v1/grants"] = {
        "get": {
            "parameters": [_query_parameter("includeRevoked")],
            "responses": {
                "200": {
                    "description": "OK",
                    "content": {
                        APPLICATION_JSON: {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "grants": {
                                        "type": "array",
                                        "items": {"$ref": "#/components/schemas/IntegrationGrant"},
                                    },
                                    "availableScopes": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "availableClients": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                },
                                "required": ["grants", "availableScopes"],
                                "additionalProperties": False,
                            }
                        }
                    },
                },
                "401": {"description": _UNAUTHORIZED},
                "403": {"description": _FORBIDDEN},
            },
        },
        "post": {
            "requestBody": {
                "required": True,
                "content": {
                    APPLICATION_JSON: {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "chronicleId": {"type": "string"},
                                "scopes": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                                "clientId": {"type": "string"},
                                "expiresAt": {"type": "string", "format": "date-time"},
                            },
                            "required": ["chronicleId", "scopes"],
                        }
                    }
                },
            },
            "responses": _responses(
                ("201", "Created"),
                ("400", _BAD_REQUEST),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
                ("422", _UNPROCESSABLE_ENTITY),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    paths["/api/v1/grants/{id}/revoke"] = {
        "post": {
            "parameters": [
                {
                    "name": "id",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string"},
                }
            ],
            "responses": _responses(
                ("200", "OK"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _path_param(name: str) -> dict[str, Any]:
    return {"name": name, "in": "path", "required": True, "schema": {"type": "string"}}


def _add_contributor_v1(paths: dict[str, Any]) -> None:
    paths["/api/v1/chronicles"] = {
        "get": {
            "responses": _responses(("200", "OK"), ("401", _UNAUTHORIZED), ("403", _FORBIDDEN))
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    memories_collection = "/api/v1/chronicles/{chronicleId}/memories"
    paths[memories_collection] = {
        "get": {
            "parameters": [
                _path_param("chronicleId"),
                _query_parameter("q"),
                _query_parameter("tag"),
                _query_parameter("from"),
                _query_parameter("to"),
                _query_parameter("limit"),
                _query_parameter("offset"),
            ],
            "responses": _responses(("200", "OK"), ("401", _UNAUTHORIZED), ("403", _FORBIDDEN)),
        },
        "post": {
            "parameters": [_path_param("chronicleId")],
            "requestBody": {
                "required": True,
                "content": {
                    APPLICATION_JSON: {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "date": {"type": "string"},
                                "topic": {"type": "string"},
                                "milestone": {"type": "string"},
                                "tags": {"type": "array", "items": {"type": "string"}},
                                "isPrivate": {"type": "boolean"},
                            },
                            "required": ["text"],
                        }
                    }
                },
            },
            "responses": _responses(
                ("201", "Created"),
                ("400", _BAD_REQUEST),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("409", "Conflict"),
                ("422", _UNPROCESSABLE_ENTITY),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    memory_item = "/api/v1/chronicles/{chronicleId}/memories/{id}"
    paths[memory_item] = {
        "get": {
            "parameters": [_path_param("chronicleId"), _path_param("id")],
            "responses": _responses(
                ("200", "OK"), ("401", _UNAUTHORIZED), ("403", _FORBIDDEN), ("404", _NOT_FOUND)
            ),
        },
        "patch": {
            "parameters": [_path_param("chronicleId"), _path_param("id")],
            "requestBody": {
                "required": True,
                "content": {
                    APPLICATION_JSON: {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "date": {"type": "string"},
                                "topic": {"type": "string"},
                                "milestone": {"type": "string"},
                                "tags": {"type": "array", "items": {"type": "string"}},
                                "isPrivate": {"type": "boolean"},
                            },
                        }
                    }
                },
            },
            "responses": _responses(
                ("200", "OK"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
                ("409", "Conflict"),
                ("412", "Precondition Failed"),
                ("428", "Precondition Required"),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    media_path = "/api/v1/chronicles/{chronicleId}/memories/{id}/media"
    paths[media_path] = {
        "get": {
            "parameters": [
                _path_param("chronicleId"),
                _path_param("id"),
                _query_parameter("kind"),
                _query_parameter("variant"),
            ],
            "responses": _responses(
                ("200", "OK"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
            ),
        },
        "post": {
            "parameters": [_path_param("chronicleId"), _path_param("id")],
            "requestBody": {
                "required": True,
                "content": {"multipart/form-data": {"schema": {"type": "object"}}},
            },
            "responses": _responses(
                ("200", "OK"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
                ("409", "Conflict"),
                ("413", "Payload Too Large"),
                ("422", _UNPROCESSABLE_ENTITY),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    transcript_path = "/api/v1/chronicles/{chronicleId}/memories/{id}/transcript"
    paths[transcript_path] = {
        "post": {
            "parameters": [_path_param("chronicleId"), _path_param("id")],
            "requestBody": {
                "required": True,
                "content": {
                    APPLICATION_JSON: {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "language": {"type": "string"},
                                "durationSeconds": {"type": "number"},
                                "source": {"type": "string"},
                                "memoryId": {"type": "string"},
                                "mediaContentHash": {"type": "string"},
                                "sourceMediaHash": {"type": "string"},
                                "mediaVersion": {"type": "string"},
                            },
                            "required": ["text", "mediaContentHash"],
                        }
                    }
                },
            },
            "responses": _responses(
                ("201", "Created"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("404", _NOT_FOUND),
                ("409", "Conflict"),
                ("422", _UNPROCESSABLE_ENTITY),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _add_mcp_operations(paths: dict[str, Any]) -> None:
    paths["/api/.well-known/oauth-protected-resource"] = {
        "get": {"responses": _responses(("200", "OK"))},
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    paths["/api/mcp"] = {
        "post": {
            "requestBody": {
                "required": True,
                "content": {APPLICATION_JSON: {"schema": {"type": "object"}}},
            },
            "responses": _responses(
                ("200", "OK"),
                ("202", "Accepted"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("429", _TOO_MANY_REQUESTS),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _add_session(paths: dict[str, Any]) -> None:
    paths["/api/session"] = {
        "get": {
            "responses": {
                "200": {
                    "description": "OK",
                    "content": {
                        APPLICATION_JSON: {"schema": {"$ref": "#/components/schemas/Session"}}
                    },
                },
                "401": {"description": _UNAUTHORIZED},
                "503": {"description": _SERVICE_UNAVAILABLE},
            }
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _integration_grant_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "userId": {"type": "string"},
            "identityProvider": {"type": "string"},
            "householdId": {"type": "string"},
            "chronicleId": {"type": "string"},
            "scopes": {"type": "array", "items": {"type": "string"}},
            "clientId": {"type": "string"},
            "status": {"type": "string", "enum": ["active", "revoked"]},
            "createdAt": {"type": "string", "format": "date-time"},
            "revokedAt": {"type": "string", "format": "date-time", "nullable": True},
            "expiresAt": {"type": "string", "format": "date-time", "nullable": True},
        },
        "required": ["id", "householdId", "chronicleId", "scopes", "clientId", "status"],
        "additionalProperties": False,
    }


def _session_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "status": {
                "type": "string",
                "enum": ["ready", "setup_required", "unassigned"],
            },
            "user": {
                "type": "object",
                "properties": {
                    "userId": {"type": "string"},
                    "displayName": {"type": "string"},
                    "identityProvider": {"type": "string"},
                },
                "required": ["userId", "displayName", "identityProvider"],
                "additionalProperties": False,
            },
            "memberships": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "householdId": {"type": "string"},
                        "contributorId": {"type": "string"},
                        "role": {"type": "string"},
                    },
                    "required": ["householdId", "contributorId", "role"],
                    "additionalProperties": False,
                },
            },
            "canInitializeHousehold": {"type": "boolean"},
        },
        "required": ["status", "user", "memberships", "canInitializeHousehold"],
        "additionalProperties": False,
    }


def _add_agent_operations(paths: dict[str, Any]) -> None:
    paths["/api/health"] = {
        "get": {"responses": _responses(("200", "OK"))},
    }
    paths["/api/ready"] = {
        "get": {"responses": _responses(("200", "OK"))},
    }
    paths["/api/uploads"] = {
        "post": {
            "requestBody": {
                "required": True,
                "content": {
                    "multipart/form-data": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "file": {"type": "string", "format": "binary"},
                                "memory_id": {"type": "string"},
                                "chronicle_id": {"type": "string"},
                                "household_id": {"type": "string"},
                                "contributor_id": {"type": "string"},
                                "kind": {"type": "string"},
                            },
                            "required": ["file"],
                        }
                    }
                },
            },
            "responses": _responses(
                ("200", "OK"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("413", "Payload Too Large"),
                ("422", _UNPROCESSABLE_ENTITY),
                ("503", _SERVICE_UNAVAILABLE),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    paths["/api/media/{memoryId}"] = {
        "get": {
            "parameters": [
                {
                    "name": "memoryId",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string"},
                },
                _query_parameter("chronicleId"),
                _query_parameter("kind"),
                _query_parameter("variant"),
            ],
            "responses": {
                "200": {
                    "description": "OK",
                    "content": {
                        "application/octet-stream": {
                            "schema": {"type": "string", "format": "binary"}
                        }
                    },
                },
                "401": {"description": _UNAUTHORIZED},
                "403": {"description": _FORBIDDEN},
                "404": {"description": _NOT_FOUND},
                "422": {"description": _UNPROCESSABLE_ENTITY},
                "503": {"description": _SERVICE_UNAVAILABLE},
            },
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    _add_legacy_memory_operations(paths)


def _add_legacy_memory_operations(paths: dict[str, Any]) -> None:
    paths["/api/memories/record"] = {
        "post": {
            "requestBody": {
                "required": True,
                "content": {
                    APPLICATION_JSON: {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "chronicle_id": {"type": "string"},
                                "contributor_id": {"type": "string"},
                                "alias": {"type": "string"},
                                "text": {"type": "string"},
                                "is_private": {"type": "boolean"},
                            },
                            "required": [
                                "chronicle_id",
                                "contributor_id",
                                "alias",
                                "text",
                            ],
                        }
                    }
                },
            },
            "responses": _responses(
                ("200", "OK"),
                ("401", _UNAUTHORIZED),
                ("403", _FORBIDDEN),
                ("422", _UNPROCESSABLE_ENTITY),
            ),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }
    paths["/api/memories/chronicle/{chronicleId}"] = {
        "get": {
            "parameters": [
                {
                    "name": "chronicleId",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string"},
                }
            ],
            "responses": _responses(("200", "OK"), ("403", _FORBIDDEN)),
        },
        "options": {"responses": _responses(("204", _NO_CONTENT))},
    }


def _to_kebab_case(value: str) -> str:
    builder: list[str] = []
    for index, char in enumerate(value):
        if char.isupper() and index > 0:
            builder.append("-")
        builder.append(char.lower())
    return "".join(builder)


class OpenApiContract:
    APPLICATION_JSON_MEDIA_TYPE = APPLICATION_JSON

    @staticmethod
    def build() -> str:
        paths: dict[str, Any] = {}
        schemas: dict[str, Any] = {}
        _entity_paths(paths, schemas)
        _add_invite_claim(paths)
        _add_review_alias(paths)
        _add_review_report(paths)
        _add_integration_grants(paths)
        _add_contributor_v1(paths)
        _add_mcp_operations(paths)
        _add_session(paths)
        _add_agent_operations(paths)
        schemas["Session"] = _session_schema()
        schemas["IntegrationGrant"] = _integration_grant_schema()
        spec = {
            "openapi": "3.0.0",
            "info": {"title": "Memorywell BFF", "version": "1.0.0"},
            "paths": paths,
            "components": {"schemas": schemas},
        }
        return json.dumps(spec, separators=(",", ":"))
