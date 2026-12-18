"""Console printers, grouping, run-log append and command-log initialization."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

try:  # Imported as part of the ``scripts`` namespace package.
    from .._common import ROOT
except ImportError:  # Imported with ``scripts/`` on sys.path.
    from _common import ROOT

from . import config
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
    LOG_FORMAT,
    UNICODE,
    VERBOSE,
    is_github,
)
from .state import (
    action_depth,
    group_depth,
    pop_action,
    pop_group,
    push_action,
    push_group,
    run_log_path,
    set_log_paths,
)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _status_marker(kind: str) -> str:
    if UNICODE:
        markers = {
            "step": "▶",
            "success": "✓",
            "warn": "⚠",
            "error": "✗",
            "info": "ℹ",
            "debug": "·",
        }
        return markers.get(kind, "•")
    markers = {
        "step": "==>",
        "success": "OK:",
        "warn": "WARN:",
        "error": "ERROR:",
        "info": "INFO:",
        "debug": "DEBUG:",
    }
    return markers.get(kind, "-")


def _action_indent() -> str:
    return "  " * action_depth()


def _ensure_parent(path: str) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)


def _append_run_log(section: str, data: str) -> None:
    path = run_log_path()
    if not path or not data:
        return
    _ensure_parent(path)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"\n[{_now()}] --- {section} ---\n")
        if not data.endswith("\n"):
            data = data + "\n"
        f.write(data)


def init_command_log(name: str) -> None:
    # Reuse an already-initialized run log so a whole invocation (e.g. provision all)
    # shares a single log file instead of scattering per-subcommand.
    if run_log_path() and Path(run_log_path()).is_file():
        _append_run_log("section", f"=== {name} ===")
        return
    date_dir = datetime.now(UTC).strftime("%Y%m%d")
    stamp = datetime.now(UTC).strftime("%H%M%S")
    log_dir = ROOT / "logs" / date_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    path = str(log_dir / f"{stamp}-{name}.log")
    set_log_paths(path)
    _ensure_parent(path)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"=== MemoryWell run log: {name} ===\n")
        f.write(f"started: {_now()}\n")
        f.write(f"LOG_FORMAT: {LOG_FORMAT}\n")
        f.write(f"CI: {CI}\n")
        f.write(f"VERBOSE: {VERBOSE}\n")
    if VERBOSE:
        info(f"Logs: {path}")


def _write_console(msg: str, *, stream=None) -> None:
    if stream is None:
        stream = sys.stderr
    if (
        config.RICH_AVAILABLE
        and config.RICH_CONSOLE is not None
        and not CI
        and config.IS_TTY
        and config.COLOR
    ):
        try:
            config.RICH_CONSOLE.print(msg)
            return
        except Exception:
            pass
    print(msg, file=stream)


def _log_stderr(msg: str) -> None:
    depth = group_depth()
    if (not CI) and depth > 0:
        msg = ("  " * depth) + msg
    _write_console(msg, stream=sys.stderr)


def step(msg: str) -> None:
    if is_github():
        line = f"##[group]{msg}"
        print(line, file=sys.stderr)
        _append_run_log("step", line)
    else:
        marker = _status_marker("step")
        if action_depth() > 0:
            _log_stderr(f"{_action_indent()}{_DIM}│{_RESET} {_CYAN}{_BOLD}{marker}{_RESET} {msg}")
        else:
            _log_stderr(f"{_CYAN}{_BOLD}{marker}{_RESET} {msg}")
        _append_run_log("step", f"{marker} {msg}")


def info(msg: str) -> None:
    if is_github():
        print(msg, file=sys.stderr)
        _append_run_log("info", msg)
        return
    if action_depth() > 0:
        _log_stderr(f"{_action_indent()}{_DIM}│{_RESET} {msg}")
        _append_run_log("info", msg)
        return
    marker = _status_marker("info")
    if UNICODE:
        _log_stderr(f"{_BLUE}{marker}{_RESET} {msg}")
    else:
        _log_stderr(msg)
    _append_run_log("info", msg)


def success(msg: str) -> None:
    if is_github():
        line = f"::notice::{msg}"
        print(line, file=sys.stderr)
        _append_run_log("success", line)
    else:
        marker = _status_marker("success")
        if action_depth() > 0:
            _log_stderr(f"{_action_indent()}{_DIM}│{_RESET} {_GREEN}{_BOLD}{marker}{_RESET} {msg}")
        else:
            _log_stderr(f"{_GREEN}{_BOLD}{marker}{_RESET} {msg}")
        _append_run_log("success", f"{marker} {msg}")


def warn(msg: str) -> None:
    if is_github():
        line = f"::warning::{msg}"
        print(line, file=sys.stderr)
        _append_run_log("warn", msg)
        return
    if action_depth() > 0:
        _log_stderr(f"{_action_indent()}{_YELLOW}│{_RESET} {msg}")
        _append_run_log("warn", msg)
        return
    marker = _status_marker("warn")
    _log_stderr(f"{_YELLOW}{_BOLD}{marker}{_RESET} {msg}")
    _append_run_log("warn", msg)


def error(msg: str) -> None:
    if is_github():
        line = f"::error::{msg}"
        print(line, file=sys.stderr)
    else:
        marker = _status_marker("error")
        if action_depth() > 0:
            _log_stderr(f"{_action_indent()}{_DIM}│{_RESET} {_RED}{_BOLD}{marker}{_RESET} {msg}")
        else:
            _log_stderr(f"{_RED}{_BOLD}{marker}{_RESET} {msg}")
    _append_run_log("error", msg)


def debug(msg: str) -> None:
    if is_github():
        line = f"::debug::{msg}"
        print(line, file=sys.stderr)
        if VERBOSE:
            _append_run_log("debug", msg)
        return
    if action_depth() > 0:
        _log_stderr(f"{_action_indent()}{_DIM}│{_RESET} {msg}")
        if VERBOSE:
            _append_run_log("debug", msg)
        return
    marker = _status_marker("debug")
    _log_stderr(f"{_DIM}{marker}{_RESET} {msg}")
    if VERBOSE:
        _append_run_log("debug", msg)


def group(msg: str) -> None:
    if is_github():
        line = f"##[group]{msg}"
        print(line, file=sys.stderr)
        _append_run_log("group", line)
    else:
        _log_stderr(f"--- {msg} ---")
        push_group()
        _append_run_log("group", msg)


def endgroup() -> None:
    if is_github():
        print("::endgroup::", file=sys.stderr)
        _append_run_log("endgroup", "")
    else:
        pop_group()
        _log_stderr("---")
        _append_run_log("endgroup", "")


def summary(msg: str) -> None:
    gh = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh:
        Path(gh).parent.mkdir(parents=True, exist_ok=True)
        with open(gh, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    _log_stderr(msg)
    _append_run_log("summary", msg)


def log_vars(*pairs: str) -> None:
    width = 0
    for kvp in pairs:
        key = kvp.split("=", 1)[0] + ":"
        if len(key) > width:
            width = len(key)
    indent = f"{_action_indent()}  "
    for kvp in pairs:
        key, _, val = kvp.partition("=")
        line = f"{indent}{key + ':':<{width}} {val}"
        info(line)


@contextmanager
def spinner(msg: str):
    use_rich = (
        config.RICH_AVAILABLE
        and config.RICH_CONSOLE is not None
        and not CI
        and config.IS_TTY
        and config.COLOR
    )
    status = None
    if use_rich:
        try:
            status = config.RICH_CONSOLE.status(msg, spinner="dots")
        except Exception:
            status = None
    if status is not None:
        with status:
            yield
        return
    info(msg)
    yield


@contextmanager
def action(msg: str, group: bool = True):
    """Show a loading line that resolves to a result icon on completion."""
    # ``group`` is kept for call-site compatibility; grouping is the caller's job.
    del group
    header_indent = _action_indent()
    push_action()
    header = f"{header_indent}{_DIM}▼{_RESET} {msg}"
    try:
        _log_stderr(header)
        yield
    except BaseException:
        _log_stderr(f"{_action_indent()}{_RED}{_BOLD}{_status_marker('error')}{_RESET} {msg}")
        _append_run_log("error", f"{_status_marker('error')} {msg}")
        raise
    finally:
        pop_action()
