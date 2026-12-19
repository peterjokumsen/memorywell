"""Tests for provision orchestration: --only gating, progress and flows."""

import contextlib

import pytest
from provision_helpers import stub_env_orchestration

pytestmark = pytest.mark.usefixtures("provision_env")


def test_normalize_only():
    from provision.orchestrate import normalize_only

    assert normalize_only(None) == ()
    assert normalize_only("databases") == ("databases",)
    assert normalize_only(" databases, eventgrid,databases ") == ("databases", "eventgrid")
    assert normalize_only(["foundation", "databases,foundation"]) == (
        "foundation",
        "databases",
    )
    with pytest.raises(ValueError):
        normalize_only("bogus")


def test_validate_env_args():
    import provision.orchestrate as orch

    assert orch._validate_env_args("bogus", "all", False) == 1
    assert orch._validate_env_args("create", "bogus", False) == 1
    assert orch._validate_env_args("what-if", "all", True) == 1
    assert orch._validate_env_args("create", "all", False) is None


def test_only_databases_does_not_run_foundation(monkeypatch):
    import provision.orchestrate as orch

    calls = stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "all", "databases", skip_verify=True) == 0
    assert calls == ["databases"]


def test_only_foundation_runs_only_foundation(monkeypatch):
    import provision.orchestrate as orch

    calls = stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "all", "foundation", skip_verify=True) == 0
    assert calls == ["foundation"]


def test_only_multiple_runs_each_selected_step(monkeypatch):
    import provision.orchestrate as orch

    calls = stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "all", "databases,eventgrid", skip_verify=True) == 0
    assert calls == ["databases", "eventgrid"]


def test_only_does_not_widen_deployment_mode(monkeypatch):
    import provision.orchestrate as orch

    calls = stub_env_orchestration(monkeypatch)
    assert orch.provision_env("create", False, "databases", "functions", skip_verify=True) == 0
    assert calls == []


def test_provision_env_rejects_invalid_only(monkeypatch):
    import provision.orchestrate as orch

    monkeypatch.setattr(orch, "init_command_log", lambda *a, **k: None)
    assert orch.provision_env("create", False, "all", "bogus") == 1


def test_provision_env_progress_advances_every_step(monkeypatch):
    import provision.orchestrate as orch

    stub_env_orchestration(monkeypatch)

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


def test_skip_verify_propagates_and_skips_validation(monkeypatch):
    import provision.orchestrate as orch

    calls = {"validate": 0}

    def fake_validate():
        calls["validate"] += 1
        return 0

    monkeypatch.setattr(orch, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(orch.integrations, "_validate_fn", lambda: fake_validate)
    monkeypatch.setattr(orch.azure_helpers, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(orch, "provision_foundation", lambda *a, **k: 0)
    for name in ("databases", "functions", "eventgrid", "containerapp"):
        monkeypatch.setattr(orch, f"_step_{name}", lambda *a, **k: None)

    assert orch.provision_env("create", False, "all", None, skip_verify=False) == 0
    assert calls["validate"] == 1

    calls["validate"] = 0
    assert orch.provision_env("create", False, "all", None, skip_verify=True) == 0
    assert calls["validate"] == 0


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


def test_provision_all_threads_context(monkeypatch):
    import provision.orchestrate as orch
    from provision.context import RunContext

    seen = {}
    monkeypatch.setattr(orch, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(
        orch, "provision_shared", lambda *a, **k: seen.update(shared=k.get("ctx")) or 0
    )
    monkeypatch.setattr(orch, "provision_env", lambda *a, **k: seen.update(env=k.get("ctx")) or 0)
    ctx = RunContext(yes=True)
    assert orch.provision_all("create", False, "all", ctx=ctx) == 0
    assert seen == {"shared": ctx, "env": ctx}
