"""Tests for the provision CLI, facade and entry points."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("provision_env")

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


def test_parser_accepts_multiple_only_values():
    import provision

    args = provision.build_parser().parse_args(["--only", "databases,eventgrid"])
    assert args.only == "databases,eventgrid"


def test_direct_and_module_entries_reach_cli(tmp_path):
    scripts = Path(__file__).resolve().parent.parent
    run_env = {**os.environ, "PYTHONPATH": str(scripts)}
    commands = [
        [sys.executable, str(scripts / "provision.py"), "--help"],
        [sys.executable, "-m", "provision", "--help"],
    ]
    for command in commands:
        completed = subprocess.run(
            command, cwd=tmp_path, env=run_env, capture_output=True, text=True, check=False
        )
        assert completed.returncode == 0, completed.stderr
        assert "Provision MemoryWell Azure resources." in completed.stdout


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


def test_main_builds_run_context(monkeypatch):
    import provision.cli as cli

    captured = {}
    monkeypatch.setattr(cli, "provision_all", lambda *a, **k: captured.update(k) or 0)
    assert cli.main(["all", "--yes", "--dry-run", "--ignore-cache"]) == 0
    ctx = captured["ctx"]
    assert ctx.yes is True
    assert ctx.dry_run is True
    assert ctx.ignore_cache is True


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
