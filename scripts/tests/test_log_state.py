"""Focused tests for the _log.state accessors."""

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


def test_log_paths_default_to_empty():
    state = _state()
    assert state.run_log_path() == ""
    assert state.log_paths() == {
        "run_log": "",
        "command_log": "",
        "stdout_log": "",
        "stderr_log": "",
    }


def test_set_log_paths_updates_every_path():
    state = _state()
    state.set_log_paths("/tmp/run.log")
    assert state.run_log_path() == "/tmp/run.log"
    assert set(state.log_paths().values()) == {"/tmp/run.log"}


def test_group_depth_never_goes_negative():
    state = _state()
    state.pop_group()
    assert state.group_depth() == 0
    state.push_group()
    state.push_group()
    assert state.group_depth() == 2
    state.pop_group()
    assert state.group_depth() == 1


def test_action_depth_and_flags():
    state = _state()
    state.push_action()
    state.set_action_detail_started(True)
    state.set_action_is_group(True)
    assert state.action_depth() == 1
    assert state.action_detail_started() is True
    assert state.action_is_group() is True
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
