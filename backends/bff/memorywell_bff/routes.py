"""Fail-closed route, OpenAPI and TS client path policy validation."""

from __future__ import annotations

import argparse
import ast
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .openapi import OpenApiContract

_KEBAB = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_ROUTE_PARAM = re.compile(r"^\{[A-Za-z][A-Za-z0-9]*\}$")
_OPENAPI_ROUTE = "openapi.json"


@dataclass(frozen=True)
class RouteDefinition:
    function: str
    route: str
    methods: tuple[str, ...]


def _entity_routes(entity: str, api_name: str) -> list[RouteDefinition]:
    return [
        RouteDefinition(
            f"{entity}_collection",
            api_name,
            ("GET", "POST", "OPTIONS"),
        ),
        RouteDefinition(
            f"{entity}_item",
            f"{api_name}/{{id}}",
            ("GET", "PUT", "PATCH", "DELETE", "OPTIONS"),
        ),
    ]


ROUTE_TABLE: tuple[RouteDefinition, ...] = (
    RouteDefinition("session", "session", ("GET", "OPTIONS")),
    *_entity_routes("households", "households"),
    *_entity_routes("chronicles", "chronicles"),
    *_entity_routes("contributors", "contributors"),
    RouteDefinition("invites_collection", "invites", ("GET", "POST", "OPTIONS")),
    RouteDefinition("invites_claim", "invites/claim", ("POST", "OPTIONS")),
    RouteDefinition("invites_item", "invites/{id}", ("GET", "PUT", "PATCH", "DELETE", "OPTIONS")),
    RouteDefinition("memories_collection", "memories", ("GET", "POST", "OPTIONS")),
    RouteDefinition("memories_record", "memories/record", ("POST", "OPTIONS")),
    RouteDefinition(
        "memories_chronicle",
        "memories/chronicle/{chronicleId}",
        ("GET", "OPTIONS"),
    ),
    RouteDefinition(
        "memories_item",
        "memories/{id}",
        ("GET", "PUT", "PATCH", "DELETE", "OPTIONS"),
    ),
    RouteDefinition("transcripts_collection", "transcripts", ("GET", "POST", "OPTIONS")),
    RouteDefinition(
        "transcripts_item",
        "transcripts/{id}",
        ("GET", "PUT", "PATCH", "DELETE", "OPTIONS"),
    ),
    RouteDefinition("flags_collection", "flags", ("GET", "POST", "OPTIONS")),
    RouteDefinition("flags_item", "flags/{id}", ("GET", "PUT", "PATCH", "DELETE", "OPTIONS")),
    RouteDefinition("alias_history_collection", "alias-history", ("GET", "POST", "OPTIONS")),
    RouteDefinition(
        "alias_history_item",
        "alias-history/{id}",
        ("GET", "PUT", "PATCH", "DELETE", "OPTIONS"),
    ),
    RouteDefinition(
        "review_alias_apply",
        "review/alias/{flagId}/apply",
        ("POST", "OPTIONS"),
    ),
    RouteDefinition("review_report", "review/report", ("POST", "OPTIONS")),
    RouteDefinition("integration_grants_collection", "v1/grants", ("GET", "POST", "OPTIONS")),
    RouteDefinition(
        "integration_grant_revoke",
        "v1/grants/{id}/revoke",
        ("POST", "OPTIONS"),
    ),
    RouteDefinition("contributor_chronicles", "v1/chronicles", ("GET", "OPTIONS")),
    RouteDefinition(
        "contributor_memories_collection",
        "v1/chronicles/{chronicleId}/memories",
        ("GET", "POST", "OPTIONS"),
    ),
    RouteDefinition(
        "contributor_memory_item",
        "v1/chronicles/{chronicleId}/memories/{id}",
        ("GET", "PATCH", "OPTIONS"),
    ),
    RouteDefinition(
        "contributor_memory_media",
        "v1/chronicles/{chronicleId}/memories/{id}/media",
        ("GET", "POST", "OPTIONS"),
    ),
    RouteDefinition(
        "contributor_memory_transcript",
        "v1/chronicles/{chronicleId}/memories/{id}/transcript",
        ("POST", "OPTIONS"),
    ),
    RouteDefinition("mcp", "mcp", ("POST", "OPTIONS")),
    RouteDefinition(
        "mcp_metadata",
        ".well-known/oauth-protected-resource",
        ("GET", "OPTIONS"),
    ),
    RouteDefinition("uploads", "uploads", ("POST", "OPTIONS")),
    RouteDefinition("media_item", "media/{memoryId}", ("GET", "OPTIONS")),
    RouteDefinition("health", "health", ("GET", "OPTIONS")),
    RouteDefinition("ready", "ready", ("GET", "OPTIONS")),
    RouteDefinition("openapi", _OPENAPI_ROUTE, ("GET",)),
)


def is_kebab_case_route(value: str) -> bool:
    return bool(_KEBAB.match(value))


def route_is_valid(route: str) -> bool:
    if route == _OPENAPI_ROUTE:
        return True
    if not route:
        return False
    segments = [segment for segment in route.split("/") if segment]
    if not segments:
        return False
    for segment in segments:
        if _ROUTE_PARAM.match(segment) or segment == ".well-known":
            continue
        if not is_kebab_case_route(segment):
            return False
    return True


def _parse_route_decorator(
    decorator: ast.expr, node: ast.FunctionDef | ast.AsyncFunctionDef, path: Path
) -> tuple[RouteDefinition | None, list[str]]:
    if not isinstance(decorator, ast.Call):
        return None, []
    func = decorator.func
    if not isinstance(func, ast.Attribute) or func.attr != "route":
        return None, []
    values: dict[str, object] = {}
    violations: list[str] = []
    for keyword in decorator.keywords:
        if keyword.arg not in {"route", "methods"}:
            continue
        try:
            values[keyword.arg] = ast.literal_eval(keyword.value)
        except (ValueError, SyntaxError):
            violations.append(f"{path}:{node.lineno}: non-literal {keyword.arg} in route decorator")
    route = values.get("route")
    methods = values.get("methods")
    if not isinstance(route, str) or not isinstance(methods, list | tuple):
        violations.append(
            f"{path}:{node.lineno}: route decorator must declare literal route and methods"
        )
        return None, violations
    return (
        RouteDefinition(
            node.name,
            route,
            tuple(str(method).upper() for method in methods),
        ),
        violations,
    )


def _function_app_routes(path: Path) -> tuple[list[RouteDefinition], list[str]]:
    if not path.is_file():
        return [], [f"{path}: missing Python Functions entry point"]
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except OSError as error:
        return [], [f"{path}: could not read ({error})"]
    except SyntaxError as error:
        return [], [f"{path}:{error.lineno}: invalid syntax"]
    definitions: list[RouteDefinition] = []
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for decorator in node.decorator_list:
            definition, errors = _parse_route_decorator(decorator, node, path)
            violations.extend(errors)
            if definition is not None:
                definitions.append(definition)
    return definitions, violations


def _normalize_path(route: str) -> str:
    return "/api/" + route


def _check_function_and_table(root: Path) -> list[str]:
    violations: list[str] = []
    for route in ROUTE_TABLE:
        if not route_is_valid(route.route):
            violations.append(f"declared route '{route.route}' is not kebab-case/path-valid")
    function_defs, parse_errors = _function_app_routes(
        root / "backends" / "bff" / "function_app.py"
    )
    violations.extend(parse_errors)
    declared = {route.function: route for route in ROUTE_TABLE}
    actual = {route.function: route for route in function_defs}
    for missing in sorted(set(declared) - set(actual)):
        violations.append(f"function_app.py: missing route handler '{missing}'")
    for extra in sorted(set(actual) - set(declared)):
        violations.append(f"function_app.py: undeclared route handler '{extra}'")
    for name in sorted(set(declared) & set(actual)):
        expected = declared[name]
        candidate = actual[name]
        if expected.route != candidate.route:
            violations.append(
                f"function_app.py: handler '{name}' route '{candidate.route}' "
                f"does not match '{expected.route}'"
            )
        if set(expected.methods) != set(candidate.methods):
            violations.append(
                f"function_app.py: handler '{name}' methods {candidate.methods} "
                f"do not match {expected.methods}"
            )
    return violations


def _openapi_methods(spec: dict) -> dict[str, set[str]]:
    methods: dict[str, set[str]] = {}
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return methods
    for path, operations in paths.items():
        if not isinstance(path, str) or not isinstance(operations, dict):
            continue
        methods[path] = {
            key.upper()
            for key in operations
            if key.lower()
            in {
                "get",
                "post",
                "put",
                "patch",
                "delete",
                "options",
                "head",
            }
        }
    return methods


def _compare_openapi_methods(repository_spec: dict, contract_spec: dict) -> list[str]:
    violations: list[str] = []
    if repository_spec != contract_spec:
        violations.append("backends/bff/openapi.json does not match Python OpenApiContract.build()")
    openapi_methods = _openapi_methods(contract_spec)
    expected_paths: dict[str, set[str]] = {
        _normalize_path(route.route): {method for method in route.methods if method != "OPTIONS"}
        for route in ROUTE_TABLE
        if route.route != _OPENAPI_ROUTE
    }
    for path in sorted(set(expected_paths) - set(openapi_methods)):
        violations.append(f"OpenAPI contract: missing path '{path}'")
    for path in sorted(set(openapi_methods) - set(expected_paths)):
        violations.append(f"OpenAPI contract: unexpected path '{path}'")
    for path in sorted(set(expected_paths) & set(openapi_methods)):
        actual = openapi_methods[path] - {"OPTIONS"}
        if actual != expected_paths[path]:
            violations.append(
                f"OpenAPI contract: path '{path}' methods {sorted(actual)} "
                f"do not match route methods {sorted(expected_paths[path])}"
            )
    return violations


def _validate_openapi_paths(methods: dict[str, set[str]]) -> list[str]:
    violations: list[str] = []
    for path in methods:
        segments = [segment for segment in path.split("/") if segment]
        if len(segments) < 2 or segments[0] != "api":
            violations.append(f"OpenAPI path '{path}' must start with /api/")
            continue
        for segment in segments[1:]:
            if (
                _ROUTE_PARAM.match(segment)
                or segment == ".well-known"
                or is_kebab_case_route(segment)
            ):
                continue
            violations.append(f"OpenAPI path '{path}' contains non-kebab-case segment '{segment}'")
    return violations


def _check_openapi(root: Path) -> list[str]:
    openapi_path = root / "backends" / "bff" / _OPENAPI_ROUTE
    if not openapi_path.is_file():
        return [f"{openapi_path}: missing OpenAPI source file"]
    try:
        repository_spec = json.loads(openapi_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return [f"{openapi_path}: invalid OpenAPI JSON ({error})"]
    try:
        contract_spec = json.loads(OpenApiContract.build())
    except Exception as error:
        return [f"OpenApiContract.build(): failed ({error})"]
    violations = _compare_openapi_methods(repository_spec, contract_spec)
    violations.extend(_validate_openapi_paths(_openapi_methods(contract_spec)))
    return violations


def _check_ts_client(root: Path) -> list[str]:
    client = root / "libs" / "ts-lib-api-client" / "src" / "bff-client.ts"
    if not client.is_file():
        return [f"{client}: missing TS API client"]
    content = client.read_text(encoding="utf-8")
    match = re.search(r"BFF_ENTITIES\s*=\s*\[(.*?)\]\s*as\s+const", content, re.DOTALL)
    if match is None:
        return [f"{client}: BFF_ENTITIES declaration not found"]
    entities = re.findall(r"[\"']([^\"']+)[\"']", match.group(1))
    if not entities:
        return [f"{client}: BFF_ENTITIES must not be empty"]
    routes = {_normalize_path(route.route) for route in ROUTE_TABLE}
    violations: list[str] = []
    for entity in entities:
        if not is_kebab_case_route(entity):
            violations.append(f"{client}: entity '{entity}' is not kebab-case")
            continue
        if _normalize_path(entity) not in routes:
            violations.append(f"{client}: entity '{entity}' has no declared collection route")
        if _normalize_path(f"{entity}/{{id}}") not in routes:
            violations.append(f"{client}: entity '{entity}' has no declared item route")
    return violations


def validate_routes(root: Path) -> list[str]:
    violations = _check_function_and_table(root)
    violations.extend(_check_openapi(root))
    violations.extend(_check_ts_client(root))
    return sorted(dict.fromkeys(violations))


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    violations = validate_routes(Path(args.root).resolve())
    if args.json:
        print(json.dumps(violations))
    else:
        for violation in violations:
            print(violation)
        print(
            f"BFF route policy: {len(violations)} violation(s); {len(ROUTE_TABLE)} declared routes"
        )
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
