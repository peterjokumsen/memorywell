"""Mandatory coverage report verification for CI validation jobs."""

from __future__ import annotations

import glob
import json
import subprocess
from pathlib import Path
from typing import Callable

COVERAGE_REPORT_NAMES = (
    "coverage.cobertura.xml",
    "lcov.info",
    "coverage-summary.json",
    "coverage.out",
    "coverage.xml",
)
NxRunner = Callable[[list[str]], tuple[int, str, str]]


class CoverageError(RuntimeError):
    """Raised when a mandatory coverage report is missing or invalid."""


def _run_nx(args: list[str]) -> tuple[int, str, str]:
    completed = subprocess.run(
        ["pnpm", "exec", "nx", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode, completed.stdout, completed.stderr


def _parse_json(returncode: int, stdout: str, stderr: str, context: str) -> object:
    if returncode != 0:
        detail = (stderr or stdout).strip()
        raise CoverageError(f"{context} failed: {detail}")
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as error:
        raise CoverageError(f"{context} returned invalid JSON") from error


def _projects_in_scope(
    runner: NxRunner,
    scope_mode: str,
    base: str,
    head: str,
) -> list[str]:
    args = ["show", "projects", "--with-target=test:coverage", "--json"]
    if scope_mode == "affected":
        if not base or not head:
            raise CoverageError(
                "Affected coverage verification requires a resolved base and head"
            )
        args.extend(["--affected", f"--base={base}", f"--head={head}"])
    elif scope_mode != "full":
        raise CoverageError(f"Unsupported coverage scope mode: {scope_mode}")
    payload = _parse_json(*runner(args), "nx show projects")
    if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
        raise CoverageError("nx show projects returned an unexpected payload")
    return sorted(payload)


def _show_project(runner: NxRunner, project: str) -> dict[str, object]:
    payload = _parse_json(
        *runner(["show", "project", project, "--json"]),
        f"nx show project {project}",
    )
    if not isinstance(payload, dict):
        raise CoverageError(f"nx show project {project} returned an unexpected payload")
    return payload


def _report_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path] if path.name in COVERAGE_REPORT_NAMES and path.stat().st_size > 0 else []
    if not path.is_dir():
        return []
    found: list[Path] = []
    for name in COVERAGE_REPORT_NAMES:
        for candidate in path.rglob(name):
            if candidate.is_file() and candidate.stat().st_size > 0:
                found.append(candidate)
    return found


def _project_reports(project_data: dict[str, object], root: Path) -> list[Path]:
    targets = project_data.get("targets")
    target = targets.get("test:coverage") if isinstance(targets, dict) else None
    if not isinstance(target, dict):
        raise CoverageError("test:coverage target metadata is missing")
    outputs = target.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        raise CoverageError("test:coverage target must declare outputs")
    reports: list[Path] = []
    for raw_output in outputs:
        if not isinstance(raw_output, str):
            continue
        pattern = raw_output.replace("{workspaceRoot}", str(root))
        matches = [Path(item) for item in glob.glob(pattern, recursive=True)]
        if not matches and Path(pattern).exists():
            matches = [Path(pattern)]
        for match in matches:
            reports.extend(_report_files(match))
    unique = sorted({path.resolve() for path in reports})
    return unique


def verify_coverage(
    scope_mode: str,
    base: str = "",
    head: str = "",
    root: Path | None = None,
    runner: NxRunner = _run_nx,
) -> list[str]:
    workspace_root = (root or Path.cwd()).resolve()
    projects = _projects_in_scope(runner, scope_mode, base, head)
    if not projects:
        return ["No test:coverage projects in scope; no coverage reports required."]
    messages: list[str] = []
    missing: list[str] = []
    for project in projects:
        project_data = _show_project(runner, project)
        reports = _project_reports(project_data, workspace_root)
        if not reports:
            missing.append(
                f"{project}: missing non-empty coverage report declared by outputs"
            )
            continue
        relative = ", ".join(str(path.relative_to(workspace_root)) for path in reports[:4])
        messages.append(f"{project}: verified {len(reports)} coverage report(s) ({relative})")
    if missing:
        raise CoverageError("; ".join(missing))
    return messages


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser(
        "verify-coverage",
        help="Verify mandatory coverage outputs exist for affected/full projects",
    )
    parser.add_argument(
        "--scope-mode", choices=("affected", "full"), required=True
    )
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--root", default="")
    parser.set_defaults(func=_cmd_verify_coverage)


def _cmd_verify_coverage(args: object) -> int:
    root = Path(getattr(args, "root") or ".").resolve()
    try:
        messages = verify_coverage(
            getattr(args, "scope_mode"),
            getattr(args, "base", ""),
            getattr(args, "head", ""),
            root=root,
        )
    except CoverageError as error:
        print(f"::error::{error}", flush=True)
        return 1
    for message in messages:
        print(message)
    return 0
