"""Mutable runtime state for the logging package, exposed through accessors.

This module is the single owner of mutable log state: the dry-run flag, run-log
path, group/action depth, the active progress stack and the last logged command.
Other modules never touch the private globals directly.
"""

from __future__ import annotations

import os

# Combined run log (single file per run).
_RUN_LOG = os.environ.get("RUN_LOG", "")

_GROUP_DEPTH = 0
_ACTION_DEPTH = 0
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


# --- run log path ------------------------------------------------------------
def run_log_path() -> str:
    return _RUN_LOG


def set_log_paths(path: str) -> None:
    """Set the combined run log and mirror it to the legacy env variables."""
    global _RUN_LOG
    _RUN_LOG = path
    os.environ["RUN_LOG"] = path
    os.environ["COMMAND_LOG"] = path
    os.environ["STDOUT_LOG"] = path
    os.environ["STDERR_LOG"] = path


def reset() -> None:
    """Restore import-time defaults; used by tests to isolate state."""
    global _GROUP_DEPTH, _ACTION_DEPTH, _LAST_CMD
    set_dry_run(False)
    set_log_paths("")
    _GROUP_DEPTH = 0
    _ACTION_DEPTH = 0
    _ACTIVE_PROGRESS.clear()
    _LAST_CMD = ""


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


# --- action depth ------------------------------------------------------------
def action_depth() -> int:
    return _ACTION_DEPTH


def push_action() -> None:
    global _ACTION_DEPTH
    _ACTION_DEPTH += 1


def pop_action() -> None:
    global _ACTION_DEPTH
    if _ACTION_DEPTH > 0:
        _ACTION_DEPTH -= 1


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
