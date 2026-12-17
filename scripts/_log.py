"""Logging utilities for the MemoryWell scripts.

Port of scripts/_log.sh plus _log-local.sh / _log-ghactions.sh. Provides the
message printers (step, info, success, warn, error, debug, group, endgroup),
summary(), log_vars(), init_command_log(), and the command runners (run,
run_hide_stderr, run_quiet) used by every entry point.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

try:
    from ._common import ROOT
except ImportError:
    from _common import ROOT

# --- backend selection -------------------------------------------------------
LOG_FORMAT = os.environ.get("LOG_FORMAT")
if not LOG_FORMAT:
    LOG_FORMAT = "github" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
if LOG_FORMAT not in ("local", "github"):
    print(f"Unknown LOG_FORMAT: {LOG_FORMAT} (expected local or github)", file=sys.stderr)
    sys.exit(1)

# ANSI color support for the local backend (disabled under GitHub Actions or
# when stdout/stderr is not a TTY, or when NO_COLOR is set).
_NO_COLOR = os.environ.get("NO_COLOR") is not None
_COLOR = (not _NO_COLOR) and (LOG_FORMAT != "github") and sys.stderr.isatty()

_RESET = "\033[0m" if _COLOR else ""
_BOLD = "\033[1m" if _COLOR else ""
_DIM = "\033[2m" if _COLOR else ""
_RED = "\033[31m" if _COLOR else ""
_GREEN = "\033[32m" if _COLOR else ""
_YELLOW = "\033[33m" if _COLOR else ""
_BLUE = "\033[34m" if _COLOR else ""
_CYAN = "\033[36m" if _COLOR else ""

COMMAND_LOG = os.environ.get("COMMAND_LOG", "")
STDOUT_LOG = os.environ.get("STDOUT_LOG", "")
STDERR_LOG = os.environ.get("STDERR_LOG", "")

_VERBOSE = os.environ.get("VERBOSE", "0") == "1"
_TRACE_COMMANDS = os.environ.get("TRACE_COMMANDS", "1") != "0"
_GROUP_DEPTH = 0


def _log_stdout(msg: str) -> None:
    global _GROUP_DEPTH
    if (not _is_github()) and _GROUP_DEPTH > 0:
        msg = ("  " * _GROUP_DEPTH) + msg
    if STDOUT_LOG:
        Path(STDOUT_LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(STDOUT_LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    print(msg)


def _log_stderr(msg: str) -> None:
    global _GROUP_DEPTH
    if (not _is_github()) and _GROUP_DEPTH > 0:
        msg = ("  " * _GROUP_DEPTH) + msg
    if STDERR_LOG:
        Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(STDERR_LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    print(msg, file=sys.stderr)


def _is_github() -> bool:
    return LOG_FORMAT == "github"


def step(msg: str) -> None:
    if _is_github():
        print(f"##[group]{msg}", file=sys.stderr)
        if STDERR_LOG:
            Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
            with open(STDERR_LOG, "a", encoding="utf-8") as f:
                f.write(f"##[group]{msg}\n")
    else:
        _log_stderr(f"{_CYAN}{_BOLD}==>{_RESET} {msg}")


def info(msg: str) -> None:
    if _is_github():
        # annotation-style notice kept off stdout
        _log_stderr(msg)
    else:
        _log_stdout(msg)


def success(msg: str) -> None:
    if _is_github():
        print(f"::notice::{msg}", file=sys.stderr)
        if STDERR_LOG:
            Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
            with open(STDERR_LOG, "a", encoding="utf-8") as f:
                f.write(f"::notice::{msg}\n")
    else:
        _log_stdout(f"{_GREEN}{_BOLD}OK:{_RESET} {msg}")


def warn(msg: str) -> None:
    if _is_github():
        print(f"::warning::{msg}", file=sys.stderr)
    else:
        _log_stderr(f"{_YELLOW}{_BOLD}WARN:{_RESET} {msg}")
    if STDERR_LOG:
        Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(STDERR_LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")


def error(msg: str) -> None:
    if _is_github():
        print(f"::error::{msg}", file=sys.stderr)
    else:
        _log_stderr(f"{_RED}{_BOLD}ERROR:{_RESET} {msg}")
    if STDERR_LOG:
        Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(STDERR_LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")


def debug(msg: str) -> None:
    if _is_github():
        print(f"::debug::{msg}", file=sys.stderr)
    else:
        _log_stderr(f"{_DIM}DEBUG:{_RESET} {msg}")


def group(msg: str) -> None:
    global _GROUP_DEPTH
    if _is_github():
        print(f"##[group]{msg}", file=sys.stderr)
        if STDERR_LOG:
            Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
            with open(STDERR_LOG, "a", encoding="utf-8") as f:
                f.write(f"##[group]{msg}\n")
    else:
        _log_stdout(f"--- {msg} ---")
        _GROUP_DEPTH += 1


def endgroup() -> None:
    global _GROUP_DEPTH
    if _is_github():
        print("::endgroup::", file=sys.stderr)
        if STDERR_LOG:
            Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
            with open(STDERR_LOG, "a", encoding="utf-8") as f:
                f.write("::endgroup::\n")
    else:
        if _GROUP_DEPTH > 0:
            _GROUP_DEPTH -= 1
        _log_stdout("---")


def summary(msg: str) -> None:
    gh = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh:
        Path(gh).parent.mkdir(parents=True, exist_ok=True)
        with open(gh, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    _log_stderr(msg)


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


def init_command_log(name: str) -> None:
    global COMMAND_LOG, STDOUT_LOG, STDERR_LOG
    date_dir = datetime.now(UTC).strftime("%Y%m%d")
    stamp = datetime.now(UTC).strftime("%H%M%S")
    log_dir = ROOT / "logs" / date_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    COMMAND_LOG = str(log_dir / f"{stamp}-{name}_commands.log")
    STDOUT_LOG = str(log_dir / f"{stamp}-{name}_stdout.log")
    STDERR_LOG = str(log_dir / f"{stamp}-{name}_stderr.log")
    os.environ["COMMAND_LOG"] = COMMAND_LOG
    os.environ["STDOUT_LOG"] = STDOUT_LOG
    os.environ["STDERR_LOG"] = STDERR_LOG
    if os.environ.get("VERBOSE", "0") == "1":
        info(f"Logs: {COMMAND_LOG} | {STDOUT_LOG} | {STDERR_LOG}")


def _join_quoted(args) -> str:
    import shlex

    return " ".join(shlex.quote(str(a)) for a in args)


_LAST_CMD = ""


def log_cmd(*args) -> None:
    global _LAST_CMD
    cmd = _join_quoted(args)
    _LAST_CMD = cmd
    if _VERBOSE and _TRACE_COMMANDS:
        _log_stderr(f"+ {cmd}")
    if COMMAND_LOG:
        Path(COMMAND_LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(COMMAND_LOG, "a", encoding="utf-8") as f:
            f.write(f"+ {cmd}\n")


def run(*args, **kwargs) -> int:
    """Run a command, logging like bash run(). Returns exit code."""
    log_cmd(*args)
    cmd = list(args)
    try:
        if not (STDOUT_LOG or STDERR_LOG):
            if _VERBOSE:
                result = subprocess.run(cmd, **kwargs)
                rc = result.returncode
            else:
                result = subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    **{k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")},
                )
                rc = result.returncode
        else:
            # capture stdout/stderr to logs while keeping console behaviour
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                **{k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")},
            )
            out, err = proc.communicate()
            rc = proc.returncode
            if STDOUT_LOG and out:
                Path(STDOUT_LOG).parent.mkdir(parents=True, exist_ok=True)
                with open(STDOUT_LOG, "a", encoding="utf-8") as f:
                    f.write(out)
                if _VERBOSE:
                    sys.stdout.write(out)
            if STDERR_LOG and err:
                Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
                with open(STDERR_LOG, "a", encoding="utf-8") as f:
                    f.write(err)
                if _VERBOSE:
                    sys.stderr.write(err)
        if rc != 0 and not _VERBOSE:
            _log_stderr(f"+ {_LAST_CMD}")
        return rc
    except FileNotFoundError as exc:
        _log_stderr(str(exc))
        return 127


def run_hide_stderr(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    try:
        if STDERR_LOG:
            proc = subprocess.run(
                cmd,
                stdout=None,
                stderr=subprocess.PIPE,
                text=True,
                **{k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")},
            )
            if STDERR_LOG and proc.stderr:
                Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
                with open(STDERR_LOG, "a", encoding="utf-8") as f:
                    f.write(proc.stderr)
            return proc.returncode
        else:
            proc = subprocess.run(
                cmd,
                stdout=None,
                stderr=subprocess.DEVNULL,
                **{k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")},
            )
            return proc.returncode
    except FileNotFoundError as exc:
        _log_stderr(str(exc))
        return 127


def run_quiet(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    try:
        if STDOUT_LOG:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                **{k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")},
            )
            if STDOUT_LOG and proc.stdout:
                Path(STDOUT_LOG).parent.mkdir(parents=True, exist_ok=True)
                with open(STDOUT_LOG, "a", encoding="utf-8") as f:
                    f.write(proc.stdout)
            if STDERR_LOG and proc.stderr:
                Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
                with open(STDERR_LOG, "a", encoding="utf-8") as f:
                    f.write(proc.stderr)
            return proc.returncode
        else:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **{k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")},
            )
            return proc.returncode
    except FileNotFoundError as exc:
        _log_stderr(str(exc))
        return 127


def run_capture(*args, **kwargs) -> subprocess.CompletedProcess:
    """Run a command capturing stdout/stderr (for $(...) use). Returns CompletedProcess."""
    log_cmd(*args)
    cmd = list(args)
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if STDOUT_LOG and result.stdout:
        Path(STDOUT_LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(STDOUT_LOG, "a", encoding="utf-8") as f:
            f.write(result.stdout)
    if STDERR_LOG and result.stderr:
        Path(STDERR_LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(STDERR_LOG, "a", encoding="utf-8") as f:
            f.write(result.stderr)
    if result.returncode != 0 and not _VERBOSE:
        _log_stderr(f"+ {_LAST_CMD}")
    return result
