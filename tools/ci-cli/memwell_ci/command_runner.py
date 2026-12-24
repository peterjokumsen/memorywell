"""Shared bounded subprocess command result and runner helpers."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import time
from pathlib import Path
from typing import Callable


@dataclasses.dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_seconds: float = 0.0


Runner = Callable[[list[str], dict[str, str], int, Path], CommandResult]


def _decode_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def nx_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    env["NX_NO_CLOUD"] = "true"
    return env


def run_process(
    command: list[str],
    env: dict[str, str],
    timeout: int,
    cwd: Path | None = None,
) -> CommandResult:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        return CommandResult(
            returncode=124,
            stdout=_decode_output(error.stdout),
            stderr=_decode_output(error.stderr),
            timed_out=True,
            duration_seconds=time.monotonic() - started,
        )
    except OSError as error:
        return CommandResult(
            returncode=127,
            stderr=str(error),
            duration_seconds=time.monotonic() - started,
        )
    return CommandResult(
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
        duration_seconds=time.monotonic() - started,
    )
