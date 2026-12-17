"""Tests for scripts/_common.py name derivation (pure logic, no Azure)."""

import os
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


def test_missing_base_name_is_empty(monkeypatch):
    monkeypatch.delenv("BASE_NAME", raising=False)
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    for m in ("_common",):
        if m in sys.modules:
            del sys.modules[m]
    import _common

    assert _common.BASE_NAME == ""


def test_load_config_from_mapping():
    import _common

    cfg = _common.load_config(
        {
            "BASE_NAME": "acme",
            "ENVIRONMENT": "prod",
            "LOCATION": "eastus",
            "SUBSCRIPTION_ID": "sub-1",
        }
    )
    assert cfg.base_name == "acme"
    assert cfg.environment == "prod"
    assert cfg.rg_name == "rg-acme-prod"
    assert cfg.shared_acr_name == "acracme"
    assert cfg.cosmos_endpoint == "https://cosmos-acme-prod.documents.azure.com:443/"


def test_load_config_defaults_environment():
    import _common

    cfg = _common.load_config({"BASE_NAME": "acme"})
    assert cfg.environment == "dev"
    assert cfg.location == ""
    assert cfg.subscription_id == ""


def test_export_derived_sets_environ(monkeypatch):
    import _common

    for key in ("RG_NAME", "SHARED_ACR_NAME"):
        monkeypatch.delenv(key, raising=False)
    cfg = _common.load_config({"BASE_NAME": "acme", "ENVIRONMENT": "dev"})
    _common.export_derived(cfg)
    assert os.environ.get("RG_NAME") == "rg-acme-dev"
    assert os.environ.get("SHARED_ACR_NAME") == "acracme"


def test_deployment_name_provider_reuses_cache(tmp_path):
    import _common

    cache = tmp_path / "deploy"
    cache.write_text("mw-d-cached")
    provider = _common.DeploymentNameProvider(cache_file=cache)
    assert provider.name(reuse="1") == "mw-d-cached"


def test_deployment_name_provider_mints_and_caches(tmp_path):
    import _common

    class FakeResult:
        stdout = "abc123\n"

    def fake_runner(cmd, **kwargs):
        return FakeResult()

    cache = tmp_path / "deploy"
    provider = _common.DeploymentNameProvider(cache_file=cache, runner=fake_runner)
    name = provider.name(reuse=None)
    assert name == "mw-d-abc123"
    assert cache.read_text() == "mw-d-abc123"
    # second call returns cached in-memory value
    assert provider.name() == "mw-d-abc123"


def test_deployment_name_provider_reset(tmp_path):
    import _common

    class FakeResult:
        stdout = "xyz\n"

    provider = _common.DeploymentNameProvider(
        cache_file=tmp_path / "deploy2", runner=lambda cmd, **k: FakeResult()
    )
    assert provider.name() == "mw-d-xyz"
    provider.reset()
    # after reset, mints again
    assert provider.name() == "mw-d-xyz"
