"""Shared doubles for the provision test modules."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


def result(returncode: int = 0, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def simple_spec() -> object:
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


def stub_runner(monkeypatch, data=None, outputs=None):
    """Stub runner collaborators; return the dict that _save_outputs fills."""
    import provision.azure_helpers as azh
    import provision.runner as runner
    import provision.state as state

    monkeypatch.setattr(runner, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(state, "_file_fingerprint", lambda paths, extra=None: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(state, "_load_outputs", lambda: dict(data or {}))
    saved = {}
    monkeypatch.setattr(state, "_save_outputs", lambda d, ctx: saved.update(d))
    monkeypatch.setattr(state, "_record_provision_success", lambda *a, **k: None)
    monkeypatch.setattr(azh, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(runner, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(runner, "fetch_deployment_outputs", lambda *a, **k: outputs)
    return saved


def stub_shared(monkeypatch):
    """Stub the shared step's collaborators; return (saved_outputs, shared)."""
    import provision.azure_helpers as azh
    import provision.integrations as integrations
    import provision.runner as runner
    import provision.state as state
    import provision.steps.shared as shared

    monkeypatch.setattr(runner, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(state, "_file_fingerprint", lambda paths, extra=None: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: False)
    monkeypatch.setattr(state, "_load_outputs", lambda: {})
    saved = {}
    monkeypatch.setattr(state, "_save_outputs", lambda d, ctx: saved.update(d))
    monkeypatch.setattr(state, "_record_provision_success", lambda *a, **k: None)
    monkeypatch.setattr(azh, "_run_az_account_set", lambda: None)
    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: True)
    monkeypatch.setattr(runner, "run_deployment", lambda *a, **k: 0)
    monkeypatch.setattr(shared, "_shared_deployment_name", lambda: "dep-shared")
    monkeypatch.setattr(shared, "_shared_rg_state", lambda: "Succeeded")
    monkeypatch.setattr(shared, "subscription_name", lambda: "sub")
    monkeypatch.setattr(shared, "login_server", lambda: "acrmemwell.azurecr.io")
    monkeypatch.setattr(integrations, "_validate_fn", lambda: None)
    return saved, shared


def stub_env_orchestration(monkeypatch):
    """Stub the env sub-steps; return the list of executed step names."""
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
    monkeypatch.setattr(orch.integrations, "_publish_fn", lambda name: (lambda *a, **k: 0))
    return calls
