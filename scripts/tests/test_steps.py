"""Tests for the individual provisioning steps."""

import sys

import pytest
from provision_helpers import stub_runner, stub_shared

pytestmark = pytest.mark.usefixtures("provision_env")


# ---------------------------------------------------------------------------
# Foundation
# ---------------------------------------------------------------------------


def test_provision_foundation_create(monkeypatch):
    import provision.steps.foundation as foundation

    saved = stub_runner(monkeypatch, outputs="\t".join(f"v{i}" for i in range(12)))
    monkeypatch.setattr(foundation, "_prepare_resource_group", lambda: None)
    monkeypatch.setattr(foundation, "deployment_name", lambda: "mw-d-test")
    assert foundation.provision_foundation("create") == 0
    assert saved["foundation"]["identityId"] == "v0"
    assert saved["foundation"]["appInsightsConnectionString"] == "v11"


def test_foundation_grants_kv_in_dev(monkeypatch):
    import provision.azure_helpers as azh
    import provision.steps.foundation as foundation

    calls = []
    monkeypatch.setattr(azh, "resource_group_state", lambda rg: "Succeeded")
    monkeypatch.setattr(azh, "ensure_resource_group", lambda rg, loc: calls.append("ensure"))
    monkeypatch.setattr(azh, "_grant_kv_write_access", lambda scope: calls.append("grant"))
    assert foundation._prepare_resource_group() is None
    assert calls == ["grant"]


def test_foundation_skips_kv_grant_in_prod(monkeypatch):
    import provision.azure_helpers as azh
    import provision.steps.foundation as foundation

    calls = []
    monkeypatch.setattr(foundation, "ENVIRONMENT", "prod")
    monkeypatch.setattr(azh, "resource_group_state", lambda rg: "Succeeded")
    monkeypatch.setattr(azh, "ensure_resource_group", lambda rg, loc: calls.append("ensure"))
    monkeypatch.setattr(azh, "_grant_kv_write_access", lambda scope: calls.append("grant"))
    assert foundation._prepare_resource_group() is None
    assert calls == []


def test_foundation_creates_missing_resource_group(monkeypatch):
    import provision.azure_helpers as azh
    import provision.steps.foundation as foundation

    calls = []
    monkeypatch.setattr(azh, "resource_group_state", lambda rg: "absent")
    monkeypatch.setattr(azh, "ensure_resource_group", lambda rg, loc: calls.append((rg, loc)))
    monkeypatch.setattr(azh, "_grant_kv_write_access", lambda scope: None)
    assert foundation._prepare_resource_group() is None
    assert calls == [(foundation.RG_NAME, foundation.LOCATION)]


# ---------------------------------------------------------------------------
# Environment steps: create runs
# ---------------------------------------------------------------------------


def test_provision_databases_create(monkeypatch):
    import provision.azure_helpers as azh
    import provision.steps.databases as databases

    saved = stub_runner(
        monkeypatch,
        data={"foundation": {"identityPrincipalId": "p"}},
        outputs="kv\tcosmos\tdb\tpg",
    )
    monkeypatch.setattr(databases, "deployment_name", lambda: "mw-d-test")
    monkeypatch.setattr(azh, "_curl_client_ip", lambda: "1.2.3.4")
    assert databases.provision_databases("create") == 0
    assert saved["databases"]["keyVaultUri"] == "kv"


def test_provision_functions_create(monkeypatch):
    import provision.steps.functions as functions

    data = {
        "foundation": {
            "identityId": "i",
            "identityClientId": "c",
            "storageAccountName": "s",
            "deploymentContainerName": "d",
            "bffDeploymentContainerName": "bd",
            "appInsightsConnectionString": "ai",
        },
        "databases": {"cosmosAccountEndpoint": "ce", "cosmosDatabaseName": "cd"},
    }
    saved = stub_runner(monkeypatch, data=data, outputs="fa\tff\tfl\tsb\tba\tbf")
    monkeypatch.setattr(functions, "deployment_name", lambda: "mw-d-test")
    assert functions.provision_functions("create") == 0
    assert saved["functions"]["functionLogUrl"] == "fl"
    assert saved["bff"]["functionAppName"] == "ba"


def test_provision_eventgrid_create(monkeypatch):
    import provision.steps.eventgrid as eventgrid

    data = {
        "foundation": {"storageAccountId": "sid", "dlqContainerName": "dlq"},
        "functions": {"functionLogUrl": "log"},
    }
    stub_runner(monkeypatch, data=data)
    monkeypatch.setattr(eventgrid, "deployment_name", lambda: "mw-d-test")
    assert eventgrid.provision_eventgrid("create") == 0


def test_provision_containerapp_create(monkeypatch):
    import provision.steps.containerapp as containerapp

    data = {
        "foundation": {
            "identityId": "i",
            "monitorCustomerId": "mc",
            "monitorWorkspaceId": "mw",
            "monitorApiVersion": "ma",
            "appInsightsConnectionString": "ai",
        },
        "databases": {
            "keyVaultUri": "kv",
            "cosmosAccountEndpoint": "ce",
            "cosmosDatabaseName": "cd",
        },
    }
    saved = stub_runner(monkeypatch, data=data, outputs="app\tfqdn\tweb\tme")
    monkeypatch.setattr(containerapp, "deployment_name", lambda: "mw-d-test")
    monkeypatch.setattr(containerapp, "login_server", lambda: "acr.io")
    assert containerapp.provision_containerapp("create") == 0
    assert saved["containerapp"]["webAppUrl"] == "web"


# ---------------------------------------------------------------------------
# What-if guards
# ---------------------------------------------------------------------------


def _stub_what_if(monkeypatch, module):
    import provision.state as state

    monkeypatch.setattr(state, "_file_fingerprint", lambda paths, extra=None: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(state, "_load_outputs", lambda: {})
    monkeypatch.setattr(module, "deployment_name", lambda: "mw-d-test")


def test_what_if_databases_reports_missing_outputs(monkeypatch):
    import provision.steps.databases as databases

    _stub_what_if(monkeypatch, databases)
    assert databases.provision_databases("what-if") == 1


def test_what_if_containerapp_reports_missing_outputs(monkeypatch):
    import provision.steps.containerapp as containerapp

    _stub_what_if(monkeypatch, containerapp)
    assert containerapp.provision_containerapp("what-if") == 1


# ---------------------------------------------------------------------------
# Shared step
# ---------------------------------------------------------------------------


def test_provision_shared_create_success(monkeypatch):
    import provision.integrations as integrations
    import provision.runner as runner

    saved, shared = stub_shared(monkeypatch)
    validated = []
    monkeypatch.setattr(shared, "_wait_for_shared_deployment", lambda dep, ctx=None: 0)
    monkeypatch.setattr(
        runner,
        "fetch_deployment_outputs",
        lambda *a, **k: "acrmemwell\tacrmemwell.azurecr.io",
    )
    monkeypatch.setattr(integrations, "_validate_fn", lambda: lambda: validated.append(True) or 0)
    assert shared.provision_shared("create", False) == 0
    assert saved["shared"]["loginServer"] == "acrmemwell.azurecr.io"
    assert validated == [True]


def test_provision_shared_uses_shared_resource_group(monkeypatch):
    import provision.runner as runner

    _, shared = stub_shared(monkeypatch)
    seen = {}

    def fake_run_deployment(rg_name, dep_name, *args, **kwargs):
        seen["rg"] = rg_name
        return 0

    monkeypatch.setattr(runner, "run_deployment", fake_run_deployment)
    monkeypatch.setattr(shared, "_wait_for_shared_deployment", lambda dep, ctx=None: 0)
    monkeypatch.setattr(
        runner,
        "fetch_deployment_outputs",
        lambda *a, **k: "acrmemwell\tacrmemwell.azurecr.io",
    )
    assert shared.provision_shared("create", False) == 0
    assert seen["rg"] == shared.SHARED_RG_NAME


def test_provision_shared_deleting_rg(monkeypatch):
    _, shared = stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "Deleting")
    assert shared.provision_shared("what-if", False) == 1


def test_provision_shared_what_if_confirmation(monkeypatch):
    import provision.azure_helpers as azh

    _, shared = stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "absent")
    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: False)
    assert shared.provision_shared("what-if", False) == 1
    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: True)
    assert shared.provision_shared("what-if", False) == 0


def test_provision_shared_bicep_only(monkeypatch):
    _, shared = stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "absent")

    def boom(*a, **k):
        raise AssertionError("must not wait for a bicep-only deployment")

    monkeypatch.setattr(shared, "_wait_for_shared_deployment", boom)
    assert shared.provision_shared("create", True) == 0


def test_provision_shared_login_mismatch(monkeypatch):
    import provision.runner as runner

    _, shared = stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_wait_for_shared_deployment", lambda dep, ctx=None: 0)
    monkeypatch.setattr(runner, "fetch_deployment_outputs", lambda *a, **k: "acr\tother.io")
    assert shared.provision_shared("create", False) == 1


def test_wait_for_shared_deployment_dry_run(monkeypatch):
    import provision.steps.shared as shared
    from provision.context import RunContext

    def boom(*a, **k):
        raise AssertionError("must not poll in dry-run")

    monkeypatch.setattr(shared.azure_helpers, "deployment_state", boom)
    assert shared._wait_for_shared_deployment("dep", ctx=RunContext(dry_run=True)) == 0


def test_wait_for_shared_deployment_succeeds(monkeypatch):
    import provision.steps.shared as shared
    from provision.context import RunContext

    monkeypatch.setattr(shared.azure_helpers, "deployment_state", lambda dep: "Succeeded")
    monkeypatch.setattr(shared, "CI", True)
    assert shared._wait_for_shared_deployment("dep", ctx=RunContext()) == 0


def test_wait_for_shared_deployment_non_tty_keeps_periodic_line(monkeypatch, capsys):
    import provision.steps.shared as shared
    from provision.context import RunContext

    states = iter(["Running", "Running", "Succeeded"])
    monkeypatch.setattr(shared.azure_helpers, "deployment_state", lambda dep: next(states))
    monkeypatch.setattr(shared.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    rc = shared._wait_for_shared_deployment("dep", ctx=RunContext())
    assert rc == 0
    err = capsys.readouterr().err
    assert "Waiting for shared deployment dep to succeed..." in err
    assert "Attempt 1/60" in err
    assert "Attempt 2/60" in err


def test_wait_for_shared_deployment_tty_suppresses_poll_lines(monkeypatch, capsys):
    import provision.steps.shared as shared
    from provision.context import RunContext

    states = iter(["Running", "Running", "Succeeded"])
    monkeypatch.setattr(shared.azure_helpers, "deployment_state", lambda dep: next(states))
    monkeypatch.setattr(shared.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(shared, "CI", False)
    rc = shared._wait_for_shared_deployment("dep", ctx=RunContext())
    assert rc == 0
    err = capsys.readouterr().err
    assert "Attempt 1/60" not in err
    assert "Attempt 2/60" not in err


def test_wait_for_shared_deployment_failure(monkeypatch):
    import provision.steps.shared as shared
    from provision.context import RunContext

    monkeypatch.setattr(shared.azure_helpers, "deployment_state", lambda dep: "Failed")
    monkeypatch.setattr(shared.azure_helpers, "deployment_error", lambda dep: None)
    assert shared._wait_for_shared_deployment("dep", ctx=RunContext()) == 1


def test_wait_for_shared_deployment_times_out(monkeypatch):
    import provision.steps.shared as shared
    from provision.context import RunContext

    monkeypatch.setattr(shared.azure_helpers, "deployment_state", lambda dep: "Running")
    monkeypatch.setattr(shared.time, "sleep", lambda s: None)
    assert shared._wait_for_shared_deployment("dep", max_attempts=2, ctx=RunContext()) == 1
