"""Logging utilities for the MemoryWell scripts.

Shared presentation layer: Rich-based output on local TTYs, graceful stdlib
fallback when Rich is unavailable, GitHub Actions annotations + markdown in CI.
All human-facing messages go to stderr; stdout is reserved for explicit data.

This package splits into focused modules:

- :mod:`_log.config` - env-derived immutable settings
- :mod:`_log.state` - mutable runtime state, exposed only through accessors
- :mod:`_log.backends` - presentation strategies (Rich, stdlib, GitHub Actions)
- :mod:`_log.sinks` - record destinations (console, run log, step summary)
- :mod:`_log.mocks` - dry-run mock response registry
- :mod:`_log.console` - printers, grouping, run-log append, command-log init
- :mod:`_log.progress_ui` - progress handles and context managers
- :mod:`_log.commands` - command logging/execution and dry-run behavior

This facade re-exports the stable API so existing ``from _log import ...``
imports keep working. Mutable values (dry-run, run-log path) are exposed only
through the accessors from :mod:`_log.state`.
"""

from __future__ import annotations

from .commands import (
    failure_excerpt,
    log_cmd,
    next_step,
    run,
    run_capture,
    run_hide_stderr,
    run_quiet,
)
from .config import (
    _BLUE,
    _BOLD,
    _CYAN,
    _DIM,
    _GREEN,
    _RED,
    _RESET,
    _YELLOW,
    CI,
    COLOR,
    DRY_RUN_DELAY,
    IS_TTY,
)
from .console import (
    _append_run_log,
    action,
    debug,
    endgroup,
    error,
    group,
    info,
    init_command_log,
    log_vars,
    section,
    spinner,
    step,
    success,
    summary,
    warn,
)
from .progress_ui import progress_steps, progress_wait
from .state import get_active_progress, is_dry_run, run_log_path, set_dry_run

__all__ = [
    "CI",
    "COLOR",
    "DRY_RUN_DELAY",
    "IS_TTY",
    # Private color codes kept importable for existing call sites (check.py).
    "_BLUE",
    "_BOLD",
    "_CYAN",
    "_DIM",
    "_GREEN",
    "_RED",
    "_RESET",
    "_YELLOW",
    # Private helper kept importable for existing call sites (_azure.py).
    "_append_run_log",
    "action",
    "debug",
    "endgroup",
    "error",
    "failure_excerpt",
    "get_active_progress",
    "group",
    "info",
    "init_command_log",
    "is_dry_run",
    "log_cmd",
    "log_vars",
    "next_step",
    "progress_steps",
    "progress_wait",
    "run",
    "run_capture",
    "run_hide_stderr",
    "run_log_path",
    "run_quiet",
    "section",
    "set_dry_run",
    "spinner",
    "step",
    "success",
    "summary",
    "warn",
]
