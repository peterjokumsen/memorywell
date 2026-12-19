"""Tests for the provision package (subprocess/azure mocked)."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# env setup
ENV = {
    "BASE_NAME": "memwell",
    "ENVIRONMENT": "dev",
    "LOCATION": "westeurope",
    "SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000000",
}

PUBLIC_API = (
    "analyze_what_if_output",
    "build_parser",
    "check_prerequisites",
    "confirm_destructive",
    "confirm_destructive_changes",
    "has_destructive_changes",
    "main",
    "preflight",
    "preflight_checks",
    "prompt_destructive_confirmation",
    "provision_all",
    "provision_containerapp",
    "provision_databases",
    "provision_env",
    "provision_eventgrid",
    "provision_functions",
    "provision_foundation",
    "provision_shared",
    "publish",
    "publish_bff",
    "publish_containers",
    "publish_functions",
    "publish_web",
    "require_confirmation",
    "run_preflight",
    "summarize_what_if_drift",
    "validate_resources",
)


def _purge_modules() -> None:
    """Drop provision and its cached dependencies, including submodules."""
    for name in list(sys.modules):
        if (
            name == "provision"
            or name.startswith("provision.")
            or name in ("_common", "_log", "_azure")
        ):
            sys.modules.pop(name, None)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.chdir(Path(__file__).resolve().parent.parent)
    _purge_modules()


class _R:
    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


# ---------------------------------------------------------------------------
# Compatibility facade
# ---------------------------------------------------------------------------


def test_import_provision_resolves_to_package():
    import provision

    assert provision.__file__.endswith(str(Path("provision") / "__init__.py"))


def test_facade_exports_public_api():
    import provision

    missing = [name for name in PUBLIC_API if not hasattr(provision, name)]
    assert not missing
    # The facade is public-only: private helpers stay in their submodules.
    assert not hasattr(provision, "_load_outputs")
    assert not hasattr(provision, "_step_databases")


def test_compatibility_aliases_point_at_real_functions():
    import provision

    assert provision.run_preflight is provision.preflight
    assert provision.preflight_checks is provision.preflight
    assert provision.check_prerequisites is provision.preflight
    assert provision.confirm_destructive_changes is provision.confirm_destructive
    assert provision.require_confirmation is provision.confirm_destructive
    assert provision.has_destructive_changes is provision.analyze_what_if_output


# ---------------------------------------------------------------------------
# CLI parser and entry points
# ---------------------------------------------------------------------------


def test_parser_defaults():
    import provision

    args = provision.build_parser().parse_args([])
    assert args.target is None
    assert args.action == "create"
    assert args.deployment_mode == "all"
    assert args.bicep_only is False
    assert args.only is None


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
    # --only stays a string on the namespace; normalization happens later.
    assert args.only == "functions"


def test_direct_and_module_entries_reach_cli(tmp_path):
    import subprocess

    scripts = Path(__file__).resolve().parent.parent
    run_env = {**os.environ, "PYTHONPATH": str(scripts)}
    commands = [
        [sys.executable, str(scripts / "provision.py"), "--help"],
        [sys.executable, "-m", "provision", "--help"],
    ]
    for command in commands:
        result = subprocess.run(
            command, cwd=tmp_path, env=run_env, capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stderr
        assert "Provision MemoryWell Azure resources." in result.stdout


def test_main_defaults_to_all_non_tty(monkeypatch):
    import provision.cli as cli

    calls = {}

    def fake_all(*a, **k):
        calls["all"] = a
        return 0

    monkeypatch.setattr(cli, "provision_all", fake_all)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main([]) == 0
    assert "all" in calls


def test_interactive_menu_prints_equivalent(monkeypatch):
    import provision.cli as cli

    monkeypatch.setattr(cli, "_interactive_menu", lambda: ["shared"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    calls = {}

    def fake_shared(*a, **k):
        calls["shared"] = True
        return 0

    monkeypatch.setattr(cli, "provision_shared", fake_shared)
    assert cli.main([]) == 0
    assert calls["shared"] is True


def test_interactive_menu_preserves_multi_select(monkeypatch, capsys):
    import provision.cli as cli

    class FakeChoice:
        def __init__(self, label, value=None):
            self.label = label
            self.value = value

    class FakePrompt:
        def __init__(self, value):
            self.value = value

        def ask(self):
            return self.value

    class FakeQuestionary:
        Choice = FakeChoice

        def select(self, *a, **k):
            return FakePrompt("env")

        def checkbox(self, *a, **k):
            return FakePrompt(["databases", "eventgrid"])

    monkeypatch.setitem(sys.modules, "questionary", FakeQuestionary())
    selection = cli._interactive_menu()
    assert selection == ["env", "--only", "databases,eventgrid"]
    assert "databases,eventgrid" in capsys.readouterr().out


def test_main_target_routing(monkeypatch):
    import provision.cli as cli

    monkeypatch.setattr(cli, "provision_shared", lambda *a, **k: 7)
    assert cli.main(["shared", "--yes", "--skip-verify"]) == 7

    monkeypatch.setattr(cli, "provision_env", lambda *a, **k: 8)
    assert cli.main(["env", "--only", "databases"]) == 8

    monkeypatch.setattr(cli, "provision_all", lambda *a, **k: 9)
    assert cli.main(["all"]) == 9


def test_invalid_only_token_is_an_argparse_error():
    import provision.cli as cli

    with pytest.raises(SystemExit) as exc:
        cli.main(["env", "--only", "bogus"])
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# --only normalization and gating
# ---------------------------------------------------------------------------


def test_normalize_only():
    from provision.orchestrate import normalize_only

    assert normalize_only(None) == ()
    assert normalize_only("databases") == ("databases",)
    assert normalize_only(" databases, eventgrid,databases ") == ("databases", "eventgrid")
    assert normalize_only(["foundation", "databases,foundation"]) == ("foundation", "databases")
    with pytest.raises(ValueError):
        normalize_only("bogus")


def _stub_env_orchestration(monkeypatch):
    import provision.azure_helpers as azh
    import provision.orchestrate as orch

    calls = []
    monkeypatch.setattr(orch, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(azh, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(
        orch, "provision_foundation", lambda *a, **k: calls.append("foundation") or 0
    )
    for name in ("databases", "functions", "eventgrid", "containerapp"):
        monkeypatch.setattr(
            orch,
            f"provision_{name}",
            lambda *a, _n=name, **k: calls.append(_n) or 0,
        )
    monkeypatch.setattr(orch, "_publish_fn", lambda name: (lambda *a, **k: 0))
    return calls


def test_only_databases_does_not_run_foundation(monkeypatch):
    import provision.orchestrate as orch

    calls = _stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "all", "databases", skip_verify=True) == 0
    assert calls == ["databases"]


def test_only_foundation_runs_only_foundation(monkeypatch):
    import provision.orchestrate as orch

    calls = _stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "all", "foundation", skip_verify=True) == 0
    assert calls == ["foundation"]


def test_only_multiple_runs_each_selected_step(monkeypatch):
    import provision.orchestrate as orch

    calls = _stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "all", "databases,eventgrid", skip_verify=True) == 0
    assert calls == ["databases", "eventgrid"]


def test_only_does_not_widen_deployment_mode(monkeypatch):
    import provision.orchestrate as orch

    calls = _stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "databases", "functions", skip_verify=True) == 0
    assert calls == []


def test_provision_env_progress_advances_every_step(monkeypatch):
    import contextlib

    import provision.orchestrate as orch

    _stub_env_orchestration(monkeypatch)

    class Progress:
        def __init__(self):
            self.total = 0
            self.advances = 0

        def advance(self):
            self.advances += 1

    holder = {}

    @contextlib.contextmanager
    def fake_progress(total, label):
        progress = Progress()
        progress.total = total
        holder["progress"] = progress
        yield progress

    monkeypatch.setattr(orch, "progress_steps", fake_progress)
    for only in ("foundation", "databases", None):
        holder.clear()
        assert orch.provision_env("create", False, "all", only, skip_verify=True) == 0
        assert holder["progress"].total == 5
        assert holder["progress"].advances == 5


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

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", boom)
    assert provision.prompt_destructive_confirmation("+ create only") is True


def test_prompt_destructive_confirmation_declines(monkeypatch):
    import provision

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    assert provision.prompt_destructive_confirmation("- delete rg-x") is False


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
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert provision.confirm_destructive() is True


def test_confirm_destructive_tty_accepts(monkeypatch):
    import provision

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "y")
    assert provision.confirm_destructive() is True


def test_confirm_destructive_tty_declines(monkeypatch):
    import provision

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    assert provision.confirm_destructive() is False


def test_confirm_destructive_eof(monkeypatch):
    import provision

    def boom(*a):
        raise EOFError

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", boom)
    assert provision.confirm_destructive() is False


# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------


def test_preflight_ok(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "shutil", SimpleNamespace(which=lambda tool: "/usr/bin/az"))
    monkeypatch.setattr(azh, "run_capture", lambda *a, **k: _R(0, "sub-id\n"))
    monkeypatch.setattr(azh, "run", lambda *a, **k: None)
    assert azh.preflight() == 0


def test_preflight_skip():
    import provision.azure_helpers as azh

    assert azh.preflight(skip=True) == 0


def test_preflight_missing_base_name(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "BASE_NAME", "")
    assert azh.preflight() == 1


def test_preflight_missing_subscription(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "SUBSCRIPTION_ID", "")
    assert azh.preflight() == 1


def test_preflight_missing_tool(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "shutil", SimpleNamespace(which=lambda tool: None))
    assert azh.preflight() == 1


def test_preflight_not_logged_in(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "shutil", SimpleNamespace(which=lambda tool: "/usr/bin/az"))
    monkeypatch.setattr(azh, "run_capture", lambda *a, **k: _R(1))
    assert azh.preflight() == 1


# ---------------------------------------------------------------------------
# Runner: cache short-circuit
# ---------------------------------------------------------------------------


def _simple_spec(monkeypatch):
    import provision.runner as runner

    return runner.DeploymentStep(
        unit="env:test",
        command="provision-test",
        bicep_file=Path("test.bicep"),
        fingerprint_files=(Path("test.bicep"),),
        dep_name=lambda: "dep-test",
        parameters=lambda data: [],
        success_message="done",
        what_if_message="what-if done",
    )


def test_runner_skips_on_cache_hit(monkeypatch):
    import provision.runner as runner
    import provision.state as state

    spec = _simple_spec(monkeypatch)
    monkeypatch.setattr(runner, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(state, "_file_fingerprint", lambda paths: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: True)

    def boom(*a, **k):
        raise AssertionError("must not deploy on a cache hit")

    monkeypatch.setattr(runner, "run_deployment", boom)
    assert runner.run_step(spec, "create") == 0


def test_runner_what_if_prompts_and_respects_decline(monkeypatch):
    import provision.azure_helpers as azh
    import provision.runner as runner
    import provision.state as state

    spec = _simple_spec(monkeypatch)
    monkeypatch.setattr(runner, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(state, "_file_fingerprint", lambda paths: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(state, "_load_outputs", lambda: {})
    monkeypatch.setattr(azh, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(runner, "run_deployment", lambda *a, **k: 0)

    prompts = []
    monkeypatch.setattr(
        azh,
        "prompt_destructive_confirmation",
        lambda text, yes=False: prompts.append(text) or False,
    )
    assert runner.run_step(spec, "what-if") == 1
    assert prompts

    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: True)
    assert runner.run_step(spec, "what-if") == 0


# ---------------------------------------------------------------------------
# Foundation
# ---------------------------------------------------------------------------


def _stub_runner(monkeypatch, data=None, outputs=None):
    import provision.azure_helpers as azh
    import provision.runner as runner
    import provision.state as state

    monkeypatch.setattr(runner, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(state, "_file_fingerprint", lambda paths: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(state, "_load_outputs", lambda: dict(data or {}))
    saved = {}
    monkeypatch.setattr(state, "_save_outputs", lambda d: saved.update(d))
    monkeypatch.setattr(state, "_record_provision_success", lambda *a, **k: None)
    monkeypatch.setattr(azh, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(runner, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(runner, "fetch_deployment_outputs", lambda *a, **k: outputs)
    return saved


def test_provision_foundation_create(monkeypatch):
    import provision.steps.foundation as f

    saved = _stub_runner(monkeypatch, outputs="\t".join(f"v{i}" for i in range(12)))
    monkeypatch.setattr(f, "_prepare_resource_group", lambda: None)
    monkeypatch.setattr(f, "deployment_name", lambda: "mw-d-test")
    assert f.provision_foundation("create") == 0
    assert saved["foundation"]["identityId"] == "v0"
    assert saved["foundation"]["appInsightsConnectionString"] == "v11"


def test_foundation_skips_kv_grant_in_prod(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "prod")
    _purge_modules()
    import provision.azure_helpers as azh
    import provision.steps.foundation as f

    calls = {"grant": 0}
    monkeypatch.setattr(azh, "_grant_kv_write_access", lambda scope: calls.update(grant=1))
    monkeypatch.setattr(f, "run", lambda *a, **k: None)
    monkeypatch.setattr(f, "run_capture", lambda *a, **k: _R(0, ""))
    assert f._prepare_resource_group() is None
    assert calls["grant"] == 0


def test_foundation_grants_kv_in_dev(monkeypatch):
    import provision.azure_helpers as azh
    import provision.steps.foundation as f

    calls = {"grant": 0}
    monkeypatch.setattr(azh, "_grant_kv_write_access", lambda scope: calls.update(grant=1))
    monkeypatch.setattr(f, "run", lambda *a, **k: None)
    monkeypatch.setattr(f, "run_capture", lambda *a, **k: _R(0, ""))
    assert f._prepare_resource_group() is None
    assert calls["grant"] == 1


# ---------------------------------------------------------------------------
# Env steps: create runs
# ---------------------------------------------------------------------------


def test_provision_databases_create(monkeypatch):
    import provision.azure_helpers as azh
    import provision.steps.databases as db

    saved = _stub_runner(
        monkeypatch,
        data={"foundation": {"identityPrincipalId": "p"}},
        outputs="kv\tcosmos\tdb\tpg",
    )
    monkeypatch.setattr(db, "deployment_name", lambda: "mw-d-test")
    monkeypatch.setattr(azh, "_curl_client_ip", lambda: "1.2.3.4")
    assert db.provision_databases("create") == 0
    assert saved["databases"]["keyVaultUri"] == "kv"


def test_provision_functions_create(monkeypatch):
    import provision.steps.functions as fn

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
    saved = _stub_runner(monkeypatch, data=data, outputs="fa\tff\tfl\tsb\tba\tbf")
    monkeypatch.setattr(fn, "deployment_name", lambda: "mw-d-test")
    assert fn.provision_functions("create") == 0
    assert saved["functions"]["functionLogUrl"] == "fl"
    assert saved["bff"]["functionAppName"] == "ba"


def test_provision_eventgrid_create(monkeypatch):
    import provision.steps.eventgrid as eg

    data = {
        "foundation": {"storageAccountId": "sid", "dlqContainerName": "dlq"},
        "functions": {"functionLogUrl": "log"},
    }
    _stub_runner(monkeypatch, data=data)
    monkeypatch.setattr(eg, "deployment_name", lambda: "mw-d-test")
    assert eg.provision_eventgrid("create") == 0


def test_provision_containerapp_create(monkeypatch):
    import provision.steps.containerapp as ca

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
    saved = _stub_runner(monkeypatch, data=data, outputs="app\tfqdn\tweb\tme")
    monkeypatch.setattr(ca, "deployment_name", lambda: "mw-d-test")
    monkeypatch.setattr(ca, "login_server", lambda: "acr.io")
    assert ca.provision_containerapp("create") == 0
    assert saved["containerapp"]["webAppUrl"] == "web"


# ---------------------------------------------------------------------------
# What-if guards
# ---------------------------------------------------------------------------


def _stub_what_if(monkeypatch, module):
    import provision.state as state

    monkeypatch.setattr(state, "_file_fingerprint", lambda paths: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(state, "_load_outputs", lambda: {})
    monkeypatch.setattr(module, "deployment_name", lambda: "mw-d-test")


def test_what_if_databases_reports_missing_outputs(monkeypatch):
    import provision.steps.databases as db

    _stub_what_if(monkeypatch, db)
    assert db.provision_databases("what-if") == 1


def test_what_if_containerapp_reports_missing_outputs(monkeypatch):
    import provision.steps.containerapp as ca

    _stub_what_if(monkeypatch, ca)
    assert ca.provision_containerapp("what-if") == 1


# ---------------------------------------------------------------------------
# Shared step
# ---------------------------------------------------------------------------


def _stub_shared(monkeypatch):
    import provision.azure_helpers as azh
    import provision.runner as runner
    import provision.state as state
    import provision.steps.shared as shared

    monkeypatch.setattr(runner, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(state, "_file_fingerprint", lambda paths: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(state, "_load_outputs", lambda: {})
    saved = {}
    monkeypatch.setattr(state, "_save_outputs", lambda d: saved.update(d))
    monkeypatch.setattr(state, "_record_provision_success", lambda *a, **k: None)
    monkeypatch.setattr(azh, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: True)
    monkeypatch.setattr(runner, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(shared, "_shared_deployment_name", lambda: "dep-shared")
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "Succeeded")
    monkeypatch.setattr(shared, "subscription_name", lambda: "sub")
    monkeypatch.setattr(shared, "login_server", lambda: "acrmemwell.azurecr.io")
    return saved, shared


def test_provision_shared_create_success(monkeypatch):
    import provision.orchestrate as orch
    import provision.runner as runner

    saved, shared = _stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_wait_for_shared_deployment", lambda dep: 0)
    monkeypatch.setattr(
        runner,
        "fetch_deployment_outputs",
        lambda *a, **k: "acrmemwell\tacrmemwell.azurecr.io",
    )
    monkeypatch.setattr(orch, "_validate_fn", lambda: lambda: 0)
    assert shared.provision_shared("create", False) == 0
    assert saved["shared"]["loginServer"] == "acrmemwell.azurecr.io"


def test_provision_shared_uses_shared_resource_group(monkeypatch):
    import provision.orchestrate as orch
    import provision.runner as runner

    _, shared = _stub_shared(monkeypatch)
    seen = {}

    def fake_run_deployment(rg_name, dep_name, *args, **kwargs):
        seen["rg"] = rg_name
        return 0

    monkeypatch.setattr(runner, "run_deployment", fake_run_deployment)
    monkeypatch.setattr(shared, "_wait_for_shared_deployment", lambda dep: 0)
    monkeypatch.setattr(
        runner,
        "fetch_deployment_outputs",
        lambda *a, **k: "acrmemwell\tacrmemwell.azurecr.io",
    )
    monkeypatch.setattr(orch, "_validate_fn", lambda: None)
    assert shared.provision_shared("create", False) == 0
    assert seen["rg"] == shared.SHARED_RG_NAME


def test_provision_shared_deleting_rg(monkeypatch):
    _, shared = _stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "Deleting")
    assert shared.provision_shared("what-if", False) == 1


def test_provision_shared_what_if_confirmation(monkeypatch):
    import provision.azure_helpers as azh

    _, shared = _stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "absent")
    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: False)
    assert shared.provision_shared("what-if", False) == 1
    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: True)
    assert shared.provision_shared("what-if", False) == 0


def test_provision_shared_bicep_only(monkeypatch):
    _, shared = _stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "absent")

    def boom(*a, **k):
        raise AssertionError("must not wait for a bicep-only deployment")

    monkeypatch.setattr(shared, "_wait_for_shared_deployment", boom)
    assert shared.provision_shared("create", True) == 0


def test_provision_shared_login_mismatch(monkeypatch):
    import provision.runner as runner

    _, shared = _stub_shared(monkeypatch)
    monkeypatch.setattr(shared, "_wait_for_shared_deployment", lambda dep: 0)
    monkeypatch.setattr(runner, "fetch_deployment_outputs", lambda *a, **k: "acr\tother.io")
    assert shared.provision_shared("create", False) == 1


def test_wait_for_shared_deployment_reuses_is_dry_run(monkeypatch):
    import provision.steps.shared as shared

    monkeypatch.setattr(shared.state, "_is_dry_run", lambda: True)

    def boom(*a, **k):
        raise AssertionError("must not poll in dry-run")

    monkeypatch.setattr(shared, "run_capture", boom)
    assert shared._wait_for_shared_deployment("dep") == 0


def test_wait_for_shared_deployment_succeeds(monkeypatch):
    import provision.steps.shared as shared

    monkeypatch.setattr(shared.state, "_is_dry_run", lambda: False)
    monkeypatch.setattr(shared, "run_capture", lambda *a, **k: _R(0, "Succeeded"))
    monkeypatch.setattr(shared, "CI", True)
    assert shared._wait_for_shared_deployment("dep") == 0


# ---------------------------------------------------------------------------
# State: outputs, cache and atomic writes
# ---------------------------------------------------------------------------


def test_load_outputs_missing_and_invalid(monkeypatch, tmp_path):
    import provision.state as state

    f = tmp_path / "out.json"
    monkeypatch.setattr(state, "OUTPUTS_FILE", f)
    assert state._load_outputs() == {}
    f.write_text("{not json")
    assert state._load_outputs() == {}
    f.write_text('{"a": 1}')
    assert state._load_outputs() == {"a": 1}


def test_save_outputs_skips_in_dry_run(monkeypatch, tmp_path):
    import provision.state as state

    f = tmp_path / "out.json"
    monkeypatch.setattr(state, "OUTPUTS_FILE", f)
    monkeypatch.setattr(state, "_is_dry_run", lambda: True)
    state._save_outputs({"a": 1})
    assert not f.exists()
    monkeypatch.setattr(state, "_is_dry_run", lambda: False)
    state._save_outputs({"a": 1})
    assert f.is_file()


def test_save_outputs_cleans_temp_file_on_failure(monkeypatch, tmp_path):
    import provision.state as state

    target = tmp_path / "out.json"
    monkeypatch.setattr(state, "OUTPUTS_FILE", target)
    monkeypatch.setattr(state, "_is_dry_run", lambda: False)

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(state.os, "replace", boom)
    with pytest.raises(OSError):
        state._save_outputs({"a": 1})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_save_outputs_preserves_existing_mode(monkeypatch, tmp_path):
    import provision.state as state

    target = tmp_path / "out.json"
    target.write_text("{}")
    target.chmod(0o640)
    monkeypatch.setattr(state, "OUTPUTS_FILE", target)
    monkeypatch.setattr(state, "_is_dry_run", lambda: False)
    state._save_outputs({"a": 1})
    assert target.stat().st_mode & 0o777 == 0o640


def test_save_provision_cache_swallows_write_errors(monkeypatch, tmp_path):
    import provision.state as state

    cache_dir = tmp_path / "cache"
    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", cache_dir / "cache.json")
    monkeypatch.setattr(state, "_is_dry_run", lambda: False)

    def boom(src, dst):
        raise OSError("nope")

    monkeypatch.setattr(state.os, "replace", boom)
    state._save_provision_cache({"a": 1})  # must not raise
    assert list(cache_dir.iterdir()) == []


def test_load_provision_cache_invalid(monkeypatch, tmp_path):
    import provision.state as state

    f = tmp_path / "cache.json"
    f.write_text("{bad")
    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", f)
    assert state._load_provision_cache() == {}


def test_file_fingerprint_differs_for_missing(tmp_path):
    import provision.state as state

    real = tmp_path / "a.txt"
    real.write_text("hello")
    missing = tmp_path / "missing.txt"
    assert state._file_fingerprint([real]) != state._file_fingerprint([missing])


def test_cache_ignored_env(monkeypatch):
    import provision.state as state

    monkeypatch.setenv("IGNORE_PROVISION_CACHE", "1")
    assert state._cache_ignored(False) is True
    monkeypatch.delenv("IGNORE_PROVISION_CACHE")
    assert state._cache_ignored(False) is False
    assert state._cache_ignored(True) is True


def test_should_skip_provision_cache_hit(monkeypatch, tmp_path):
    import provision.state as state

    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(state, "run_capture", lambda *a, **k: _R(0, "rg"))
    state._save_provision_cache({"env:foundation": {"success": True, "fingerprint": "fp"}})
    assert state._should_skip_provision("env:foundation", "fp", False) is True


def test_should_skip_provision_drops_cache_when_rg_missing(monkeypatch, tmp_path):
    import provision.state as state

    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(state, "run_capture", lambda *a, **k: _R(1))
    state._save_provision_cache({"env:foundation": {"success": True, "fingerprint": "fp"}})
    assert state._should_skip_provision("env:foundation", "fp", False) is False
    assert state._load_provision_cache() == {}


def test_curl_client_ip_failure(monkeypatch):
    import provision.azure_helpers as azh

    def boom(*a, **k):
        raise RuntimeError("no curl")

    monkeypatch.setattr(azh, "run_capture", boom)
    assert azh._curl_client_ip() == ""


def test_jq_missing_keys_are_empty():
    from provision.state import _jq

    assert _jq({}, "foundation", "identityId") == ""
    assert _jq({"a": {"b": None}}, "a", "b") == ""
    assert _jq({"a": {"b": "v"}}, "a", "b") == "v"


def test_missing_what_if_outputs():
    from provision.state import _missing_what_if_outputs

    data = {"foundation": {"identityId": "x"}}
    assert _missing_what_if_outputs(data, ["foundation.identityId", "databases.keyVaultUri"]) == [
        "databases.keyVaultUri"
    ]


# ---------------------------------------------------------------------------
# All orchestration
# ---------------------------------------------------------------------------


def test_provision_all_success(monkeypatch):
    import provision.orchestrate as orch

    monkeypatch.setattr(orch, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(orch, "provision_shared", lambda *a, **k: 0)
    monkeypatch.setattr(orch, "provision_env", lambda *a, **k: 0)
    assert orch.provision_all("create", False, "all", skip_verify=True) == 0


def test_provision_all_shared_failure(monkeypatch):
    import provision.orchestrate as orch

    monkeypatch.setattr(orch, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(orch, "provision_shared", lambda *a, **k: 1)
    monkeypatch.setattr(orch, "provision_env", lambda *a, **k: 0)
    assert orch.provision_all("create", False, "all") == 1
