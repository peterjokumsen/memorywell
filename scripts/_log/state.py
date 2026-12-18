"""Mutable runtime state for the logging package, exposed through accessors.

This module is the single owner of mutable log state: the dry-run flag, run-log
paths, group/action depth and flags, the active progress stack and the last
logged command. Other modules never touch the private globals directly.
"""

from __future__ import annotations

import os

# Combined run log (single file per run).
_RUN_LOG = os.environ.get("RUN_LOG", "")
_COMMAND_LOG = _RUN_LOG
_STDOUT_LOG = _RUN_LOG
_STDERR_LOG = _RUN_LOG

_GROUP_DEPTH = 0
_ACTION_DEPTH = 0
_ACTION_DETAIL_STARTED = False
_ACTION_IS_GROUP = False
_ACTIVE_PROGRESS: list = []
_LAST_CMD = ""

# Dry-run is enabled only via the explicit --dry-run flag (set at runtime by
# callers), never implicitly from the environment, to avoid accidental mock runs.
_DRY_RUN = False


# --- dry run -----------------------------------------------------------------
def is_dry_run() -> bool:
    return _DRY_RUN


def set_dry_run(value: bool) -> None:
    global _DRY_RUN
    _DRY_RUN = bool(value)


# --- run log paths -----------------------------------------------------------
def run_log_path() -> str:
    return _RUN_LOG


def log_paths() -> dict[str, str]:
    return {
        "run_log": _RUN_LOG,
        "command_log": _COMMAND_LOG,
        "stdout_log": _STDOUT_LOG,
        "stderr_log": _STDERR_LOG,
    }


def set_log_paths(path: str) -> None:
    global _RUN_LOG, _COMMAND_LOG, _STDOUT_LOG, _STDERR_LOG
    _RUN_LOG = _COMMAND_LOG = _STDOUT_LOG = _STDERR_LOG = path


# --- group depth -------------------------------------------------------------
def group_depth() -> int:
    return _GROUP_DEPTH


def push_group() -> None:
    global _GROUP_DEPTH
    _GROUP_DEPTH += 1


def pop_group() -> None:
    global _GROUP_DEPTH
    if _GROUP_DEPTH > 0:
        _GROUP_DEPTH -= 1


# --- action depth and flags --------------------------------------------------
def action_depth() -> int:
    return _ACTION_DEPTH


def push_action() -> None:
    global _ACTION_DEPTH
    _ACTION_DEPTH += 1


def pop_action() -> None:
    global _ACTION_DEPTH
    if _ACTION_DEPTH > 0:
        _ACTION_DEPTH -= 1


def action_detail_started() -> bool:
    return _ACTION_DETAIL_STARTED


def set_action_detail_started(value: bool) -> None:
    global _ACTION_DETAIL_STARTED
    _ACTION_DETAIL_STARTED = value


def action_is_group() -> bool:
    return _ACTION_IS_GROUP


def set_action_is_group(value: bool) -> None:
    global _ACTION_IS_GROUP
    _ACTION_IS_GROUP = value


# --- active progress stack ---------------------------------------------------
def push_progress(handle) -> None:
    _ACTIVE_PROGRESS.append(handle)


def pop_progress(handle) -> None:
    try:
        _ACTIVE_PROGRESS.remove(handle)
    except ValueError:
        pass


def get_active_progress():
    return _ACTIVE_PROGRESS[-1] if _ACTIVE_PROGRESS else None


# --- last command ------------------------------------------------------------
def last_cmd() -> str:
    return _LAST_CMD


def set_last_cmd(cmd: str) -> None:
    global _LAST_CMD
    _LAST_CMD = cmd
