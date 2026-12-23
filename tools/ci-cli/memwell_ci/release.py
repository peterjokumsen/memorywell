"""Nx Release orchestration for first and conventional releases."""

from __future__ import annotations

import json
import subprocess
from typing import Callable

TEST_PROJECTS = frozenset(
    {
        "backends-bff-tests",
        "backends-workers-tests",
        "backends-core-tests",
    }
)
NON_RELEASABLE_PROJECTS = TEST_PROJECTS | frozenset({"infra"})
LEGACY_TAG_PREFIXES = {
    "backends-bff": "MemoryWell.WebBff",
    "backends-workers": "MemoryWell.Functions",
    "backends-core": "MemoryWell.Core",
}


def _is_non_releasable_project(name: str) -> bool:
    return name in NON_RELEASABLE_PROJECTS or name.endswith(".Tests")


def _has_release_tags(project: str, run: Callable[[list[str]], str]) -> bool:
    prefixes = [project]
    if legend := LEGACY_TAG_PREFIXES.get(project):
        prefixes.append(legend)
    return any(run(["git", "tag", "--list", f"{prefix}@*"]).strip() for prefix in prefixes)


def _run(args: list[str]) -> str:
    completed = subprocess.run(args, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
    return completed.stdout


def run_release(
    dry_run: bool = False,
    runner: Callable[[list[str]], str] | None = None,
) -> list[str]:
    run = runner or _run
    dry_flag = ["--dry-run"] if dry_run else []
    projects = json.loads(run(["pnpm", "exec", "nx", "show", "projects", "--json"]))
    project_names = [item for item in projects if not _is_non_releasable_project(item)]
    first_release: list[str] = []
    released: list[str] = []
    for project in project_names:
        if _has_release_tags(project, run):
            released.append(project)
        else:
            first_release.append(project)
    messages: list[str] = []
    if first_release:
        joined = ",".join(first_release)
        messages.append(f"Running first releases at 0.1.0 for: {' '.join(first_release)}")
        run(
            [
                "pnpm",
                "exec",
                "nx",
                "release",
                "0.1.0",
                "--first-release",
                f"--projects={joined}",
                "--git-push=false",
                *dry_flag,
            ]
        )
    if released:
        joined = ",".join(released)
        messages.append(f"Running conventional releases for: {' '.join(released)}")
        run(
            [
                "pnpm",
                "exec",
                "nx",
                "release",
                f"--projects={joined}",
                "--git-push=false",
                *dry_flag,
            ]
        )
    if not first_release and not released:
        messages.append("No releasable projects found.")
    return messages


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser("release", help="Run first/conventional Nx releases")
    parser.add_argument("--dry-run", action="store_true")
    parser.set_defaults(func=_cmd_release)


def _cmd_release(args: object) -> int:
    for message in run_release(bool(getattr(args, "dry_run"))):
        print(message)
    return 0
