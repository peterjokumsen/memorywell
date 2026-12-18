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
