"""Run test-only Nx targets that are not covered by ``test:coverage``.

Nx owns project and affected selection through ``nx show projects
--with-target``; this helper only computes the set difference between the
``test`` and ``test:coverage`` target selections and runs ``test`` for projects
that would otherwise have no test task in the unified validation graph.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from .command_runner import CommandResult, Runner, nx_env, run_process
from .validation import sanitize_text

DEFAULT_TIMEOUT = 300
MAX_OUTPUT_CHARS = 500


class TestOnlyTargetError(RuntimeError):
    """Raised when test-only target discovery or execution fails."""


def _project_query_command(
    target: str, mode: str, base: str, head: str
) -> list[str]:
    if mode not in {"affected", "full"}:
        raise TestOnlyTargetError(f"Unsupported test-only validation mode: {mode}")
    command = [
        "pnpm",
        "exec",
        "nx",
        "show",
        "projects",
        "--with-target",
        target,
        "--json",
    ]
    if mode == "affected":
        if not base or not head:
            raise TestOnlyTargetError(
                "Affected test-only validation requires resolved base and head"
            )
        command.extend(["--affected", f"--base={base}", f"--head={head}"])
    return command


def _parse_projects(result: CommandResult, target: str) -> tuple[str, ...]:
    if result.timed_out:
        raise TestOnlyTargetError(f"Nx show projects --with-target {target} timed out")
    if result.returncode != 0:
        detail = sanitize_text(
            result.stderr.strip() or result.stdout.strip(), MAX_OUTPUT_CHARS
        )
        raise TestOnlyTargetError(
            f"Nx show projects --with-target {target} failed "
            f"(exit {result.returncode}): {detail}"
        )
    try:
        payload: Any = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise TestOnlyTargetError(
            f"Nx show projects --with-target {target} returned invalid JSON"
        ) from error
    if not isinstance(payload, list) or not all(
        isinstance(item, str) for item in payload
    ):
        raise TestOnlyTargetError(
            f"Nx show projects --with-target {target} returned an unexpected payload"
        )
    return tuple(sorted(set(payload)))


def _query_projects(
    target: str,
    *,
    mode: str,
    base: str,
    head: str,
    timeout: int,
    runner: Runner,
    root: Path,
    env: dict[str, str],
) -> tuple[str, ...]:
    command = _project_query_command(target, mode, base, head)
    result = runner(command, env, timeout, root)
    return _parse_projects(result, target)


def discover_test_only_projects(
    *,
    mode: str,
    base: str = "",
    head: str = "",
    timeout: int = DEFAULT_TIMEOUT,
    runner: Runner = run_process,
    root: Path | None = None,
    env: dict[str, str] | None = None,
) -> tuple[str, ...]:
    """Return Nx-selected projects with test but not test:coverage."""
    workspace = (root or Path.cwd()).resolve()
    child_env = nx_env(dict(os.environ if env is None else env))
    test_projects = _query_projects(
        "test",
        mode=mode,
        base=base,
        head=head,
        timeout=timeout,
        runner=runner,
        root=workspace,
        env=child_env,
    )
    coverage_projects = _query_projects(
        "test:coverage",
        mode=mode,
        base=base,
        head=head,
        timeout=timeout,
        runner=runner,
        root=workspace,
        env=child_env,
    )
    return tuple(
        project for project in test_projects if project not in set(coverage_projects)
    )


def validate_test_only_targets(
    *,
    mode: str,
    base: str = "",
    head: str = "",
    parallel: int = 4,
    timeout: int = DEFAULT_TIMEOUT,
    runner: Runner = run_process,
    root: Path | None = None,
    env: dict[str, str] | None = None,
) -> tuple[str, ...]:
    """Run Nx test for projects selected by test but not test:coverage."""
    if parallel <= 0 or parallel > 16:
        raise TestOnlyTargetError(
            f"parallel must be between 1 and 16 (got {parallel})"
        )
    workspace = (root or Path.cwd()).resolve()
    child_env = nx_env(dict(os.environ if env is None else env))
    projects = discover_test_only_projects(
        mode=mode,
        base=base,
        head=head,
        timeout=timeout,
        runner=runner,
        root=workspace,
        env=child_env,
    )
    if not projects:
        return ()
    command = [
        "pnpm",
        "exec",
        "nx",
        "run-many",
        "-t",
        "test",
        f"--projects={','.join(projects)}",
        f"--parallel={parallel}",
    ]
    result = runner(command, child_env, timeout, workspace)
    if result.timed_out:
        raise TestOnlyTargetError("Test-only Nx test validation timed out")
    if result.returncode != 0:
        detail = sanitize_text(
            result.stderr.strip() or result.stdout.strip(), MAX_OUTPUT_CHARS
        )
        raise TestOnlyTargetError(
            f"Test-only Nx test validation failed (exit {result.returncode}): {detail}"
        )
    return projects


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser(
        "test-only-validate",
        help="Run Nx test for projects with test but no test:coverage target",
    )
    parser.add_argument("--mode", choices=("affected", "full"), required=True)
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--parallel", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument("--root", default="")
    parser.set_defaults(func=_cmd_validate)


def _cmd_validate(args: object) -> int:
    try:
        projects = validate_test_only_targets(
            mode=getattr(args, "mode"),
            base=getattr(args, "base", ""),
            head=getattr(args, "head", ""),
            parallel=int(getattr(args, "parallel", 4)),
            timeout=int(getattr(args, "timeout", DEFAULT_TIMEOUT)),
            root=Path(getattr(args, "root") or "."),
        )
    except TestOnlyTargetError as error:
        print(f"::error::{error}", flush=True)
        return 1
    if projects:
        print(
            f"Validated test-only Nx test target(s) for: {', '.join(projects)}"
        )
    else:
        print(
            "No Nx projects have only the test target without test:coverage; "
            "test-only validation is a verified no-op."
        )
    return 0
