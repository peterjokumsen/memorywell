"""Command logging and execution, including dry-run behavior."""

from __future__ import annotations

import shlex
import subprocess
import sys
import time
from contextlib import contextmanager

from .config import DRY_RUN_DELAY, TRACE_COMMANDS, VERBOSE
from .console import _append_run_log, _log_stderr, error, info, warn
from .state import get_active_progress, is_dry_run, last_cmd, run_log_path, set_last_cmd

_NEXT_STEP_VERBOSE = "Re-run with VERBOSE=1 for full traces, or inspect the run log."
_SUCCEEDED = "Succeeded\n"


def next_step(msg: str) -> None:
    warn(f"Next step: {msg}")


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


def _join_quoted(args) -> str:
    return " ".join(shlex.quote(str(a)) for a in args)


def log_cmd(*args) -> None:
    cmd = _join_quoted(args)
    set_last_cmd(cmd)
    if VERBOSE and TRACE_COMMANDS:
        _log_stderr(f"+ {cmd}")
    _append_run_log("command", f"+ {cmd}")


def _truncate_cmd(cmd: list) -> str:
    text = " ".join(str(c) for c in cmd)
    if len(text) > 70:
        text = text[:67] + "..."
    return f"running: {text}"


def _dry_run_group_stdout(cmd: list, text: str) -> str:
    # Resource group name from --name, when present.
    name = ""
    for i, c in enumerate(cmd):
        if c == "--name" and i + 1 < len(cmd):
            name = cmd[i + 1]
    if "provisioningState" in text:
        return _SUCCEEDED
    if "--query" in cmd and "name" in text:
        return f"{name}\n" if name else "rg-mock\n"
    return _SUCCEEDED


def _dry_run_functionapp_stdout(text: str) -> str:
    if "state" in text:
        return "Running\n"
    if "defaultHostName" in text:
        return "func-mock.azurewebsites.net\n"
    return "Running\n"


def _dry_run_deployment_stdout(text: str) -> str:
    if "registryName" in text or "loginServer" in text:
        return "acrmemwell\tacrmemwell.azurecr.io\n"
    if "outputs" in text:
        # Match expected field count when possible; default 2.
        return "mock\tmock\n"
    if "provisioningState" in text or "properties.provisioningState" in text:
        return _SUCCEEDED
    if "properties.error" in text:
        return "{}\n"
    return _SUCCEEDED


def _dry_run_stdout(cmd: list) -> str:
    # Plausible mock outputs so dry runs exercise more of the flow.
    text = " ".join(str(c) for c in cmd)
    if "which" in cmd:
        return "/usr/bin/func\n"
    if "group" in cmd and "show" in cmd:
        return _dry_run_group_stdout(cmd, text)
    if "functionapp" in cmd and "show" in cmd:
        return _dry_run_functionapp_stdout(text)
    if "deployment" in cmd and "show" in cmd:
        return _dry_run_deployment_stdout(text)
    if "ad" in cmd and "signed-in-user" in cmd:
        return "00000000-0000-0000-0000-000000000000\n"
    return ""


def _mock(cmd: list) -> str:
    """Short-circuit a command for dry-run; returns the mocked stdout."""
    info(f"mocked {cmd}")
    time.sleep(DRY_RUN_DELAY)
    return _dry_run_stdout(cmd)


def _sanitize_kwargs(kwargs):
    return {k: v for k, v in kwargs.items() if k not in ("stdout", "stderr")}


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


def _run_simple(cmd, kwargs):
    if VERBOSE:
        result = subprocess.run(cmd, **kwargs)
        return result.returncode
    result = subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_sanitize_kwargs(kwargs),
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
    if VERBOSE:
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
    if is_dry_run():
        _mock(cmd)
        return 0
    with _progress_desc(cmd):
        try:
            if not run_log_path():
                rc = _run_simple(cmd, kwargs)
                if rc != 0 and not VERBOSE:
                    _log_stderr(f"+ {last_cmd()}")
                return rc
            return _run_capturing(cmd, kwargs)
        except FileNotFoundError as exc:
            _log_stderr(str(exc))
            failure_excerpt(str(exc))
            return 127


def run_hide_stderr(*args, **kwargs) -> int:
    log_cmd(*args)
    cmd = list(args)
    if is_dry_run():
        _mock(cmd)
        return 0
    with _progress_desc(cmd):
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
                if VERBOSE:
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
    if is_dry_run():
        _mock(cmd)
        return 0
    with _progress_desc(cmd):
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
            if VERBOSE:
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
    if is_dry_run():
        return subprocess.CompletedProcess(cmd, 0, stdout=_mock(cmd), stderr="")
    with _progress_desc(cmd):
        result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
        if result.stdout:
            _append_run_log("stdout", result.stdout)
        if result.stderr:
            _append_run_log("stderr", result.stderr)
        if result.returncode != 0 and report_failure:
            failure_excerpt(result.stderr or result.stdout or "")
            next_step(_NEXT_STEP_VERBOSE)
        return result
