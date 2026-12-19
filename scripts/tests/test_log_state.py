"""Focused tests for the _log.state accessors."""

import os

import pytest

pytestmark = pytest.mark.usefixtures("fresh_log")


def _state():
    from _log import state

    return state


def test_dry_run_toggles_through_accessors():
    state = _state()
    assert state.is_dry_run() is False
    state.set_dry_run(True)
    assert state.is_dry_run() is True
    state.set_dry_run(False)
    assert state.is_dry_run() is False


def test_run_log_path_defaults_to_empty():
    assert _state().run_log_path() == ""


def test_set_log_paths_updates_path_and_environment(monkeypatch):
    state = _state()
    state.set_log_paths("/tmp/run.log")
    assert state.run_log_path() == "/tmp/run.log"
    for name in ("RUN_LOG", "COMMAND_LOG", "STDOUT_LOG", "STDERR_LOG"):
        assert os.environ[name] == "/tmp/run.log"


def test_group_depth_never_goes_negative():
    state = _state()
    state.pop_group()
    assert state.group_depth() == 0
    state.push_group()
    state.push_group()
    assert state.group_depth() == 2
    state.pop_group()
    assert state.group_depth() == 1


def test_action_depth_never_goes_negative():
    state = _state()
    state.pop_action()
    assert state.action_depth() == 0
    state.push_action()
    assert state.action_depth() == 1
    state.pop_action()
    assert state.action_depth() == 0


def test_progress_stack_is_lifo_and_pop_is_idempotent():
    state = _state()
    assert state.get_active_progress() is None
    first, second = object(), object()
    state.push_progress(first)
    state.push_progress(second)
    assert state.get_active_progress() is second
    state.pop_progress(first)
    assert state.get_active_progress() is second
    state.pop_progress(first)
    state.pop_progress(second)
    assert state.get_active_progress() is None


def test_last_command_accessors():
    state = _state()
    assert state.last_cmd() == ""
    state.set_last_cmd("az group show")
    assert state.last_cmd() == "az group show"


def test_reset_restores_defaults():
    state = _state()
    state.set_dry_run(True)
    state.set_log_paths("/tmp/run.log")
    state.push_group()
    state.push_action()
    state.push_progress(object())
    state.set_last_cmd("az group show")
    state.reset()
    assert state.is_dry_run() is False
    assert state.run_log_path() == ""
    assert state.group_depth() == 0
    assert state.action_depth() == 0
    assert state.get_active_progress() is None
    assert state.last_cmd() == ""
