"""Tests for scripts/_common.py name derivation (pure logic, no Azure)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("BASE_NAME", "memwell")
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("LOCATION", "westeurope")
    monkeypatch.setenv("SUBSCRIPTION_ID", "00000000-0000-0000-0000-000000000000")
    # reload module under test
    for m in ("_common",):
        if m in sys.modules:
            del sys.modules[m]


def test_derived_names():
    import _common

    assert _common.RG_NAME == "rg-memwell-dev"
    assert _common.SHARED_RG_NAME == "rg-memwell-shared"
    assert _common.SHARED_ACR_NAME == "acrmemwell"
    assert _common.VAULT_NAME == "kv-memwell-dev"
    assert _common.COSMOS_ACCOUNT_NAME == "cosmos-memwell-dev"
    assert _common.FUNCTION_APP_NAME == "func-memwell-dev"
    assert _common.COSMOS_DATABASE == "memorywell"
    assert _common.registry_name() == "acrmemwell"
    assert _common.login_server() == "acrmemwell.azurecr.io"


def test_missing_base_name_raises(monkeypatch):
    monkeypatch.delenv("BASE_NAME", raising=False)
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    for m in ("_common",):
        if m in sys.modules:
            del sys.modules[m]
    with pytest.raises(RuntimeError):
        import _common  # noqa: F401
