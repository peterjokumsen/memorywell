"""Declarative Nx affected-selection contracts.

The suite simulates tracked file changes through Nx's supported ``--files``
queries and asserts intentional project and task-selection boundaries. It
never reimplements affected matching: Nx remains the sole authority for both
project selection and graph-only task planning.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import graph_evaluator, preflight
from .command_runner import CommandResult, nx_env, run_process
from .validation import sanitize_text

DEFAULT_FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "tools"
    / "ci-cli"
    / "tests"
    / "fixtures"
    / "affected-contracts.json"
)
DEFAULT_TIMEOUT = 120
MAX_OUTPUT_CHARS = 500
MAX_LIST_ITEMS = 50
CASE_FIELDS = {
    "id",
    "description",
    "files",
    "requiredProjects",
    "forbiddenProjects",
    "requiredTasks",
    "expectNoProjects",
}


@dataclasses.dataclass(frozen=True)
class ContractTask:
    project: str
    target: str

    def label(self) -> str:
        return f"{self.project}:{self.target}"


@dataclasses.dataclass(frozen=True)
class ContractCase:
    id: str
    description: str
    files: tuple[str, ...]
    required_projects: tuple[str, ...]
    forbidden_projects: tuple[str, ...]
    required_tasks: tuple[ContractTask, ...]
    expect_no_projects: bool


@dataclasses.dataclass(frozen=True)
class CaseResult:
    case_id: str
    passed: bool
    reason: str
    files: tuple[str, ...]
    duration_seconds: float
    command: str = ""
    missing_projects: tuple[str, ...] = ()
    unexpected_projects: tuple[str, ...] = ()
    missing_tasks: tuple[str, ...] = ()
    actual_projects: tuple[str, ...] = ()
    actual_tasks: tuple[str, ...] = ()
    detail: str = ""


@dataclasses.dataclass(frozen=True)
class SuiteOutcome:
    fixture_path: str
    results: tuple[CaseResult, ...]
    errors: tuple[str, ...]
    duration_seconds: float
    engine: str = ""
    graph_initializations: int = 0
    nx_subprocesses: int = 0
    graph_initialization_seconds: float = 0.0

    @property
    def passed(self) -> bool:
        return not self.errors and bool(self.results) and all(
            result.passed for result in self.results
        )


Runner = Callable[[list[str], dict[str, str], int, Path], CommandResult]


def _bounded(items: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    bounded = [sanitize_text(str(item), 200) for item in items[:MAX_LIST_ITEMS]]
    if len(items) > MAX_LIST_ITEMS:
        bounded.append(f"... (+{len(items) - MAX_LIST_ITEMS} more)")
    return tuple(bounded)


def _excerpt(result: CommandResult) -> str:
    output = result.stderr.strip() or result.stdout.strip()
    return sanitize_text(output, MAX_OUTPUT_CHARS)


def _display_command(command: list[str], graph_path: Path | None = None) -> str:
    rendered = list(command)
    if graph_path is not None:
        rendered = [
            "--graph=graph.json" if item == f"--graph={graph_path}" else item
            for item in rendered
        ]
    return f"NX_NO_CLOUD=true {shlex.join(rendered)}"


def _validate_string_list(
    raw: Any,
    field: str,
    prefix: str,
    errors: list[str],
    *,
    required: bool,
) -> tuple[str, ...]:
    if raw is None:
        if required:
            errors.append(f"{prefix}: {field} is required")
        return ()
    if not isinstance(raw, list):
        errors.append(f"{prefix}: {field} must be a list of strings")
        return ()
    if required and not raw:
        errors.append(f"{prefix}: {field} must not be empty")
        return ()
    values: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item or item != item.strip():
            errors.append(
                f"{prefix}: {field} entries must be non-empty strings without outer whitespace"
            )
            continue
        if item in values:
            errors.append(f"{prefix}: {field} contains duplicate value {item!r}")
            continue
        values.append(item)
    return tuple(values)


def _validate_files(raw: Any, prefix: str, tracked: set[str], errors: list[str]) -> tuple[str, ...]:
    files = _validate_string_list(raw, "files", prefix, errors, required=True)
    valid: list[str] = []
    for file_path in files:
        if file_path.startswith("/") or ".." in Path(file_path).parts:
            errors.append(f"{prefix}: files must be workspace-relative: {file_path!r}")
        elif file_path not in tracked:
            errors.append(f"{prefix}: stale or untracked file: {file_path!r}")
        else:
            valid.append(file_path)
    return tuple(valid)


def _validate_tasks(raw: Any, prefix: str, errors: list[str]) -> tuple[ContractTask, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        errors.append(f"{prefix}: requiredTasks must be a list of project/target objects")
        return ()
    tasks: list[ContractTask] = []
    for index, item in enumerate(raw):
        item_prefix = f"{prefix}.requiredTasks[{index}]"
        if not isinstance(item, dict) or set(item) != {"project", "target"}:
            errors.append(f"{item_prefix} must contain exactly project and target")
            continue
        project = item.get("project")
        target = item.get("target")
        if not isinstance(project, str) or not project or project != project.strip():
            errors.append(f"{item_prefix}.project must be a non-empty string")
            continue
        if not isinstance(target, str) or not target or target != target.strip():
            errors.append(f"{item_prefix}.target must be a non-empty string")
            continue
        task = ContractTask(project=project, target=target)
        if task in tasks:
            errors.append(f"{item_prefix} duplicates {task.label()!r}")
            continue
        tasks.append(task)
    return tuple(tasks)


def _validate_case(
    raw: Any, index: int, tracked: set[str], errors: list[str]
) -> ContractCase | None:
    prefix = f"cases[{index}]"
    if not isinstance(raw, dict):
        errors.append(f"{prefix} must be an object")
        return None
    unknown = sorted(set(raw) - CASE_FIELDS)
    if unknown:
        errors.append(f"{prefix} has unknown field(s): {', '.join(unknown)}")
    case_id = raw.get("id")
    if not isinstance(case_id, str) or not case_id or case_id != case_id.strip():
        errors.append(f"{prefix}.id must be a non-empty string")
        case_id = f"case-{index}"
    description = raw.get("description", "")
    if not isinstance(description, str):
        errors.append(f"{prefix}.description must be a string")
        description = ""
    files = _validate_files(raw.get("files"), prefix, tracked, errors)
    required = _validate_string_list(
        raw.get("requiredProjects"), "requiredProjects", prefix, errors, required=False
    )
    forbidden = _validate_string_list(
        raw.get("forbiddenProjects"), "forbiddenProjects", prefix, errors, required=False
    )
    tasks = _validate_tasks(raw.get("requiredTasks"), prefix, errors)
    expect_no_projects = raw.get("expectNoProjects", False)
    if not isinstance(expect_no_projects, bool):
        errors.append(f"{prefix}.expectNoProjects must be a boolean")
        expect_no_projects = False
    overlap = sorted(set(required) & set(forbidden))
    if overlap:
        errors.append(f"{prefix} has overlapping required/forbidden projects: {', '.join(overlap)}")
    if expect_no_projects and (required or tasks):
        errors.append(f"{prefix} expectNoProjects cannot be combined with required expectations")
    if not expect_no_projects and not required:
        errors.append(f"{prefix} requires requiredProjects or expectNoProjects=true")
    if errors and any(message.startswith(prefix) for message in errors):
        return None
    return ContractCase(
        id=case_id,
        description=description,
        files=files,
        required_projects=required,
        forbidden_projects=forbidden,
        required_tasks=tasks,
        expect_no_projects=expect_no_projects,
    )


def validate_fixture_payload(
    payload: Any, tracked_files: set[str]
) -> tuple[tuple[ContractCase, ...], tuple[str, ...]]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return (), ("fixture root must be a JSON object",)
    unknown = sorted(set(payload) - {"schemaVersion", "cases"})
    if unknown:
        errors.append(f"fixture has unknown field(s): {', '.join(unknown)}")
    if payload.get("schemaVersion") != 1:
        errors.append("fixture schemaVersion must be 1")
    raw_cases = payload.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        errors.append("fixture cases must be a non-empty list")
        return (), tuple(errors)
    cases: list[ContractCase] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_cases):
        case = _validate_case(raw, index, tracked_files, errors)
        if case is None:
            continue
        if case.id in seen_ids:
            errors.append(f"cases[{index}]: duplicate id {case.id!r}")
            continue
        seen_ids.add(case.id)
        cases.append(case)
    return tuple(cases), tuple(errors)


def discover_tracked_files(root: Path) -> tuple[set[str], str]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = sanitize_text(completed.stderr or completed.stdout, MAX_OUTPUT_CHARS)
        return set(), f"could not list tracked files with git ls-files: {detail}"
    files = {item for item in completed.stdout.split("\0") if item}
    return files, ""


def _query_workspace_projects(
    root: Path,
    env: dict[str, str],
    timeout: int,
    runner: Runner,
) -> tuple[set[str], str]:
    command = ["pnpm", "exec", "nx", "show", "projects", "--json"]
    result = runner(command, env, timeout, root)
    if result.timed_out:
        return set(), f"workspace project query timed out after {timeout}s"
    if result.returncode != 0:
        return set(), (
            f"workspace project query failed (exit {result.returncode}): {_excerpt(result)}"
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        return set(), f"workspace project query returned malformed JSON: {error}"
    if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
        return set(), "workspace project query must return a JSON list of project names"
    return set(payload), ""


def _parse_workspace_graph_targets(payload: Any) -> dict[str, set[str]] | None:
    if not isinstance(payload, dict):
        return None
    graph = payload.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(nodes, dict):
        return None
    targets_by_project: dict[str, set[str]] = {}
    for name, node in nodes.items():
        if not isinstance(node, dict):
            continue
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        targets = data.get("targets") if isinstance(data.get("targets"), dict) else None
        targets_by_project[str(name)] = (
            {str(target) for target in targets} if isinstance(targets, dict) else set()
        )
    return targets_by_project


def _query_project_targets(
    root: Path,
    env: dict[str, str],
    timeout: int,
    runner: Runner,
) -> tuple[dict[str, set[str]] | None, str]:
    with tempfile.TemporaryDirectory(prefix="affected-contracts-graph-") as tmp:
        graph_path = Path(tmp) / "workspace-graph.json"
        command = [
            "pnpm",
            "exec",
            "nx",
            "graph",
            f"--file={graph_path}",
            "--skipSync",
        ]
        result = runner(command, env, timeout, root)
        if result.timed_out:
            return None, f"workspace graph query timed out after {timeout}s"
        if result.returncode != 0:
            return None, (
                f"workspace graph query failed (exit {result.returncode}): {_excerpt(result)}"
            )
        try:
            payload = json.loads(graph_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            return None, f"workspace graph query returned unreadable JSON: {error}"
    targets = _parse_workspace_graph_targets(payload)
    if targets is None:
        return None, "workspace graph query returned an invalid graph payload"
    return targets, ""


def _validate_expected_names(
    cases: tuple[ContractCase, ...],
    projects: set[str],
    targets_by_project: dict[str, set[str]],
) -> tuple[str, ...]:
    errors: list[str] = []
    for case in cases:
        expected = set(case.required_projects) | set(case.forbidden_projects)
        for task in case.required_tasks:
            expected.add(task.project)
        for project in sorted(expected - projects):
            errors.append(f"{case.id}: unknown Nx project {project!r}")
        for task in case.required_tasks:
            if task.project not in projects:
                continue
            targets = targets_by_project.get(task.project, set())
            if task.target not in targets:
                errors.append(
                    f"{case.id}: unknown Nx target {task.target!r} for project {task.project!r}"
                )
    return tuple(errors)


def _parse_project_selection(
    result: CommandResult, timeout: int
) -> tuple[tuple[str, ...] | None, str, str]:
    if result.timed_out:
        return None, "timeout", f"Nx project query timed out after {timeout}s"
    if result.returncode != 0:
        return None, "command-failed", _excerpt(result)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        return None, "malformed-json", f"Nx project query returned malformed JSON: {error}"
    if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
        return None, "malformed-json", "Nx project query must return a JSON list of project names"
    return tuple(sorted(set(payload))), "", ""


def _project_failure_reason(
    case: ContractCase,
    actual: tuple[str, ...],
) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    missing = tuple(sorted(set(case.required_projects) - set(actual)))
    unexpected = tuple(sorted(set(case.forbidden_projects) & set(actual)))
    if case.expect_no_projects and actual:
        return "unexpected-projects", missing, actual
    if not actual and not case.expect_no_projects:
        return "empty-result", missing, unexpected
    if missing:
        return "missing-projects", missing, unexpected
    if unexpected:
        return "unexpected-projects", missing, unexpected
    return "", missing, unexpected


def _run_graph_query(
    case: ContractCase,
    root: Path,
    env: dict[str, str],
    timeout: int,
    runner: Runner,
    temp_dir: Path,
) -> tuple[set[tuple[str, str]] | None, str, str, str]:
    graph_path = temp_dir / f"{case.id}.graph.json"
    targets = sorted({task.target for task in case.required_tasks})
    files_arg = ",".join(case.files)
    command = [
        "pnpm",
        "exec",
        "nx",
        "affected",
        "-t",
        *targets,
        f"--files={files_arg}",
        f"--graph={graph_path}",
        "--skipSync",
    ]
    display = _display_command(command, graph_path)
    result = runner(command, env, timeout, root)
    if result.timed_out:
        return None, display, "timeout", f"Nx task graph query timed out after {timeout}s"
    if result.returncode != 0:
        return None, display, "command-failed", _excerpt(result)
    try:
        payload = json.loads(graph_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return None, display, "graph-unavailable", (
            f"Could not read Nx task graph output: {error}"
        )
    extracted = preflight.extract_graph(payload)
    if extracted is None:
        return None, display, "malformed-graph", "Nx task graph is missing tasks or graph nodes."
    tasks, _nodes = extracted
    pairs: set[tuple[str, str]] = set()
    for task in tasks:
        project, target = preflight.task_identity(task)
        if not project or not target:
            return None, display, "malformed-graph", (
                "Nx task graph contained a task without project/target identity."
            )
        pairs.add((project, target))
    return pairs, display, "", ""


def _result(
    case: ContractCase,
    *,
    passed: bool,
    reason: str,
    duration: float,
    command: str = "",
    missing_projects: tuple[str, ...] = (),
    unexpected_projects: tuple[str, ...] = (),
    missing_tasks: tuple[str, ...] = (),
    actual_projects: tuple[str, ...] = (),
    actual_tasks: tuple[str, ...] = (),
    detail: str = "",
) -> CaseResult:
    return CaseResult(
        case_id=case.id,
        passed=passed,
        reason=reason,
        files=case.files,
        duration_seconds=duration,
        command=command,
        missing_projects=_bounded(missing_projects),
        unexpected_projects=_bounded(unexpected_projects),
        missing_tasks=_bounded(missing_tasks),
        actual_projects=_bounded(actual_projects),
        actual_tasks=_bounded(actual_tasks),
        detail=sanitize_text(detail, MAX_OUTPUT_CHARS),
    )


def _evaluate_tasks(
    case: ContractCase,
    actual_pairs: set[tuple[str, str]],
    command: str,
    duration: float,
    actual_projects: tuple[str, ...] = (),
) -> CaseResult:
    required = {(task.project, task.target) for task in case.required_tasks}
    missing = tuple(sorted(f"{project}:{target}" for project, target in required - actual_pairs))
    actual = tuple(sorted(f"{project}:{target}" for project, target in actual_pairs))
    if missing:
        return _result(
            case,
            passed=False,
            reason="missing-tasks",
            duration=duration,
            command=command,
            missing_tasks=missing,
            actual_projects=actual_projects,
            actual_tasks=actual,
        )
    return _result(
        case,
        passed=True,
        reason="passed",
        duration=duration,
        command=command,
        actual_projects=actual_projects,
        actual_tasks=actual,
    )


def evaluate_case(
    case: ContractCase,
    *,
    root: Path,
    env: dict[str, str],
    timeout: int,
    runner: Runner,
    temp_dir: Path,
) -> CaseResult:
    started = time.monotonic()
    files_arg = ",".join(case.files)
    project_command = [
        "pnpm",
        "exec",
        "nx",
        "show",
        "projects",
        "--affected",
        f"--files={files_arg}",
        "--json",
    ]
    project_display = _display_command(project_command)
    project_run = runner(project_command, env, timeout, root)
    actual, reason, detail = _parse_project_selection(project_run, timeout)
    if actual is None:
        return _result(
            case,
            passed=False,
            reason=reason,
            duration=time.monotonic() - started,
            command=project_display,
            detail=detail,
        )
    reason, missing, unexpected = _project_failure_reason(case, actual)
    if reason:
        return _result(
            case,
            passed=False,
            reason=reason,
            duration=time.monotonic() - started,
            command=project_display,
            missing_projects=missing,
            unexpected_projects=unexpected,
            actual_projects=actual,
        )
    if not case.required_tasks:
        return _result(
            case,
            passed=True,
            reason="passed",
            duration=time.monotonic() - started,
            command=project_display,
            actual_projects=actual,
        )
    pairs, graph_command, graph_reason, graph_detail = _run_graph_query(
        case, root, env, timeout, runner, temp_dir
    )
    total_duration = time.monotonic() - started
    if pairs is None:
        return _result(
            case,
            passed=False,
            reason=graph_reason,
            duration=total_duration,
            command=graph_command,
            actual_projects=actual,
            detail=graph_detail,
        )
    return _evaluate_tasks(
        case,
        pairs,
        graph_command,
        total_duration,
        actual_projects=actual,
    )


def _reference_case_command(case: ContractCase) -> str:
    files_arg = ",".join(case.files)
    if not case.required_tasks:
        command = [
            "pnpm",
            "exec",
            "nx",
            "show",
            "projects",
            "--affected",
            f"--files={files_arg}",
            "--json",
        ]
        return _display_command(command)
    targets = sorted({task.target for task in case.required_tasks})
    command = [
        "pnpm",
        "exec",
        "nx",
        "affected",
        "-t",
        *targets,
        f"--files={files_arg}",
        "--graph=<tmp>/graph.json",
        "--skipSync",
    ]
    return _display_command(command)


def _evaluator_case_result(
    case: ContractCase, raw: dict[str, Any]
) -> CaseResult:
    duration_ms = raw.get("durationMs")
    duration = (
        float(duration_ms) / 1000.0
        if isinstance(duration_ms, (int, float)) and not isinstance(duration_ms, bool)
        else 0.0
    )
    command = _reference_case_command(case)
    error = raw.get("error")
    if error:
        return _result(
            case,
            passed=False,
            reason="evaluation-failed",
            duration=duration,
            command=command,
            detail=sanitize_text(str(error), MAX_OUTPUT_CHARS),
        )
    projects_raw = raw.get("projects")
    if not isinstance(projects_raw, list) or not all(
        isinstance(item, str) for item in projects_raw
    ):
        return _result(
            case,
            passed=False,
            reason="malformed-evaluator-response",
            duration=duration,
            command=command,
            detail="Nx graph evaluator returned an invalid affected project list.",
        )
    actual = tuple(sorted(set(projects_raw)))
    reason, missing, unexpected = _project_failure_reason(case, actual)
    if reason:
        return _result(
            case,
            passed=False,
            reason=reason,
            duration=duration,
            command=command,
            missing_projects=missing,
            unexpected_projects=unexpected,
            actual_projects=actual,
        )
    if not case.required_tasks:
        return _result(
            case,
            passed=True,
            reason="passed",
            duration=duration,
            command=command,
            actual_projects=actual,
        )
    task_graph = raw.get("taskGraph")
    tasks = task_graph.get("tasks") if isinstance(task_graph, dict) else None
    if not isinstance(tasks, list):
        return _result(
            case,
            passed=False,
            reason="malformed-graph",
            duration=duration,
            command=command,
            actual_projects=actual,
            detail="Nx graph evaluator returned no readable task graph.",
        )
    pairs: set[tuple[str, str]] = set()
    for task in tasks:
        if not isinstance(task, dict):
            return _result(
                case,
                passed=False,
                reason="malformed-graph",
                duration=duration,
                command=command,
                actual_projects=actual,
                detail="Nx graph evaluator returned a malformed task entry.",
            )
        project = task.get("project")
        target = task.get("target")
        if not isinstance(project, str) or not isinstance(target, str) or not project or not target:
            return _result(
                case,
                passed=False,
                reason="malformed-graph",
                duration=duration,
                command=command,
                actual_projects=actual,
                detail="Nx graph evaluator task lacked project/target identity.",
            )
        pairs.add((project, target))
    return _evaluate_tasks(
        case,
        pairs,
        command,
        duration,
        actual_projects=actual,
    )


def _validate_evaluator_workspace(
    payload: dict[str, Any],
) -> tuple[set[str] | None, dict[str, set[str]] | None, str]:
    workspace = payload.get("workspace")
    if not isinstance(workspace, dict):
        return None, None, "Nx graph evaluator response is missing workspace metadata."
    projects_raw = workspace.get("projects")
    targets_raw = workspace.get("targetsByProject")
    if (
        not isinstance(projects_raw, list)
        or not all(isinstance(item, str) for item in projects_raw)
        or not isinstance(targets_raw, dict)
    ):
        return None, None, "Nx graph evaluator workspace metadata is malformed."
    targets_by_project: dict[str, set[str]] = {}
    for project, targets in targets_raw.items():
        if not isinstance(project, str) or not isinstance(targets, list) or not all(
            isinstance(item, str) for item in targets
        ):
            return None, None, "Nx graph evaluator workspace targets are malformed."
        targets_by_project[project] = set(targets)
    return set(projects_raw), targets_by_project, ""


def _evaluator_request_cases(cases: tuple[ContractCase, ...]) -> list[dict[str, Any]]:
    return [
        {
            "id": case.id,
            "files": list(case.files),
            "targets": sorted({task.target for task in case.required_tasks}),
        }
        for case in cases
    ]


def _evaluator_error_outcome(
    *,
    fixture_path: Path,
    started: float,
    response: graph_evaluator.EvaluationResponse,
    errors: tuple[str, ...],
) -> SuiteOutcome:
    return SuiteOutcome(
        fixture_path=str(fixture_path),
        results=(),
        errors=errors,
        duration_seconds=time.monotonic() - started,
        engine="evaluator",
        graph_initializations=response.graph_initialization_count,
        nx_subprocesses=response.nx_subprocess_count,
    )


def _index_evaluator_results(
    raw_results: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]] | None, str]:
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw_results:
        case_id = item.get("id")
        if not isinstance(case_id, str) or case_id in by_id:
            return None, "Nx graph evaluator returned duplicate or unidentified case results."
        by_id[case_id] = item
    return by_id, ""


def _evaluator_case_results(
    cases: tuple[ContractCase, ...],
    by_id: dict[str, dict[str, Any]],
) -> list[CaseResult]:
    results: list[CaseResult] = []
    for case in cases:
        raw = by_id.get(case.id)
        if raw is not None:
            results.append(_evaluator_case_result(case, raw))
            continue
        results.append(
            _result(
                case,
                passed=False,
                reason="malformed-evaluator-response",
                duration=0.0,
                command=_reference_case_command(case),
                detail="Nx graph evaluator omitted this contract result.",
            )
        )
    return results


def _evaluator_graph_seconds(payload: dict[str, Any]) -> float:
    metrics = payload.get("metrics")
    if not isinstance(metrics, dict):
        return 0.0
    graph_ms = metrics.get("graphInitializationMs")
    if isinstance(graph_ms, (int, float)) and not isinstance(graph_ms, bool):
        return float(graph_ms) / 1000.0
    return 0.0


def _evaluate_cases_with_evaluator(
    cases: tuple[ContractCase, ...],
    workspace: Path,
    fixture_path: Path,
    *,
    timeout: int,
    env: dict[str, str],
    evaluator: graph_evaluator.Evaluator,
) -> SuiteOutcome:
    started = time.monotonic()
    response = evaluator(
        [{"kind": "contracts", "cases": _evaluator_request_cases(cases)}],
        root=workspace,
        timeout=timeout,
        env=env,
    )
    if not response.ok or not isinstance(response.payload, dict):
        return _evaluator_error_outcome(
            fixture_path=fixture_path,
            started=started,
            response=response,
            errors=(f"Nx graph evaluator failed: {response.error or 'unknown error'}",),
        )
    projects, targets_by_project, workspace_error = _validate_evaluator_workspace(
        response.payload
    )
    if workspace_error or projects is None or targets_by_project is None:
        return _evaluator_error_outcome(
            fixture_path=fixture_path,
            started=started,
            response=response,
            errors=(workspace_error or "Nx graph evaluator workspace metadata unavailable.",),
        )
    name_errors = _validate_expected_names(cases, projects, targets_by_project)
    if name_errors:
        return _evaluator_error_outcome(
            fixture_path=fixture_path,
            started=started,
            response=response,
            errors=name_errors,
        )
    by_id, index_error = _index_evaluator_results(
        response.operation_results("contracts")
    )
    if by_id is None:
        return _evaluator_error_outcome(
            fixture_path=fixture_path,
            started=started,
            response=response,
            errors=(index_error,),
        )
    return SuiteOutcome(
        fixture_path=str(fixture_path),
        results=tuple(_evaluator_case_results(cases, by_id)),
        errors=(),
        duration_seconds=time.monotonic() - started,
        engine="evaluator",
        graph_initializations=response.graph_initialization_count,
        nx_subprocesses=response.nx_subprocess_count,
        graph_initialization_seconds=_evaluator_graph_seconds(response.payload),
    )


def load_fixture_payload(path: Path) -> tuple[Any | None, tuple[str, ...]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        return None, (f"could not read fixture {path}: {error}",)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        return None, (f"fixture {path} is not valid JSON: {error}",)
    return payload, ()


class _CountingRunner:
    def __init__(self, runner: Runner) -> None:
        self.runner = runner
        self.calls = 0

    def __call__(
        self, command: list[str], env: dict[str, str], timeout: int, cwd: Path
    ) -> CommandResult:
        self.calls += 1
        return self.runner(command, env, timeout, cwd)


def _reference_error_outcome(
    *,
    fixture_path: Path,
    started: float,
    counter: _CountingRunner,
    errors: tuple[str, ...],
) -> SuiteOutcome:
    return SuiteOutcome(
        fixture_path=str(fixture_path),
        results=(),
        errors=errors,
        duration_seconds=time.monotonic() - started,
        engine="reference-cli",
        nx_subprocesses=counter.calls,
    )


def _run_reference_contracts(
    *,
    cases: tuple[ContractCase, ...],
    fixture_path: Path,
    workspace: Path,
    command_env: dict[str, str],
    timeout: int,
    runner: Runner,
) -> SuiteOutcome:
    started = time.monotonic()
    counter = _CountingRunner(runner)
    projects, project_error = _query_workspace_projects(
        workspace, command_env, timeout, counter
    )
    if project_error:
        return _reference_error_outcome(
            fixture_path=fixture_path,
            started=started,
            counter=counter,
            errors=(project_error,),
        )
    targets_by_project, graph_error = _query_project_targets(
        workspace, command_env, timeout, counter
    )
    if graph_error or targets_by_project is None:
        return _reference_error_outcome(
            fixture_path=fixture_path,
            started=started,
            counter=counter,
            errors=(graph_error or "workspace graph query failed",),
        )
    name_errors = _validate_expected_names(cases, projects, targets_by_project)
    if name_errors:
        return _reference_error_outcome(
            fixture_path=fixture_path,
            started=started,
            counter=counter,
            errors=name_errors,
        )
    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory(prefix="affected-contracts-") as tmp:
        temp_dir = Path(tmp)
        for case in cases:
            results.append(
                evaluate_case(
                    case,
                    root=workspace,
                    env=command_env,
                    timeout=timeout,
                    runner=counter,
                    temp_dir=temp_dir,
                )
            )
    return SuiteOutcome(
        fixture_path=str(fixture_path),
        results=tuple(results),
        errors=(),
        duration_seconds=time.monotonic() - started,
        engine="reference-cli",
        nx_subprocesses=counter.calls,
    )


def _resolve_contract_engine(
    engine: str | None,
    *,
    runner: Runner,
    evaluator: graph_evaluator.Evaluator | None,
) -> str:
    if engine is not None:
        return engine
    if evaluator is not None or runner is run_process:
        return "evaluator"
    return "reference-cli"


def _load_contract_cases(
    *,
    fixture_path: Path,
    workspace: Path,
    tracked_files: set[str] | None,
    engine: str,
) -> tuple[tuple[ContractCase, ...] | None, tuple[str, ...], SuiteOutcome | None]:
    started = time.monotonic()
    payload, load_errors = load_fixture_payload(fixture_path)
    if payload is None:
        return (
            None,
            (),
            SuiteOutcome(
                fixture_path=str(fixture_path),
                results=(),
                errors=load_errors,
                duration_seconds=time.monotonic() - started,
                engine=engine,
            ),
        )
    tracked = tracked_files
    if tracked is None:
        tracked, tracked_error = discover_tracked_files(workspace)
        if tracked_error:
            return (
                None,
                (),
                SuiteOutcome(
                    fixture_path=str(fixture_path),
                    results=(),
                    errors=(tracked_error,),
                    duration_seconds=time.monotonic() - started,
                    engine=engine,
                ),
            )
    cases, schema_errors = validate_fixture_payload(payload, tracked)
    if schema_errors:
        return (
            None,
            (),
            SuiteOutcome(
                fixture_path=str(fixture_path),
                results=(),
                errors=schema_errors,
                duration_seconds=time.monotonic() - started,
                engine=engine,
            ),
        )
    return cases, tuple(), None


def run_contracts(
    fixture_path: Path = DEFAULT_FIXTURE,
    *,
    root: Path | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    runner: Runner = run_process,
    tracked_files: set[str] | None = None,
    env: dict[str, str] | None = None,
    engine: str | None = None,
    evaluator: graph_evaluator.Evaluator | None = None,
) -> SuiteOutcome:
    started = time.monotonic()
    workspace = (root or Path.cwd()).resolve()
    resolved_engine = _resolve_contract_engine(
        engine, runner=runner, evaluator=evaluator
    )
    if resolved_engine not in {"evaluator", "reference-cli"}:
        return SuiteOutcome(
            fixture_path=str(fixture_path),
            results=(),
            errors=(f"unsupported affected contract engine: {resolved_engine}",),
            duration_seconds=time.monotonic() - started,
            engine=resolved_engine,
        )
    cases, _tracked, load_outcome = _load_contract_cases(
        fixture_path=fixture_path,
        workspace=workspace,
        tracked_files=tracked_files,
        engine=resolved_engine,
    )
    if load_outcome is not None:
        return load_outcome
    assert cases is not None
    command_env = nx_env(env)
    if resolved_engine == "evaluator":
        return _evaluate_cases_with_evaluator(
            cases,
            workspace,
            fixture_path,
            timeout=timeout,
            env=command_env,
            evaluator=evaluator or graph_evaluator.run_operations,
        )
    return _run_reference_contracts(
        cases=cases,
        fixture_path=fixture_path,
        workspace=workspace,
        command_env=command_env,
        timeout=timeout,
        runner=runner,
    )


def _format_list(label: str, values: tuple[str, ...]) -> str:
    return f"  {label}: {', '.join(values)}"


def _format_failure(result: CaseResult) -> list[str]:
    lines = [
        f"FAIL {result.case_id} [{result.reason}] ({result.duration_seconds:.2f}s)",
        _format_list("files", result.files),
    ]
    if result.missing_projects:
        lines.append(_format_list("missing projects", result.missing_projects))
    if result.unexpected_projects:
        lines.append(_format_list("unexpected projects", result.unexpected_projects))
    if result.missing_tasks:
        lines.append(_format_list("missing tasks", result.missing_tasks))
    if result.actual_projects:
        lines.append(_format_list("actual projects", result.actual_projects))
    if result.actual_tasks:
        lines.append(_format_list("actual tasks", result.actual_tasks))
    if result.command:
        lines.append(f"  command: {result.command}")
    if result.detail:
        lines.append(f"  detail: {sanitize_text(result.detail, MAX_OUTPUT_CHARS)}")
    return lines


def render_outcome(outcome: SuiteOutcome) -> str:
    passed_count = sum(1 for result in outcome.results if result.passed)
    total = len(outcome.results)
    status = "PASS" if outcome.passed else "FAIL"
    lines = [
        f"Affected dependency contracts: {status} "
        f"({passed_count}/{total} cases, {outcome.duration_seconds:.2f}s)",
        f"  fixture: {outcome.fixture_path}",
    ]
    if outcome.engine:
        lines.append(
            "  engine: "
            f"{outcome.engine} (graph initializations {outcome.graph_initializations}, "
            f"Nx subprocesses {outcome.nx_subprocesses}, "
            f"graph init {outcome.graph_initialization_seconds:.2f}s)"
        )
    for error in outcome.errors:
        lines.append(f"ERROR {sanitize_text(error, MAX_OUTPUT_CHARS)}")
    for result in outcome.results:
        if not result.passed:
            lines.extend(_format_failure(result))
    for result in outcome.results:
        if result.passed:
            lines.append(f"PASS {result.case_id} ({result.duration_seconds:.2f}s)")
    if not outcome.passed:
        lines.append("Reproduce locally: NX_NO_CLOUD=true ./tools/shims/ci test-affected")
    return "\n".join(lines)


def outcome_json(outcome: SuiteOutcome) -> str:
    return json.dumps(
        {
            "passed": outcome.passed,
            "fixture": outcome.fixture_path,
            "engine": outcome.engine,
            "durationSeconds": round(outcome.duration_seconds, 3),
            "graphInitializations": outcome.graph_initializations,
            "nxSubprocesses": outcome.nx_subprocesses,
            "graphInitializationSeconds": round(
                outcome.graph_initialization_seconds, 3
            ),
            "errors": list(outcome.errors),
            "results": [
                {
                    "id": result.case_id,
                    "passed": result.passed,
                    "reason": result.reason,
                    "durationSeconds": round(result.duration_seconds, 3),
                    "files": list(result.files),
                    "missingProjects": list(result.missing_projects),
                    "unexpectedProjects": list(result.unexpected_projects),
                    "missingTasks": list(result.missing_tasks),
                    "actualProjects": list(result.actual_projects),
                    "actualTasks": list(result.actual_tasks),
                    "detail": result.detail,
                }
                for result in outcome.results
            ],
        },
        indent=2,
    )


def _cmd_test_affected(args: argparse.Namespace) -> int:
    fixture = Path(args.fixture).expanduser() if args.fixture else DEFAULT_FIXTURE
    engine = "reference-cli" if getattr(args, "reference_cli", False) else args.engine
    outcome = run_contracts(
        fixture,
        root=Path(args.root).expanduser() if args.root else None,
        timeout=args.timeout,
        engine=engine,
    )
    if getattr(args, "json", False):
        print(outcome_json(outcome), flush=True)
    else:
        print(render_outcome(outcome), flush=True)
    return 0 if outcome.passed else 1


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "test-affected",
        help="Run declarative Nx affected dependency contract checks",
    )
    parser.add_argument(
        "--fixture",
        default="",
        help=f"Contract fixture JSON (default: {DEFAULT_FIXTURE})",
    )
    parser.add_argument("--root", default="", help="Workspace root (default: cwd)")
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help="Contract command timeout in seconds",
    )
    parser.add_argument(
        "--engine",
        choices=("evaluator", "reference-cli"),
        default="evaluator",
        help="Use the single-graph evaluator or the authoritative Nx CLI reference harness",
    )
    parser.add_argument(
        "--reference-cli",
        action="store_true",
        help="Shortcut for --engine reference-cli (diagnostic reference suite)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable outcome/metrics JSON instead of the text report",
    )
    parser.set_defaults(func=_cmd_test_affected)
