"""Logging utilities for the MemoryWell scripts.

Shared presentation layer: Rich-based output on local TTYs, graceful stdlib
fallback when Rich is unavailable, GitHub Actions annotations + markdown in CI.
All human-facing messages go to stderr; stdout is reserved for explicit data.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

try:
    from ._common import ROOT
except ImportError:
    from _common import ROOT

# --- Rich availability -------------------------------------------------------
try:
    import rich  # noqa: F401
    from rich.console import Console

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover
    rich = None  # type: ignore
    Console = None  # type: ignore
    RICH_AVAILABLE = False

# --- backend selection -------------------------------------------------------
LOG_FORMAT = os.environ.get("LOG_FORMAT")
if not LOG_FORMAT:
    LOG_FORMAT = "github" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
if LOG_FORMAT not in ("local", "github"):
    print(f"Unknown LOG_FORMAT: {LOG_FORMAT} (expected local or github)", file=sys.stderr)
    sys.exit(1)

CI = LOG_FORMAT == "github" or os.environ.get("GITHUB_ACTIONS") == "true"
NO_COLOR = os.environ.get("NO_COLOR") is not None
IS_TTY = bool(getattr(sys.stderr, "isatty", lambda: False)())
COLOR = (not NO_COLOR) and (not CI) and IS_TTY


def _unicode_ok() -> bool:
    if not IS_TTY:
        return False
    enc = getattr(sys.stderr, "encoding", None) or "utf-8"
    try:
        "✓⚠✗ℹ▶".encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


UNICODE = _unicode_ok()

_VERBOSE = os.environ.get("VERBOSE", "0") == "1"
_TRACE_COMMANDS = os.environ.get("TRACE_COMMANDS", "1") != "0"
_GROUP_DEPTH = 0
_ACTION_DEPTH = 0
_ACTION_DETAIL_STARTED = False

_RESET = "\033[0m" if COLOR else ""
_BOLD = "\033[1m" if COLOR else ""
_DIM = "\033[2m" if COLOR else ""
_RED = "\033[31m" if COLOR else ""
_GREEN = "\033[32m" if COLOR else ""
_YELLOW = "\033[33m" if COLOR else ""
_BLUE = "\033[34m" if COLOR else ""
_CYAN = "\033[36m" if COLOR else ""

# Combined run log (single file per run).
RUN_LOG = os.environ.get("RUN_LOG", "")
COMMAND_LOG = RUN_LOG
STDOUT_LOG = RUN_LOG
STDERR_LOG = RUN_LOG

_RICH_CONSOLE = None
if RICH_AVAILABLE:
    try:
        _RICH_CONSOLE = Console(
            stderr=True,
            color_system="standard" if COLOR else None,
            force_terminal=IS_TTY and COLOR,
            no_color=NO_COLOR or CI or not IS_TTY,
            highlight=False,
        )
    except Exception:  # pragma: no cover
        _RICH_CONSOLE = None
        RICH_AVAILABLE = False


def _is_github() -> bool:
    return LOG_FORMAT == "github"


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


def _loading_marker() -> str:
    if UNICODE:
        return "⠋"
    return "..."


class _Action:
    def __init__(self) -> None:
        self.failed = False

    def fail(self) -> None:
        self.failed = True

    def succeed(self) -> None:
        self.failed = False


def _ensure_parent(path: str) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)


def _append_run_log(section: str, data: str) -> None:
    global RUN_LOG
    if not RUN_LOG or not data:
        return
    _ensure_parent(RUN_LOG)
    with open(RUN_LOG, "a", encoding="utf-8") as f:
        f.write(f"\n[{_now()}] --- {section} ---\n")
        if not data.endswith("\n"):
            data = data + "\n"
        f.write(data)


def init_command_log(name: str) -> None:
    global RUN_LOG, COMMAND_LOG, STDOUT_LOG, STDERR_LOG
    date_dir = datetime.now(UTC).strftime("%Y%m%d")
    stamp = datetime.now(UTC).strftime("%H%M%S")
    log_dir = ROOT / "logs" / date_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    RUN_LOG = str(log_dir / f"{stamp}-{name}.log")
    COMMAND_LOG = RUN_LOG
    STDOUT_LOG = RUN_LOG
    STDERR_LOG = RUN_LOG
    os.environ["RUN_LOG"] = RUN_LOG
    os.environ["COMMAND_LOG"] = RUN_LOG
    os.environ["STDOUT_LOG"] = RUN_LOG
    os.environ["STDERR_LOG"] = RUN_LOG
    _ensure_parent(RUN_LOG)
    with open(RUN_LOG, "a", encoding="utf-8") as f:
        f.write(f"=== MemoryWell run log: {name} ===\n")
        f.write(f"started: {_now()}\n")
        f.write(f"LOG_FORMAT: {LOG_FORMAT}\n")
        f.write(f"CI: {CI}\n")
        f.write(f"VERBOSE: {_VERBOSE}\n")
    if _VERBOSE:
        info(f"Logs: {RUN_LOG}")


def run_log_path() -> str:
    return RUN_LOG


def _write_console(msg: str, *, stream=None) -> None:
    if stream is None:
        stream = sys.stderr
    if RICH_AVAILABLE and _RICH_CONSOLE is not None and not CI and IS_TTY and COLOR:
        try:
            _RICH_CONSOLE.print(msg)
            return
        except Exception:
            pass
    print(msg, file=stream)


def _log_stderr(msg: str) -> None:
    global _GROUP_DEPTH
    if (not CI) and _GROUP_DEPTH > 0:
        msg = ("  " * _GROUP_DEPTH) + msg
    _write_console(msg, stream=sys.stderr)


def step(msg: str) -> None:
    if _is_github():
        line = f"##[group]{msg}"
        print(line, file=sys.stderr)
        _append_run_log("step", line)
    else:
        marker = _status_marker("step")
        _log_stderr(f"{_CYAN}{_BOLD}{marker}{_RESET} {msg}")
        _append_run_log("step", f"{marker} {msg}")


def info(msg: str) -> None:
    global _ACTION_DETAIL_STARTED
    if _is_github():
        print(msg, file=sys.stderr)
        _append_run_log("info", msg)
        return
    if _ACTION_DEPTH > 0:
        if not _ACTION_DETAIL_STARTED:
            _ACTION_DETAIL_STARTED = True
            _log_stderr(f"  {_DIM}▼{_RESET} {msg}")
        else:
            _log_stderr(f"  {_DIM}│{_RESET} {msg}")
        _append_run_log("info", msg)
        return
    marker = _status_marker("info")
    if UNICODE:
        _log_stderr(f"{_BLUE}{marker}{_RESET} {msg}")
    else:
        _log_stderr(msg)
    _append_run_log("info", msg)


def success(msg: str) -> None:
    if _is_github():
        line = f"::notice::{msg}"
        print(line, file=sys.stderr)
        _append_run_log("success", line)
    else:
        marker = _status_marker("success")
        _log_stderr(f"{_GREEN}{_BOLD}{marker}{_RESET} {msg}")
        _append_run_log("success", f"{marker} {msg}")


def warn(msg: str) -> None:
    global _ACTION_DETAIL_STARTED
    if _is_github():
        line = f"::warning::{msg}"
        print(line, file=sys.stderr)
        _append_run_log("warn", msg)
        return
    if _ACTION_DEPTH > 0:
        if not _ACTION_DETAIL_STARTED:
            _ACTION_DETAIL_STARTED = True
            _log_stderr(f"  {_YELLOW}{_BOLD}▼{_RESET} {msg}")
        else:
            _log_stderr(f"  {_YELLOW}│{_RESET} {msg}")
        _append_run_log("warn", msg)
        return
    marker = _status_marker("warn")
    _log_stderr(f"{_YELLOW}{_BOLD}{marker}{_RESET} {msg}")
    _append_run_log("warn", msg)


def error(msg: str) -> None:
    if _is_github():
        line = f"::error::{msg}"
        print(line, file=sys.stderr)
    else:
        marker = _status_marker("error")
        _log_stderr(f"{_RED}{_BOLD}{marker}{_RESET} {msg}")
    _append_run_log("error", msg)


def debug(msg: str) -> None:
    global _ACTION_DETAIL_STARTED
    if _is_github():
        line = f"::debug::{msg}"
        print(line, file=sys.stderr)
        if _VERBOSE:
            _append_run_log("debug", msg)
        return
    if _ACTION_DEPTH > 0:
        if not _ACTION_DETAIL_STARTED:
            _ACTION_DETAIL_STARTED = True
            _log_stderr(f"  {_DIM}▼{_RESET} {msg}")
        else:
            _log_stderr(f"  {_DIM}│{_RESET} {msg}")
        if _VERBOSE:
            _append_run_log("debug", msg)
        return
    marker = _status_marker("debug")
    _log_stderr(f"{_DIM}{marker}{_RESET} {msg}")
    if _VERBOSE:
        _append_run_log("debug", msg)


def group(msg: str) -> None:
    global _GROUP_DEPTH
    if _is_github():
        line = f"##[group]{msg}"
        print(line, file=sys.stderr)
        _append_run_log("group", line)
    else:
        _log_stderr(f"--- {msg} ---")
        _GROUP_DEPTH += 1
        _append_run_log("group", msg)


def endgroup() -> None:
    global _GROUP_DEPTH
    if _is_github():
        print("::endgroup::", file=sys.stderr)
        _append_run_log("endgroup", "")
    else:
        if _GROUP_DEPTH > 0:
            _GROUP_DEPTH -= 1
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
    for kvp in pairs:
        key, _, val = kvp.partition("=")
        line = f"  {key + ':':<{width}} {val}"
        info(line)


def progress(msg: str) -> None:
    info(msg)


@contextmanager
def spinner(msg: str):
    if RICH_AVAILABLE and _RICH_CONSOLE is not None and not CI and IS_TTY and COLOR:
        try:
            with _RICH_CONSOLE.status(msg, spinner="dots"):
                yield
            return
        except Exception:
            pass
    info(msg)
    yield


@contextmanager
def action(msg: str):
    """Show a loading line that resolves to a result icon on completion."""
    global _ACTION_DEPTH, _ACTION_DETAIL_STARTED
    prev_detail = _ACTION_DETAIL_STARTED
    _ACTION_DEPTH += 1
    _ACTION_DETAIL_STARTED = False
    act = _Action()
    tty = bool(RICH_AVAILABLE and _RICH_CONSOLE is not None and not CI and IS_TTY and COLOR)
    loading_line = f"{_loading_marker()} {_status_marker('step')} {msg}"
    try:
        if tty:
            try:
                with _RICH_CONSOLE.status(f"▶ {msg}", spinner="dots"):
                    yield act
            except BaseException:
                act.failed = True
                raise
        else:
            _log_stderr(loading_line)
            yield act
    except BaseException:
        if tty:
            _log_stderr(f"{_RED}{_BOLD}{_status_marker('error')}{_RESET} {msg}")
        else:
            _log_stderr(f"{_RED}{_BOLD}{_status_marker('error')}{_RESET} {msg}")
        _append_run_log("error", f"{_status_marker('error')} {msg}")
        raise
    finally:
        _ACTION_DEPTH -= 1
        _ACTION_DETAIL_STARTED = prev_detail


def failure_excerpt(text: str, *, lines: int = 20) -> None:
    if not text:
        return
    excerpt = text.strip().splitlines()[-lines:]
    if not excerpt:
        return
    error(f"Relevant stderr (last {lines} lines):")
    for ln in excerpt:
        _log_stderr(f"  {ln}")
    _append_run_log("stderr-excerpt", "\n".join(excerpt))


def next_step(msg: str) -> None:
    warn(f"Next step: {msg}")


_NEXT_STEP_VERBOSE = "Re-run with VERBOSE=1 for full traces, or inspect the run log."


def _join_quoted(args) -> str:
    return " ".join(shlex.quote(str(a)) for a in args)


_LAST_CMD = ""


def log_cmd(*args) -> None:
    global _LAST_CMD
    cmd = _join_quoted(args)
    _LAST_CMD = cmd
    if _VERBOSE and _TRACE_COMMANDS:
        _log_stderr(f"+ {cmd}")
    _append_run_log("command", f"+ {cmd}")


def _sanitize_kwargs(kwargs):
    return {k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")}


def _run_simple(cmd, kwargs):
    if _VERBOSE:
        result = subprocess.run(cmd, **kwargs)
        return result.returncode
    result = subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **{k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")},
    )
    return result.returncode


def _run_capturing(cmd, kwargs):
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **_sanitize_kwargs(kwargs),
    )
    out, err = proc.communicate()
    rc = proc.returncode
    _append_run_log("stdout", out)
    _append_run_log("stderr", err)
    if _VERBOSE:
        if out:
            sys.stdout.write(out)
        if err:
            sys.stderr.write(err)
    if rc != 0:
        failure_excerpt(err or out)
        next_step(_NEXT_STEP_VERBOSE)
    return rc


def run(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    try:
        if not RUN_LOG:
            rc = _run_simple(cmd, kwargs)
            if rc != 0 and not _VERBOSE:
                _log_stderr(f"+ {_LAST_CMD}")
            return rc
        rc = _run_capturing(cmd, kwargs)
        return rc
    except FileNotFoundError as exc:
        _log_stderr(str(exc))
        failure_excerpt(str(exc))
        return 127


def run_hide_stderr(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    try:
        proc = subprocess.run(
            cmd,
            stdout=None,
            stderr=subprocess.PIPE,
            text=True,
            **_sanitize_kwargs(kwargs),
        )
        if proc.stderr:
            _append_run_log("stderr", proc.stderr)
            if _VERBOSE:
                sys.stderr.write(proc.stderr)
        if proc.returncode != 0:
            failure_excerpt(proc.stderr or "")
            next_step(_NEXT_STEP_VERBOSE)
        return proc.returncode
    except FileNotFoundError as exc:
        _log_stderr(str(exc))
        return 127


def run_quiet(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            **_sanitize_kwargs(kwargs),
        )
        if proc.stdout:
            _append_run_log("stdout", proc.stdout)
        if proc.stderr:
            _append_run_log("stderr", proc.stderr)
        if _VERBOSE:
            if proc.stdout:
                sys.stdout.write(proc.stdout)
            if proc.stderr:
                sys.stderr.write(proc.stderr)
        if proc.returncode != 0:
            failure_excerpt(proc.stderr or proc.stdout or "")
            next_step(_NEXT_STEP_VERBOSE)
        return proc.returncode
    except FileNotFoundError as exc:
        _log_stderr(str(exc))
        return 127


def run_capture(*args, **kwargs) -> subprocess.CompletedProcess:
    report_failure = kwargs.pop("report_failure", True)
    log_cmd(*args)
    cmd = list(args)
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if result.stdout:
        _append_run_log("stdout", result.stdout)
    if result.stderr:
        _append_run_log("stderr", result.stderr)
    if result.returncode != 0 and report_failure:
        failure_excerpt(result.stderr or result.stdout or "")
        next_step(_NEXT_STEP_VERBOSE)
    return result
