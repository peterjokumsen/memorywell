"""Tests for scripts/provision.py orchestration (subprocess/azure mocked)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# env setup
ENV = {
    "BASE_NAME": "memwell",
    "ENVIRONMENT": "dev",
    "LOCATION": "westeurope",
    "SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000000",
}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(Path(__file__).resolve().parent.parent)
    # clear cached modules
    for m in ("_common", "_log", "_azure", "provision"):
        sys.modules.pop(m, None)


def test_parser_defaults():
    import provision

    args = provision.build_parser().parse_args([])
    assert args.target is None
    assert args.action == "create"
    assert args.deployment_mode == "all"
    assert args.bicep_only is False


def test_parser_target_and_flags():
    import provision

    args = provision.build_parser().parse_args(
        [
            "env",
            "--action",
            "what-if",
            "--bicep-only",
            "--deployment-mode",
            "databases",
            "--only",
            "functions",
        ]
    )
    assert args.target == "env"
    assert args.action == "what-if"
    assert args.bicep_only is True
    assert args.deployment_mode == "databases"
    assert args.only == "functions"


def test_main_defaults_to_all_non_tty(monkeypatch):
    import provision

    calls = {}

    def fake_shared(action, bicep_only, ignore_cache=False, skip_verify=False):
        calls["shared"] = (action, bicep_only, ignore_cache, skip_verify)
        return 0

    def fake_env(action, bicep_only, deployment_mode, only, ignore_cache=False, skip_verify=False):
        calls["env"] = (action, bicep_only, deployment_mode, only, ignore_cache, skip_verify)
        return 0

    monkeypatch.setattr(provision, "provision_shared", fake_shared)
    monkeypatch.setattr(provision, "provision_env", fake_env)
    # ensure non-tty
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    rc = provision.main([])
    assert rc == 0
    assert "shared" in calls
    assert "env" in calls


def test_interactive_menu_prints_equivalent(monkeypatch, capsys):
    import provision

    # simulate questionary
    class Q:
        def select(self, *a, **k):
            return self

        def checkbox(self, *a, **k):
            return self

        def ask(self):
            return "shared"

    monkeypatch.setattr(provision, "_interactive_menu", lambda: ["shared"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    calls = {}

    def fake_shared(action, bicep_only, ignore_cache=False, skip_verify=False):
        calls["shared"] = True
        return 0

    monkeypatch.setattr(provision, "provision_shared", fake_shared)
    rc = provision.main([])
    assert rc == 0
    assert "shared" in calls


# ---------------------------------------------------------------------------
# Destructive-change detection
# ---------------------------------------------------------------------------


def test_analyze_what_if_output_delete():
    import provision

    assert provision.analyze_what_if_output("Resource will be Delete") is True
    assert provision.has_destructive_changes("nothing here") is False


def test_summarize_what_if_drift():
    import provision

    text = "+ create foo\n- delete bar\n~ modify baz"
    out = provision.summarize_what_if_drift(text)
    assert any("delete bar" in x.lower() for x in out)


def test_prompt_destructive_confirmation_ci(monkeypatch):
    import provision

    monkeypatch.setenv("CI", "true")
    assert provision.prompt_destructive_confirmation("delete x", yes=False) is True


# ---------------------------------------------------------------------------
# End-to-end --skip-verify wiring
# ---------------------------------------------------------------------------


def test_skip_verify_propagates_and_skips_validation(monkeypatch):
    import provision

    calls = {"validate": 0}

    def fake_validate():
        calls["validate"] += 1
        return 0

    monkeypatch.setattr(provision, "_validate_fn", lambda: fake_validate)
    # Also patch module-level alias used by some callers.
    monkeypatch.setattr(provision, "validate_resources", fake_validate)

    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(provision, "provision_foundation", lambda *a, **k: 0)
    monkeypatch.setattr(provision, "_step_databases", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_step_functions", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_step_eventgrid", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_step_containerapp", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_load_outputs", lambda: {})
    monkeypatch.setattr(provision, "_save_outputs", lambda d: None)
    monkeypatch.setattr(provision, "_record_provision_success", lambda *a, **k: None)

    # Without skip_verify -> validate should be invoked.
    rc = provision.provision_env("create", False, "all", None, ignore_cache=True, skip_verify=False)
    assert rc == 0
    assert calls["validate"] == 1

    # With skip_verify -> validate should not be invoked.
    calls["validate"] = 0
    rc = provision.provision_env("create", False, "all", None, ignore_cache=True, skip_verify=True)
    assert rc == 0
    assert calls["validate"] == 0


# ---------------------------------------------------------------------------
# RBAC: interactive grants only in dev
# ---------------------------------------------------------------------------


def test_foundation_skips_kv_grant_in_prod(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "prod")
    # reload module constants
    for m in ("_common", "provision"):
        sys.modules.pop(m, None)
    import provision as p

    calls = {"grant": 0}

    def fake_grant(scope):
        calls["grant"] += 1

    monkeypatch.setattr(p, "_grant_kv_write_access", fake_grant)
    monkeypatch.setattr(p, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(p, "run", lambda *a, **k: None)
    monkeypatch.setattr(
        p, "run_capture", lambda *a, **k: type("R", (), {"returncode": 0, "stdout": ""})()
    )
    monkeypatch.setattr(p, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(p, "fetch_deployment_outputs", lambda *a, **k: "\t".join(["x"] * 12))
    monkeypatch.setattr(p, "_load_outputs", lambda: {})
    monkeypatch.setattr(p, "_save_outputs", lambda d: None)
    monkeypatch.setattr(p, "_record_provision_success", lambda *a, **k: None)
    monkeypatch.setattr(p, "_file_fingerprint", lambda paths: "fp")

    rc = p.provision_foundation("create", ignore_cache=True)
    assert rc == 0
    assert calls["grant"] == 0


def test_foundation_grants_kv_in_dev(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "dev")
    for m in ("_common", "provision"):
        sys.modules.pop(m, None)
    import provision as p

    calls = {"grant": 0}

    def fake_grant(scope):
        calls["grant"] += 1

    monkeypatch.setattr(p, "_grant_kv_write_access", fake_grant)
    monkeypatch.setattr(p, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(p, "run", lambda *a, **k: None)
    monkeypatch.setattr(
        p, "run_capture", lambda *a, **k: type("R", (), {"returncode": 0, "stdout": ""})()
    )
    monkeypatch.setattr(p, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(p, "fetch_deployment_outputs", lambda *a, **k: "\t".join(["x"] * 12))
    monkeypatch.setattr(p, "_load_outputs", lambda: {})
    monkeypatch.setattr(p, "_save_outputs", lambda d: None)
    monkeypatch.setattr(p, "_record_provision_success", lambda *a, **k: None)
    monkeypatch.setattr(p, "_file_fingerprint", lambda paths: "fp")
    # Skip cache check
    monkeypatch.setattr(p, "_should_skip_provision", lambda *a, **k: False)

    rc = p.provision_foundation("create", ignore_cache=True)
    assert rc == 0
    assert calls["grant"] == 1


# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------


class _R:
    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def test_preflight_ok(monkeypatch):
    import provision

    monkeypatch.setattr(provision.shutil, "which", lambda tool: "/usr/bin/az")
    monkeypatch.setattr(provision, "run_capture", lambda *a, **k: _R(0, "sub-id\n"))
    monkeypatch.setattr(provision, "run", lambda *a, **k: None)
    assert provision.preflight() == 0


def test_preflight_skip():
    import provision

    assert provision.preflight(skip=True) == 0


def test_preflight_missing_base_name(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "BASE_NAME", "")
    assert provision.preflight() == 1


def test_preflight_missing_subscription(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "SUBSCRIPTION_ID", "")
    assert provision.preflight() == 1


def test_preflight_missing_tool(monkeypatch):
    import provision

    monkeypatch.setattr(provision.shutil, "which", lambda tool: None)
    assert provision.preflight() == 1


def test_preflight_not_logged_in(monkeypatch):
    import provision

    monkeypatch.setattr(provision.shutil, "which", lambda tool: "/usr/bin/az")
    monkeypatch.setattr(provision, "run_capture", lambda *a, **k: _R(1))
    assert provision.preflight() == 1


# ---------------------------------------------------------------------------
# Destructive-change confirmation
# ---------------------------------------------------------------------------


def test_confirm_destructive_yes_flag():
    import provision

    assert provision.confirm_destructive(yes=True) is True


def test_confirm_destructive_ci(monkeypatch):
    import provision

    monkeypatch.setenv("CI", "true")
    assert provision.confirm_destructive() is True


def test_confirm_destructive_non_tty(monkeypatch):
    import provision

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(provision.sys.stdin, "isatty", lambda: False)
    assert provision.confirm_destructive() is True


def test_confirm_destructive_tty_accepts(monkeypatch):
    import provision

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(provision.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "y")
    assert provision.confirm_destructive() is True


def test_confirm_destructive_tty_declines(monkeypatch):
    import provision

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(provision.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    assert provision.confirm_destructive() is False


def test_confirm_destructive_eof(monkeypatch):
    import provision

    def boom(*a):
        raise EOFError

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(provision.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", boom)
    assert provision.confirm_destructive() is False


def test_analyze_what_if_output_variants():
    import provision

    assert provision.analyze_what_if_output("") is False
    assert provision.analyze_what_if_output("+ create rg-x") is False
    assert provision.analyze_what_if_output("~ modify rg-x") is False
    assert provision.analyze_what_if_output("- rg-x") is True
    assert provision.analyze_what_if_output("resource will be DELETE") is True


def test_summarize_what_if_drift_filters():
    import provision

    text = "+ create a\n- delete b\n~ modify c"
    out = provision.summarize_what_if_drift(text)
    assert len(out) == 1
    assert "delete b" in out[0]


def test_prompt_destructive_confirmation_no_drift(monkeypatch):
    import provision

    def boom(*a):
        raise AssertionError("must not prompt without destructive changes")

    monkeypatch.setattr(provision.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", boom)
    assert provision.prompt_destructive_confirmation("+ create only") is True


def test_prompt_destructive_confirmation_declines(monkeypatch):
    import provision

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(provision.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    assert provision.prompt_destructive_confirmation("- delete rg-x") is False


# ---------------------------------------------------------------------------
# Safe output access / what-if guards
# ---------------------------------------------------------------------------


def test_jq_missing_keys_are_empty():
    import provision

    assert provision._jq({}, "foundation", "identityId") == ""
    assert provision._jq({"a": {"b": None}}, "a", "b") == ""
    assert provision._jq({"a": {"b": "v"}}, "a", "b") == "v"


def test_missing_what_if_outputs():
    import provision

    data = {"foundation": {"identityId": "x"}}
    assert provision._missing_what_if_outputs(
        data, ["foundation.identityId", "databases.keyVaultUri"]
    ) == ["databases.keyVaultUri"]


def test_what_if_databases_reports_missing_outputs(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "deployment_name", lambda: "mw-d-test")
    monkeypatch.setattr(provision, "_load_outputs", lambda: {})
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    assert provision.provision_databases("what-if") == 1


def test_what_if_containerapp_reports_missing_outputs(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "deployment_name", lambda: "mw-d-test")
    monkeypatch.setattr(provision, "_load_outputs", lambda: {})
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    assert provision.provision_containerapp("what-if") == 1


# ---------------------------------------------------------------------------
# Coverage: outputs/cache helpers and orchestration paths
# ---------------------------------------------------------------------------


def test_load_outputs_missing_and_invalid(monkeypatch, tmp_path):
    import provision

    f = tmp_path / "out.json"
    monkeypatch.setattr(provision, "OUTPUTS_FILE", f)
    assert provision._load_outputs() == {}
    f.write_text("{not json")
    assert provision._load_outputs() == {}
    f.write_text('{"a": 1}')
    assert provision._load_outputs() == {"a": 1}


def test_save_outputs_skips_in_dry_run(monkeypatch, tmp_path):
    import provision

    f = tmp_path / "out.json"
    monkeypatch.setattr(provision, "OUTPUTS_FILE", f)
    monkeypatch.setattr(provision, "_is_dry_run", lambda: True)
    provision._save_outputs({"a": 1})
    assert not f.exists()
    monkeypatch.setattr(provision, "_is_dry_run", lambda: False)
    provision._save_outputs({"a": 1})
    assert f.is_file()


def test_load_provision_cache_invalid(monkeypatch, tmp_path):
    import provision

    f = tmp_path / "cache.json"
    f.write_text("{bad")
    monkeypatch.setattr(provision, "PROVISION_CACHE_FILE", f)
    assert provision._load_provision_cache() == {}


def test_file_fingerprint_differs_for_missing(tmp_path):
    import provision

    real = tmp_path / "a.txt"
    real.write_text("hello")
    missing = tmp_path / "missing.txt"
    assert provision._file_fingerprint([real]) != provision._file_fingerprint([missing])


def test_cache_ignored_env(monkeypatch):
    import provision

    monkeypatch.setenv("IGNORE_PROVISION_CACHE", "1")
    assert provision._cache_ignored(False) is True
    monkeypatch.delenv("IGNORE_PROVISION_CACHE")
    assert provision._cache_ignored(False) is False
    assert provision._cache_ignored(True) is True


def test_curl_client_ip_failure(monkeypatch):
    import provision

    def boom(*a, **k):
        raise RuntimeError("no curl")

    monkeypatch.setattr(provision, "run_capture", boom)
    assert provision._curl_client_ip() == ""


def test_provision_shared_create_success(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(provision, "_shared_deployment_name", lambda: "dep-shared")
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(provision, "_shared_rg_state", lambda: "Succeeded")
    monkeypatch.setattr(provision, "subscription_name", lambda: "sub")
    monkeypatch.setattr(provision, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(provision, "_wait_for_shared_deployment", lambda dep: 0)
    monkeypatch.setattr(
        provision,
        "fetch_deployment_outputs",
        lambda *a, **k: "acrmemwell\tacrmemwell.azurecr.io",
    )
    monkeypatch.setattr(provision, "login_server", lambda: "acrmemwell.azurecr.io")
    monkeypatch.setattr(provision, "_record_provision_success", lambda *a, **k: None)
    monkeypatch.setattr(provision, "validate_resources", lambda: 0)
    assert provision.provision_shared("create", False) == 0


def test_provision_shared_deleting_rg(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_shared_deployment_name", lambda: "dep-shared")
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(provision, "_shared_rg_state", lambda: "Deleting")
    assert provision.provision_shared("what-if", False) == 1


def test_provision_shared_what_if_confirmation(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_shared_deployment_name", lambda: "dep-shared")
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(provision, "_shared_rg_state", lambda: "absent")
    monkeypatch.setattr(provision, "subscription_name", lambda: "sub")
    monkeypatch.setattr(provision, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(provision, "prompt_destructive_confirmation", lambda *a, **k: False)
    assert provision.provision_shared("what-if", False) == 1
    monkeypatch.setattr(provision, "prompt_destructive_confirmation", lambda *a, **k: True)
    assert provision.provision_shared("what-if", False) == 0


def test_provision_shared_bicep_only(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_shared_deployment_name", lambda: "dep-shared")
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(provision, "_shared_rg_state", lambda: "absent")
    monkeypatch.setattr(provision, "subscription_name", lambda: "sub")
    monkeypatch.setattr(provision, "run_deployment", lambda *a, **k: 0)
    assert provision.provision_shared("create", True) == 0


def test_provision_shared_login_mismatch(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(provision, "_shared_deployment_name", lambda: "dep-shared")
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(provision, "_shared_rg_state", lambda: "Succeeded")
    monkeypatch.setattr(provision, "subscription_name", lambda: "sub")
    monkeypatch.setattr(provision, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(provision, "_wait_for_shared_deployment", lambda dep: 0)
    monkeypatch.setattr(provision, "fetch_deployment_outputs", lambda *a, **k: "acr\tother.io")
    monkeypatch.setattr(provision, "login_server", lambda: "acrmemwell.azurecr.io")
    assert provision.provision_shared("create", False) == 1


def _stub_env_steps(monkeypatch, provision):
    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(provision, "deployment_name", lambda: "mw-d-test")
    monkeypatch.setattr(provision, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(provision, "_curl_client_ip", lambda: "1.2.3.4")
    monkeypatch.setattr(provision, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(
        provision, "_load_outputs", lambda: {"foundation": {"identityPrincipalId": "p"}}
    )
    monkeypatch.setattr(provision, "_save_outputs", lambda d: None)
    monkeypatch.setattr(provision, "_record_provision_success", lambda *a, **k: None)


def test_provision_databases_create(monkeypatch):
    import provision

    _stub_env_steps(monkeypatch, provision)
    monkeypatch.setattr(provision, "fetch_deployment_outputs", lambda *a, **k: "kv\tcosmos\tdb\tpg")
    assert provision.provision_databases("create") == 0


def test_provision_functions_create(monkeypatch):
    import provision

    _stub_env_steps(monkeypatch, provision)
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
    monkeypatch.setattr(provision, "_load_outputs", lambda: data)
    monkeypatch.setattr(
        provision, "fetch_deployment_outputs", lambda *a, **k: "fa\tff\tfl\tsb\tba\tbf"
    )
    assert provision.provision_functions("create") == 0


def test_provision_eventgrid_create(monkeypatch):
    import provision

    _stub_env_steps(monkeypatch, provision)
    data = {
        "foundation": {"storageAccountId": "sid", "dlqContainerName": "dlq"},
        "functions": {"functionLogUrl": "log"},
    }
    monkeypatch.setattr(provision, "_load_outputs", lambda: data)
    assert provision.provision_eventgrid("create") == 0


def test_provision_containerapp_create(monkeypatch):
    import provision

    _stub_env_steps(monkeypatch, provision)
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
    monkeypatch.setattr(provision, "_load_outputs", lambda: data)
    monkeypatch.setattr(provision, "login_server", lambda: "acr.io")
    monkeypatch.setattr(provision, "fetch_deployment_outputs", lambda *a, **k: "app\tfqdn\tweb\tme")
    assert provision.provision_containerapp("create") == 0


def test_provision_all_success(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "provision_shared", lambda *a, **k: 0)
    monkeypatch.setattr(provision, "provision_env", lambda *a, **k: 0)
    assert provision.provision_all("create", False, "all", skip_verify=True) == 0


def test_provision_all_shared_failure(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(provision, "provision_shared", lambda *a, **k: 1)
    monkeypatch.setattr(provision, "provision_env", lambda *a, **k: 0)
    assert provision.provision_all("create", False, "all") == 1


def test_main_target_routing(monkeypatch):
    import provision

    monkeypatch.setattr(provision, "provision_shared", lambda *a, **k: 7)
    assert provision.main(["shared", "--yes", "--skip-verify"]) == 7

    monkeypatch.setattr(provision, "provision_env", lambda *a, **k: 8)
    assert provision.main(["env", "--only", "databases"]) == 8

    monkeypatch.setattr(provision, "provision_all", lambda *a, **k: 9)
    assert provision.main(["all"]) == 9
