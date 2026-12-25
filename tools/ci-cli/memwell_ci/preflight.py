"""Nx graph preflight used to avoid setup on genuinely unaffected jobs.

The preflight asks Nx itself to build the affected/full task graph without
running tasks. It never inspects changed file paths directly; scope resolution
stays in :mod:`memwell_ci.scope` and user-configured project/target inference
stays in Nx. Any planning failure falls back conservatively to running normal
validation.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from .validation import sanitize_text

Runner = Callable[[list[str], dict[str, str], int], tuple[int, str]]


class PreflightError(RuntimeError):
    """Raised when Nx cannot produce a reliable task-graph plan."""


@dataclasses.dataclass(frozen=True)
class PlanOutcome:
    mode: str
    has_tasks: bool
    conservative: bool
    reason: str
    task_count: int
    projects: tuple[str, ...] = ()
    platforms: tuple[str, ...] = ()
    targets: tuple[str, ...] = ()
    e2e_projects: tuple[str, ...] = ()
    project_platforms: tuple[tuple[str, str], ...] = ()
    has_python_tasks: bool = False
    has_bicep_tasks: bool = False
    needs_python_backend: bool = False
    needs_python_coverage: bool = False
    needs_python_lint: bool = False
    diagnostic: str = ""


def split_targets(value: str) -> tuple[str, ...]:
    parts = [
        item.strip()
        for chunk in value.split(",")
        for item in chunk.split()
        if item.strip()
    ]
    return tuple(dict.fromkeys(parts))


def build_plan_command(
    mode: str,
    base: str,
    head: str,
    targets: tuple[str, ...],
    platform: str,
    graph_path: Path,
) -> list[str]:
    if mode not in {"affected", "full"}:
        raise PreflightError(f"Unsupported preflight mode: {mode}")
    if not targets:
        raise PreflightError("At least one Nx target is required for preflight")
    command = ["pnpm", "exec", "nx"]
    if mode == "full":
        command.extend(["run-many", "-t", *targets])
        if platform:
            command.append(f"--projects=tag:platform:{platform}")
    else:
        if not base or not head:
            raise PreflightError(
                "Affected preflight requires resolved --base and --head"
            )
        command.extend(
            ["affected", "-t", *targets, f"--base={base}", f"--head={head}"]
        )
        if platform:
            command.append(f"--exclude=*,!tag:platform:{platform}")
    command.extend([f"--graph={graph_path}", "--skipSync"])
    return command


def _node_tags(node: dict[str, Any]) -> set[str]:
    data = node.get("data") if isinstance(node.get("data"), dict) else {}
    tags = data.get("tags") if isinstance(data.get("tags"), list) else node.get("tags")
    return {str(tag) for tag in tags} if isinstance(tags, list) else set()


def task_entries(tasks_root: Any) -> list[dict[str, Any]]:
    if not isinstance(tasks_root, dict):
        return []
    tasks = tasks_root.get("tasks")
    if isinstance(tasks, dict):
        return [item for item in tasks.values() if isinstance(item, dict)]
    if isinstance(tasks, list):
        return [item for item in tasks if isinstance(item, dict)]
    return []


def task_identity(task: dict[str, Any]) -> tuple[str, str]:
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    project = str(target.get("project") or "")
    target_name = str(target.get("target") or "")
    if not project or not target_name:
        task_id = str(task.get("id") or "")
        if ":" in task_id:
            project, target_name = task_id.split(":", 1)
    return project, target_name


@dataclasses.dataclass
class _TaskSummary:
    task_count: int = 0
    projects: set[str] = dataclasses.field(default_factory=set)
    platforms: set[str] = dataclasses.field(default_factory=set)
    targets: set[str] = dataclasses.field(default_factory=set)
    e2e_projects: set[str] = dataclasses.field(default_factory=set)
    project_platforms: dict[str, set[str]] = dataclasses.field(default_factory=dict)
    has_python: bool = False
    has_bicep: bool = False
    needs_python_backend: bool = False
    needs_python_coverage: bool = False
    needs_python_lint: bool = False

    def add(self, project: str, target_name: str, tags: set[str]) -> None:
        self.task_count += 1
        self.projects.add(project)
        self.targets.add(target_name)
        self.platforms.update(tag for tag in tags if tag.startswith("platform:"))
        platform_values = self.project_platforms.setdefault(project, set())
        platform_values.update(
            tag.split(":", 1)[1]
            for tag in tags
            if tag.startswith("platform:") and ":" in tag
        )
        if target_name == "e2e":
            self.e2e_projects.add(project)
        is_python_backend = "platform:python" in tags
        is_python_tool = project == "ci-cli"
        self.has_python = self.has_python or is_python_backend
        self.has_bicep = self.has_bicep or "platform:bicep" in tags
        if is_python_backend:
            self.needs_python_backend = True
        if is_python_backend or is_python_tool:
            if target_name == "test:coverage":
                self.needs_python_coverage = True
            if target_name == "lint":
                self.needs_python_lint = True


def _project_platform_entries(
    projects: set[str], project_platforms: dict[str, set[str]]
) -> tuple[tuple[str, str], ...]:
    entries: list[tuple[str, str]] = []
    for project in sorted(projects):
        platforms = sorted(project_platforms.get(project, set()))
        entries.append((project, platforms[0] if len(platforms) == 1 else "unknown"))
    return tuple(entries)


def extract_graph(
    payload: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    if not isinstance(payload, dict):
        return None
    tasks_root = payload.get("tasks")
    graph = payload.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(tasks_root, dict) or not isinstance(nodes, dict):
        return None
    return task_entries(tasks_root), nodes


def _summarize_tasks(
    tasks: list[dict[str, Any]],
    node_tags: dict[str, set[str]],
    platform_tag: str,
) -> _TaskSummary | None:
    summary = _TaskSummary()
    for task in tasks:
        project, target_name = task_identity(task)
        if not project or not target_name:
            return None
        tags = node_tags.setdefault(project, set())
        if platform_tag and tags and platform_tag not in tags:
            continue
        summary.add(project, target_name, tags)
    return summary


def summarize_task_graph(
    payload: Any,
    *,
    mode: str,
    platform: str = "",
) -> PlanOutcome:
    extracted = extract_graph(payload)
    if extracted is None:
        return _conservative_outcome(
            mode, "invalid-graph", "Nx graph payload is missing tasks or graph nodes."
        )
    tasks, nodes = extracted
    node_tags = {
        str(name): _node_tags(node)
        for name, node in nodes.items()
        if isinstance(node, dict)
    }
    platform_tag = f"platform:{platform}" if platform else ""
    summary = _summarize_tasks(tasks, node_tags, platform_tag)
    if summary is None:
        return _conservative_outcome(
            mode,
            "invalid-graph",
            "Nx graph contained a task without project/target identity.",
        )
    if summary.task_count == 0:
        return PlanOutcome(
            mode=mode,
            has_tasks=False,
            conservative=False,
            reason="no-tasks",
            task_count=0,
        )
    return PlanOutcome(
        mode=mode,
        has_tasks=True,
        conservative=False,
        reason="planned",
        task_count=summary.task_count,
        projects=tuple(sorted(summary.projects)),
        platforms=tuple(sorted(summary.platforms)),
        targets=tuple(sorted(summary.targets)),
        e2e_projects=tuple(sorted(summary.e2e_projects)),
        project_platforms=_project_platform_entries(
            summary.e2e_projects, summary.project_platforms
        ),
        has_python_tasks=summary.has_python,
        has_bicep_tasks=summary.has_bicep,
        needs_python_backend=summary.needs_python_backend,
        needs_python_coverage=summary.needs_python_coverage,
        needs_python_lint=summary.needs_python_lint,
    )


def _conservative_outcome(
    mode: str, reason: str, diagnostic: str
) -> PlanOutcome:
    return PlanOutcome(
        mode=mode,
        has_tasks=True,
        conservative=True,
        reason=reason,
        task_count=0,
        projects=(),
        platforms=(),
        targets=(),
        has_python_tasks=True,
        has_bicep_tasks=True,
        needs_python_backend=True,
        needs_python_coverage=True,
        needs_python_lint=True,
        diagnostic=sanitize_text(diagnostic, 500),
    )


def _default_runner(
    command: list[str], env: dict[str, str], timeout: int
) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, str(error)
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def plan_tasks(
    *,
    mode: str,
    base: str = "",
    head: str = "",
    targets: tuple[str, ...] = ("lint", "build", "format:check", "test:coverage"),
    platform: str = "",
    timeout: int = 300,
    root: Path | None = None,
    runner: Runner = _default_runner,
) -> PlanOutcome:
    if mode not in {"affected", "full"}:
        return _conservative_outcome(
            mode, "unsupported-mode", f"Unsupported preflight mode: {mode}"
        )
    temp_parent = str(root) if root else None
    with tempfile.TemporaryDirectory(prefix="nx-preflight-", dir=temp_parent) as tmp:
        graph_path = Path(tmp) / "graph.json"
        try:
            command = build_plan_command(
                mode, base, head, targets, platform, graph_path
            )
        except PreflightError as error:
            return _conservative_outcome(mode, "invalid-arguments", str(error))
        env = os.environ.copy()
        env["NX_NO_CLOUD"] = "true"
        code, output = runner(command, env, timeout)
        if code != 0:
            return _conservative_outcome(
                mode,
                "plan-failed",
                output or f"Nx graph command exited with {code}.",
            )
        try:
            payload = json.loads(graph_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            return _conservative_outcome(
                mode, "graph-unavailable", f"Could not read Nx graph output: {error}"
            )
    return summarize_task_graph(payload, mode=mode, platform=platform)


def output_lines(outcome: PlanOutcome) -> list[str]:
    return [
        f"mode={outcome.mode}",
        f"has_tasks={'true' if outcome.has_tasks else 'false'}",
        f"conservative={'true' if outcome.conservative else 'false'}",
        f"reason={outcome.reason}",
        f"task_count={outcome.task_count}",
        f"projects={','.join(outcome.projects)}",
        f"platforms={','.join(outcome.platforms)}",
        f"targets={','.join(outcome.targets)}",
        f"has_python_tasks={'true' if outcome.has_python_tasks else 'false'}",
        f"has_bicep_tasks={'true' if outcome.has_bicep_tasks else 'false'}",
        f"needs_python_backend={'true' if outcome.needs_python_backend else 'false'}",
        f"needs_python_coverage={'true' if outcome.needs_python_coverage else 'false'}",
        f"needs_python_lint={'true' if outcome.needs_python_lint else 'false'}",
    ]


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "plan",
        help="Plan Nx affected/full tasks from the dependency graph without executing them",
    )
    parser.add_argument("--mode", choices=("affected", "full"), required=True)
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--targets", default="lint,build,format:check,test:coverage")
    parser.add_argument("--platform", default="")
    parser.add_argument("--timeout", type=int, default=300)
    parser.set_defaults(func=_cmd_plan)


def _cmd_plan(args: object) -> int:
    outcome = plan_tasks(
        mode=getattr(args, "mode"),
        base=getattr(args, "base", ""),
        head=getattr(args, "head", ""),
        targets=split_targets(getattr(args, "targets", "")),
        platform=getattr(args, "platform", ""),
        timeout=getattr(args, "timeout", 300),
    )
    if outcome.conservative:
        print(
            f"::warning::Nx preflight was conservative ({outcome.reason}); normal validation will run.",
            flush=True,
        )
        if outcome.diagnostic:
            print(f"::warning::{outcome.diagnostic}", flush=True)
    print("\n".join(output_lines(outcome)))
    return 0
