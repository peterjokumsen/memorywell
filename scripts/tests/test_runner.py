"""Tests for the shared deployment runner."""

from dataclasses import replace

import pytest
from provision_helpers import simple_spec, stub_runner

pytestmark = pytest.mark.usefixtures("provision_env")


def test_runner_skips_on_cache_hit(monkeypatch):
    import provision.runner as runner
    import provision.state as state

    spec = simple_spec()
    monkeypatch.setattr(runner, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(state, "_file_fingerprint", lambda paths, extra=None: "fp")
    monkeypatch.setattr(state, "_should_skip_provision", lambda *a, **k: True)

    def boom(*a, **k):
        raise AssertionError("must not deploy on a cache hit")

    monkeypatch.setattr(runner, "run_deployment", boom)
    assert runner.run_step(spec, "create", ctx=state.RunContext()) == 0


def test_runner_what_if_prompts_and_respects_decline(monkeypatch):
    import provision.azure_helpers as azh
    import provision.runner as runner
    from provision.context import RunContext

    spec = simple_spec()
    stub_runner(monkeypatch)

    prompts = []
    monkeypatch.setattr(
        azh,
        "prompt_destructive_confirmation",
        lambda text, yes=False, ctx=None: prompts.append((text, ctx)) or False,
    )
    ctx = RunContext()
    assert runner.run_step(spec, "what-if", ctx=ctx) == 1
    assert prompts == [("", ctx)]

    monkeypatch.setattr(azh, "prompt_destructive_confirmation", lambda *a, **k: True)
    assert runner.run_step(spec, "what-if", ctx=ctx) == 0


def test_runner_fails_fast_without_upstream_outputs(monkeypatch):
    import provision.runner as runner
    from provision.context import RunContext

    spec = replace(simple_spec(), required_outputs=("foundation.identityId",))
    stub_runner(monkeypatch, data={})

    def boom(*a, **k):
        raise AssertionError("must not deploy without upstream outputs")

    monkeypatch.setattr(runner, "run_deployment", boom)
    assert runner.run_step(spec, "create", ctx=RunContext()) == 1
    assert runner.run_step(spec, "what-if", ctx=RunContext()) == 1


def test_runner_fingerprint_includes_upstream_outputs(monkeypatch):
    import provision.runner as runner
    import provision.state as state
    from provision.context import RunContext

    spec = replace(simple_spec(), required_outputs=("foundation.identityId",))
    stub_runner(monkeypatch, data={"foundation": {"identityId": "abc"}})
    seen = {}

    def fake_fingerprint(paths, extra=None):
        seen["extra"] = extra
        return "fp"

    monkeypatch.setattr(state, "_file_fingerprint", fake_fingerprint)
    assert runner.run_step(spec, "create", ctx=RunContext()) == 0
    assert seen["extra"] == {"foundation.identityId": "abc"}


def test_runner_saves_outputs_before_recording_cache(monkeypatch):
    import provision.runner as runner
    import provision.state as state
    from provision.context import RunContext

    spec = replace(
        simple_spec(),
        query="query",
        expected_fields=2,
        output_mapping=lambda parts: {"foundation": {"identityId": parts[0]}},
    )
    stub_runner(monkeypatch, outputs="id\tvalue")
    order = []
    monkeypatch.setattr(state, "_save_outputs", lambda d, ctx: order.append("save"))
    monkeypatch.setattr(state, "_record_provision_success", lambda *a: order.append("record"))
    assert runner.run_step(spec, "create", ctx=RunContext()) == 0
    assert order == ["save", "record"]


def test_runner_output_validation_can_abort(monkeypatch):
    import provision.runner as runner
    from provision.context import RunContext

    mapped = []
    spec = replace(
        simple_spec(),
        query="query",
        expected_fields=1,
        validate_outputs=lambda parts: 1,
        output_mapping=lambda parts: mapped.append(parts) or {},
    )
    stub_runner(monkeypatch, outputs="id")
    assert runner.run_step(spec, "create", ctx=RunContext()) == 1
    assert mapped == []


def test_runner_bicep_only_stops_after_deploy(monkeypatch):
    import provision.runner as runner
    from provision.context import RunContext

    def boom(*a, **k):
        raise AssertionError("after_deploy must not run for --bicep-only")

    spec = replace(
        simple_spec(),
        stop_after_deploy=True,
        bicep_only_message="submitted",
        after_deploy=boom,
    )
    stub_runner(monkeypatch)
    assert runner.run_step(spec, "create", ctx=RunContext(), bicep_only=True) == 0


def test_runner_hooks_receive_context(monkeypatch):
    import provision.runner as runner
    from provision.context import RunContext

    seen = {}
    spec = replace(
        simple_spec(),
        after_deploy=lambda dep, action, bicep_only, ctx: seen.update(deploy=ctx) or None,
        after_record=lambda action, bicep_only, skip_verify, ctx: seen.update(record=ctx) or None,
    )
    stub_runner(monkeypatch)
    ctx = RunContext(yes=True)
    assert runner.run_step(spec, "create", ctx=ctx) == 0
    assert seen == {"deploy": ctx, "record": ctx}
