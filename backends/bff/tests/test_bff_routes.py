import tempfile
from pathlib import Path

from memorywell_bff.routes import (
    ROUTE_TABLE,
    is_kebab_case_route,
    route_is_valid,
    validate_routes,
)

ROOT = Path(__file__).resolve().parents[3]


def test_repository_routes_openapi_and_ts_client_policy_pass() -> None:
    assert validate_routes(ROOT) == []
    assert len(ROUTE_TABLE) == 28
    assert is_kebab_case_route("alias-history")
    assert not is_kebab_case_route("aliasHistory")
    assert route_is_valid("memories/chronicle/{chronicleId}")
    assert not route_is_valid("memories/recordAlias")
    assert route_is_valid("openapi.json")


def test_validator_fails_closed_when_sources_are_missing_or_invalid() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        violations = validate_routes(root)
        assert any("missing Python Functions entry point" in item for item in violations)
        assert any("missing OpenAPI source file" in item for item in violations)
        assert any("missing TS API client" in item for item in violations)


def test_validator_detects_route_and_contract_drift() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "backends" / "bff").mkdir(parents=True)
        (root / "libs" / "ts-lib-api-client" / "src").mkdir(parents=True)
        (root / "backends" / "bff" / "openapi.json").write_text("{}", encoding="utf-8")
        (root / "backends" / "bff" / "function_app.py").write_text(
            "async def handler(req):\n    pass\n", encoding="utf-8"
        )
        (root / "libs" / "ts-lib-api-client" / "src" / "bff-client.ts").write_text(
            "export const BFF_ENTITIES = [\n  'households',\n  'aliasHistory',\n] as const;\n",
            encoding="utf-8",
        )
        violations = validate_routes(root)
        assert any("missing route handler" in item for item in violations)
        assert any("does not match Python OpenApiContract" in item for item in violations)
        assert any("entity 'aliasHistory' is not kebab-case" in item for item in violations)
