"""Command logging and execution, including dry-run behavior.

The four public runners are thin wrappers around :func:`_exec`, which owns the
shared lifecycle: progress-description updates, output recording and failure
reporting. Each wrapper only chooses *how* the subprocess is invoked.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
import time
from contextlib import contextmanager

from .config import DRY_RUN_DELAY, TRACE_COMMANDS, VERBOSE
from .console import _append_run_log, _log_stderr, error, info, warn
from .mocks import resolve_mock_stdout
from .state import get_active_progress, is_dry_run, last_cmd, run_log_path, set_last_cmd

_NEXT_STEP_VERBOSE = "Re-run with VERBOSE=1 for full traces, or inspect the run log."


def next_step(msg: str) -> None:
    warn(f"Next step: {msg}")


def failure_excerpt(text: str, *, lines: int = 20) -> None:
    if not text:
        return
    excerpt = text.strip().splitlines()[-lines:]
    if not excerpt:
        return
    error(f"Relevant stderr (last {lines} lines):")
    for line in excerpt:
        _log_stderr(f"  {line}")
    _append_run_log("stderr-excerpt", "\n".join(excerpt))


def _join_quoted(args) -> str:
    return " ".join(shlex.quote(str(arg)) for arg in args)


def log_cmd(*args) -> None:
    cmd = _join_quoted(args)
    set_last_cmd(cmd)
    if VERBOSE and TRACE_COMMANDS:
        _log_stderr(f"+ {cmd}")
    _append_run_log("command", f"+ {cmd}")


def _truncate_cmd(cmd: list) -> str:
    text = " ".join(str(part) for part in cmd)
    if len(text) > 70:
        text = text[:67] + "..."
    return f"running: {text}"


@contextmanager
def _progress_desc(cmd: list):
    handle = get_active_progress()
    previous = handle._description if handle is not None else None
    if handle is not None:
        handle.set_description(_truncate_cmd(cmd))
    try:
        yield
    finally:
        if handle is not None and previous is not None:
            handle.set_description(previous)


def _sanitize_kwargs(kwargs):
    return {k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")}


def _mock(cmd: list) -> str:
    """Short-circuit a command for dry-run; returns the mocked stdout."""
    info(f"mocked {cmd}")
    time.sleep(DRY_RUN_DELAY)
    return resolve_mock_stdout(cmd)


def _dry_run_result(cmd: list) -> subprocess.CompletedProcess | None:
    if not is_dry_run():
        return None
    return subprocess.CompletedProcess(cmd, 0, stdout=_mock(cmd), stderr="")


def _invoke_simple(cmd, kwargs) -> subprocess.CompletedProcess:
    if VERBOSE:
        result = subprocess.run(cmd, **kwargs)
    else:
        result = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **_sanitize_kwargs(kwargs),
        )
    return subprocess.CompletedProcess(cmd, result.returncode)


def _invoke_capturing(cmd, kwargs) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **_sanitize_kwargs(kwargs),
    )
    out, err = proc.communicate()
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _invoke_hide_stderr(cmd, kwargs) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        stdout=None,
        stderr=subprocess.PIPE,
        text=True,
        **_sanitize_kwargs(kwargs),
    )
    return subprocess.CompletedProcess(cmd, proc.returncode, "", proc.stderr)


def _invoke_quiet(cmd, kwargs) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, **_sanitize_kwargs(kwargs))
    return subprocess.CompletedProcess(cmd, proc.returncode, proc.stdout, proc.stderr)


def _invoke_capture(cmd, kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def _record_output(result: subprocess.CompletedProcess, *, echo_verbose: bool) -> None:
    if result.stdout:
        _append_run_log("stdout", result.stdout)
    if result.stderr:
        _append_run_log("stderr", result.stderr)
    if echo_verbose and VERBOSE:
        if result.stdout:
            sys.stdout.write(result.stdout)
        if result.stderr:
            sys.stderr.write(result.stderr)


def _exec(
    cmd: list,
    invoke,
    *,
    report_failure: bool = True,
    echo_on_failure: bool = False,
    catch_missing: bool = True,
    excerpt_on_missing: bool = False,
    echo_verbose: bool = True,
) -> subprocess.CompletedProcess:
    """Run one command with the shared progress/log/failure lifecycle."""
    with _progress_desc(cmd):
        try:
            result = invoke(cmd)
        except FileNotFoundError as exc:
            if not catch_missing:
                raise
            _log_stderr(str(exc))
            if excerpt_on_missing:
                failure_excerpt(str(exc))
            return subprocess.CompletedProcess(cmd, 127)

    _record_output(result, echo_verbose=echo_verbose)
    if result.returncode != 0:
        if echo_on_failure and not VERBOSE:
            _log_stderr(f"+ {last_cmd()}")
        if report_failure:
            failure_excerpt(result.stderr or result.stdout or "")
            next_step(_NEXT_STEP_VERBOSE)
    return result


def run(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    mocked = _dry_run_result(cmd)
    if mocked is not None:
        return mocked.returncode
    has_run_log = bool(run_log_path())
    invoke = (
        (lambda c: _invoke_capturing(c, kwargs))
        if has_run_log
        else (lambda c: _invoke_simple(c, kwargs))
    )
    return _exec(
        cmd,
        invoke,
        echo_on_failure=not has_run_log,
        excerpt_on_missing=True,
    ).returncode


def run_hide_stderr(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    mocked = _dry_run_result(cmd)
    if mocked is not None:
        return mocked.returncode
    return _exec(cmd, lambda c: _invoke_hide_stderr(c, kwargs)).returncode


def run_quiet(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    mocked = _dry_run_result(cmd)
    if mocked is not None:
        return mocked.returncode
    return _exec(cmd, lambda c: _invoke_quiet(c, kwargs)).returncode


def run_capture(*args, **kwargs) -> subprocess.CompletedProcess:
    report_failure = kwargs.pop("report_failure", True)
    log_cmd(*args)
    cmd = list(args)
    mocked = _dry_run_result(cmd)
    if mocked is not None:
        return mocked
    return _exec(
        cmd,
        lambda c: _invoke_capture(c, kwargs),
        report_failure=report_failure,
        catch_missing=False,
        echo_verbose=False,
    )
