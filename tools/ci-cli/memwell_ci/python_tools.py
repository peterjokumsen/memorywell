"""Pinned Python tool discovery and local environment setup for ci-cli."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
TOOLCHAIN_RELATIVE = Path(".github/toolchains")
REQUIREMENTS_RELATIVE = Path("tools/ci-cli/requirements-dev.txt")
LOCAL_VENV_RELATIVE = Path("tools/ci-cli/.venv")
TOOLS = ("ruff", "complexipy")
CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


class ToolingError(RuntimeError):
    """Raised when pinned Python lint tools are missing or mismatched."""


def expected_version(root: Path, tool: str) -> str:
    version_path = root / TOOLCHAIN_RELATIVE / f"{tool}-version"
    try:
        version = version_path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise ToolingError(
            f"Missing pinned {tool} version file: {version_path.relative_to(root)}"
        ) from error
    if not version:
        raise ToolingError(f"Empty pinned {tool} version file: {version_path}")
    return version


def local_venv_dir(root: Path) -> Path:
    return root / LOCAL_VENV_RELATIVE


def resolve_tool(root: Path, tool: str) -> str:
    local_binary = local_venv_dir(root) / "bin" / tool
    if local_binary.is_file() and os.access(local_binary, os.X_OK):
        return str(local_binary)
    on_path = shutil.which(tool)
    if on_path:
        return on_path
    expected = expected_version(root, tool)
    raise ToolingError(
        f"Missing required tool '{tool}' (pinned {expected}). "
        "Run 'pnpm exec nx run ci-cli:setup-tools' or see docs/PYTHON_QUALITY.md."
    )


def verify_tool(
    root: Path,
    tool: str,
    runner: CommandRunner = subprocess.run,
) -> str:
    binary = resolve_tool(root, tool)
    expected = expected_version(root, tool)
    try:
        completed = runner(
            [binary, "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        raise ToolingError(f"Could not execute {tool} at {binary}: {error}") from error
    output = (completed.stdout or "") + (completed.stderr or "")
    if completed.returncode != 0 or expected not in output.split():
        actual = output.strip() or "no version output"
        raise ToolingError(
            f"Tool '{tool}' at {binary} does not match pinned {expected}: {actual}. "
            "Run 'pnpm exec nx run ci-cli:setup-tools' to repair the local environment."
        )
    return binary


def _ensure_venv(root: Path, venv: Path, runner: CommandRunner) -> Path:
    python_bin = venv / "bin" / "python"
    if not python_bin.is_file():
        runner([sys.executable, "-m", "venv", str(venv)], check=True, cwd=root)
        if not python_bin.is_file():
            raise ToolingError(f"Virtualenv creation did not produce {python_bin}")
    return python_bin


def install_local_tools(
    root: Path = WORKSPACE_ROOT,
    runner: CommandRunner = subprocess.run,
) -> str:
    root = root.resolve()
    requirements = root / REQUIREMENTS_RELATIVE
    if not requirements.is_file():
        raise ToolingError(f"Missing locked requirements file: {requirements}")
    venv = local_venv_dir(root)
    python_bin = _ensure_venv(root, venv, runner)
    runner(
        [
            str(python_bin),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--require-hashes",
            "--no-deps",
            "--only-binary=:all:",
            "-r",
            str(requirements),
        ],
        check=True,
        cwd=root,
    )
    for tool in TOOLS:
        verify_tool(root, tool, runner=runner)
    return str(venv)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install",), default="install", nargs="?")
    args = parser.parse_args(argv)
    if args.command != "install":
        parser.error("Unsupported command")
    try:
        venv = install_local_tools()
    except (ToolingError, subprocess.CalledProcessError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"Pinned Python lint tools are installed in {venv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
