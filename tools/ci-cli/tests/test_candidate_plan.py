from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from memwell_ci import candidate_plan, cli, graph_evaluator

BASE = "1" * 40
HEAD = "2" * 40
INCREMENTAL = "3" * 40
CUMULATIVE = "4" * 40
PROJECT_TAGS = {
    "web-dashboard": ["platform:angular"],
    "web-shell": ["platform:angular"],
    "web-capture": ["platform:angular"],
    "backends-bff": ["platform:python"],
    "backends-bff": ["platform:python"],
    "backends-core": ["platform:python"],
    "backends-workers": ["platform:python"],
    "ci-cli": ["platform:tools"],
    "memwell-cli": ["platform:tools"],
    "infra": ["platform:bicep"],
}
DEFAULT_INCREMENTAL_TASKS = [
    ("web-dashboard", "lint"),
    ("web-dashboard", "build"),
    ("web-dashboard", "format:check"),
    ("backends-bff", "build"),
    ("ci-cli", "format:check"),
    ("infra", "build"),
]
DEFAULT_CUMULATIVE_TASKS = [
    ("web-dashboard", "test:coverage"),
    ("backends-bff", "test:coverage"),
    ("ci-cli", "test:coverage"),
]
DEFAULT_ANGULAR_TASKS = [
    ("web-dashboard", "build"),
    ("web-dashboard", "e2e"),
    ("web-shell", "build"),
]
DEFAULT_PYTHON_TASKS = [
    ("backends-bff", "build"),
    ("backends-bff", "e2e"),
    ("backends-core", "build"),
]


def graph_payload(tasks: list[tuple[str, str]]) -> dict:
    entries = {
        f"{project}:{target}": {
            "id": f"{project}:{target}",
            "target": {"project": project, "target": target},
            "projectRoot": project,
        }
        for project, target in tasks
    }
    projects = sorted({project for project, _target in tasks})
    nodes = {
        project: {
            "name": project,
            "type": "app",
            "data": {"tags": PROJECT_TAGS.get(project, [])},
        }
        for project in projects
    }
    return {
        "graph": {"nodes": nodes, "dependencies": {}},
        "tasks": {"roots": list(entries), "tasks": entries, "dependencies": {}},
    }


def command_targets(command: list[str]) -> tuple[list[str], str]:
    targets: list[str] = []
    if "-t" in command:
        index = command.index("-t") + 1
        while index < len(command) and not command[index].startswith("--"):
            targets.append(command[index])
            index += 1
    platform = ""
    for arg in command:
        if arg.startswith("--exclude=*,!tag:platform:"):
            platform = arg.rsplit(":", 1)[1]
        elif arg.startswith("--projects=tag:platform:"):
            platform = arg.rsplit(":", 1)[1]
    return targets, platform


def command_base_head(command: list[str]) -> tuple[str, str]:
    base = ""
    head = ""
    for arg in command:
        if arg.startswith("--base="):
            base = arg.split("=", 1)[1]
        elif arg.startswith("--head="):
            head = arg.split("=", 1)[1]
    return base, head


def _lookup(mapping: object, *keys: str):
    if isinstance(mapping, dict):
        for key in keys:
            if key in mapping:
                return mapping[key]
        return None
    return mapping


class FakePlanNx:
    def __init__(
        self,
        *,
        projects: list[str] | None = None,
        affected_projects: list[str] | dict[str, list[str]] | None = None,
        affected_error: candidate_plan.CommandResult | dict[str, candidate_plan.CommandResult] | None = None,
        incremental_validation_tasks: list[tuple[str, str]] | dict[str, list[tuple[str, str]]] | None = None,
        cumulative_validation_tasks: list[tuple[str, str]] | dict[str, list[tuple[str, str]]] | None = None,
        angular_tasks: list[tuple[str, str]] | dict[str, list[tuple[str, str]]] | None = None,
        python_tasks: list[tuple[str, str]] | dict[str, list[tuple[str, str]]] | None = None,
        incremental_validation_error: candidate_plan.CommandResult | dict[str, candidate_plan.CommandResult] | None = None,
        cumulative_validation_error: candidate_plan.CommandResult | dict[str, candidate_plan.CommandResult] | None = None,
        validation_error: candidate_plan.CommandResult | dict[str, candidate_plan.CommandResult] | None = None,
        angular_error: candidate_plan.CommandResult | dict[str, candidate_plan.CommandResult] | None = None,
        python_error: candidate_plan.CommandResult | dict[str, candidate_plan.CommandResult] | None = None,
        malformed_graphs: set[str] | None = None,
    ) -> None:
        self.projects = projects or ["web-dashboard", "backends-bff", "ci-cli"]
        self.affected_projects = (
            ["web-dashboard", "backends-bff"]
            if affected_projects is None
            else affected_projects
        )
        self.affected_error = affected_error
        self.incremental_validation_tasks = (
            DEFAULT_INCREMENTAL_TASKS
            if incremental_validation_tasks is None
            else incremental_validation_tasks
        )
        self.cumulative_validation_tasks = (
            DEFAULT_CUMULATIVE_TASKS
            if cumulative_validation_tasks is None
            else cumulative_validation_tasks
        )
        self.angular_tasks = (
            DEFAULT_ANGULAR_TASKS if angular_tasks is None else angular_tasks
        )
        self.python_tasks = (
            DEFAULT_PYTHON_TASKS if python_tasks is None else python_tasks
        )
        self.validation_errors = {
            "incremental": incremental_validation_error or validation_error,
            "cumulative": cumulative_validation_error or validation_error,
        }
        self.e2e_errors = {"angular": angular_error, "python": python_error}
        self.malformed_graphs = malformed_graphs or set()
        self.commands: list[list[str]] = []
        self.envs: list[dict[str, str]] = []

    def _projects_query(self, command: list[str]) -> candidate_plan.CommandResult:
        if "--affected" not in command:
            return candidate_plan.CommandResult(0, json.dumps(self.projects))
        base, _head = command_base_head(command)
        kind = "cumulative" if base == CUMULATIVE and CUMULATIVE != INCREMENTAL else "incremental"
        error = _lookup(self.affected_error, base, kind)
        if error is not None:
            return error
        projects = _lookup(self.affected_projects, base, kind)
        return candidate_plan.CommandResult(0, json.dumps(projects or []))

    def _e2e_tasks(
        self, base: str, kind: str, platform: str
    ) -> tuple[candidate_plan.CommandResult | None, object, str]:
        key = platform or "unknown"
        error = _lookup(self.e2e_errors.get(key), base, key, kind)
        if error is not None:
            return error, None, key
        source = self.angular_tasks if key == "angular" else self.python_tasks
        return None, _lookup(source, base, key), key

    def _validation_tasks(
        self, base: str, kind: str
    ) -> tuple[candidate_plan.CommandResult | None, object]:
        error = _lookup(self.validation_errors[kind], base, kind)
        if error is not None:
            return error, None
        source = (
            self.incremental_validation_tasks
            if kind == "incremental"
            else self.cumulative_validation_tasks
        )
        return None, _lookup(source, base, kind)

    def _write_graph(
        self, command: list[str], graph_key: str, tasks: object
    ) -> candidate_plan.CommandResult:
        graph_path = Path(
            next(arg for arg in command if arg.startswith("--graph=")).split("=", 1)[1]
        )
        if graph_key in self.malformed_graphs:
            graph_path.write_text("{not json", encoding="utf-8")
        else:
            graph_path.write_text(
                json.dumps(graph_payload(tasks or [])), encoding="utf-8"
            )
        return candidate_plan.CommandResult(0, "")

    def _graph_request(self, command: list[str]) -> candidate_plan.CommandResult:
        targets, platform = command_targets(command)
        base, _head = command_base_head(command)
        kind = "cumulative" if "test:coverage" in targets else "incremental"
        if "e2e" in targets:
            error, tasks, graph_key = self._e2e_tasks(base, kind, platform)
        else:
            error, tasks = self._validation_tasks(base, kind)
            graph_key = f"{kind}-validation"
        if error is not None:
            return error
        return self._write_graph(command, graph_key, tasks)

    def __call__(
        self,
        command: list[str],
        env: dict[str, str],
        timeout: int,
        cwd: Path,
    ) -> candidate_plan.CommandResult:
        self.commands.append(command)
        self.envs.append(env)
        if command[3:5] == ["show", "projects"] and "--json" in command:
            return self._projects_query(command)
        if command[3] in {"affected", "run-many"}:
            return self._graph_request(command)
        raise AssertionError(f"Unexpected command: {command}")


def pr_scope_lines(
    *,
    incremental_base: str = INCREMENTAL,
    cumulative_base: str = CUMULATIVE,
    reason: str = "pr-cumulative",
) -> list[str]:
    return [
        "mode=affected",
        f"reason={reason}",
        f"base={cumulative_base}",
        f"head={HEAD}",
        f"incremental_base={incremental_base}",
        f"cumulative_base={cumulative_base}",
        "incremental_reason=pr-incremental",
        f"cumulative_reason={reason}",
    ]


def build_plan(
    runner: FakePlanNx,
    *,
    event_name: str = "pull_request",
    base: str = BASE,
    head: str = HEAD,
    ref: str = "refs/pull/392/merge",
    scope_lines: list[str] | None = None,
) -> dict:
    with mock.patch.object(
        candidate_plan.scope, "resolve_scope", return_value=scope_lines or pr_scope_lines()
    ):
        return candidate_plan.build_candidate_plan(
            event_name=event_name,
            base_sha=base,
            head_sha=head,
            ref=ref,
            timeout=30,
            root=Path("/tmp"),
            runner=runner,
        )


def output_map(plan: dict, **kwargs: object) -> dict[str, str]:
    return dict(
        line.split("=", 1)
        for line in candidate_plan.job_output_lines(plan, **kwargs)  # type: ignore[arg-type]
    )


class FakeEvaluator:
    def __init__(
        self,
        *,
        error: str = "",
        malformed_task_for: str = "",
        mixed_platform_e2e: bool = False,
    ) -> None:
        self.error = error
        self.malformed_task_for = malformed_task_for
        self.mixed_platform_e2e = mixed_platform_e2e
        self.operations: list[list[dict]] = []
        self.kwargs: list[dict] = []

    def _e2e_tasks(self, query_id: str) -> tuple[list[dict], dict]:
        if query_id.endswith(".web"):
            return (
                [{"id": "web-dashboard:e2e", "project": "web-dashboard", "target": "e2e"}],
                {"web-dashboard": ["platform:angular"]},
            )
        if self.mixed_platform_e2e:
            return (
                [
                    {"id": "backends-bff:e2e", "project": "backends-bff", "target": "e2e"},
                    {"id": "web-shell:build", "project": "web-shell", "target": "build"},
                ],
                {
                    "backends-bff": ["platform:python"],
                    "web-shell": ["platform:angular"],
                },
            )
        return [], {}

    def _coverage_tasks(self) -> tuple[list[dict], dict]:
        return (
            [
                {
                    "id": "backends-bff:test:coverage",
                    "project": "backends-bff",
                    "target": "test:coverage",
                },
                {
                    "id": "web-dashboard:test:coverage",
                    "project": "web-dashboard",
                    "target": "test:coverage",
                },
            ],
            {
                "backends-bff": ["platform:python"],
                "web-dashboard": ["platform:angular"],
            },
        )

    def _default_tasks(self) -> tuple[list[dict], dict]:
        return (
            [
                {"id": "web-dashboard:build", "project": "web-dashboard", "target": "build"},
                {"id": "web-dashboard:lint", "project": "web-dashboard", "target": "lint"},
                {
                    "id": "web-dashboard:format:check",
                    "project": "web-dashboard",
                    "target": "format:check",
                },
            ],
            {"web-dashboard": ["platform:angular"]},
        )

    def _task_result(self, query_id: str, targets: list[str]) -> tuple[list[dict], dict]:
        if "e2e" in targets:
            return self._e2e_tasks(query_id)
        if "test:coverage" in targets:
            return self._coverage_tasks()
        return self._default_tasks()

    def _query_result(self, query: dict) -> dict:
        query_id = query["id"]
        if self.malformed_task_for == query_id:
            return {
                "id": query_id,
                "projects": ["web-dashboard"],
                "taskGraph": {"tasks": "bad"},
                "nodeTags": {},
                "error": None,
                "durationMs": 1.0,
            }
        targets = query.get("targets", [])
        if not targets:
            projects = ["ci-cli", "web-dashboard"] if query["mode"] == "full" else ["web-dashboard"]
            return {
                "id": query_id,
                "projects": projects,
                "taskGraph": None,
                "nodeTags": {},
                "error": None,
                "durationMs": 1.0,
            }
        tasks, tags = self._task_result(query_id, targets)
        return {
            "id": query_id,
            "projects": ["web-dashboard"],
            "taskGraph": {"tasks": tasks, "dependencies": [], "continuousDependencies": []},
            "nodeTags": tags,
            "error": None,
            "durationMs": 1.0,
        }

    def __call__(self, operations, **kwargs):
        self.operations.append(operations)
        self.kwargs.append(kwargs)
        if self.error:
            return graph_evaluator.EvaluationResponse(
                payload=None,
                duration_seconds=0.1,
                error=self.error,
                graph_initialization_count=1,
                nx_subprocess_count=0,
            )
        results = [self._query_result(query) for query in operations[0]["queries"]]
        return graph_evaluator.EvaluationResponse(
            payload={
                "schemaVersion": 1,
                "evaluator": {"name": "fake", "version": 1, "nxVersion": "24.1.1"},
                "metrics": {
                    "graphInitializationCount": 1,
                    "nxSubprocessCount": 0,
                    "graphInitializationMs": 25.0,
                },
                "operations": [{"kind": "queries", "results": results}],
            },
            duration_seconds=0.5,
            graph_initialization_count=1,
            nx_subprocess_count=0,
            nx_version="24.1.1",
        )


class CandidatePlanTests(unittest.TestCase):
    def _dual_plan_runner(self) -> FakePlanNx:
        return FakePlanNx(
            affected_projects={
                INCREMENTAL: ["web-dashboard"],
                CUMULATIVE: ["web-dashboard", "backends-bff"],
            },
            incremental_validation_tasks=[
                ("web-dashboard", "lint"),
                ("web-dashboard", "build"),
                ("web-dashboard", "format:check"),
            ],
            cumulative_validation_tasks=[
                ("backends-bff", "test:coverage"),
                ("web-dashboard", "test:coverage"),
            ],
            angular_tasks=DEFAULT_ANGULAR_TASKS,
            python_tasks=[],
        )

    def _assert_dual_plan_sections(self, plan: dict) -> None:
        self.assertEqual(plan["schemaVersion"], 2)
        self.assertEqual(plan["planStatus"], "planned")
        self.assertEqual(plan["scope"]["head"], HEAD)
        self.assertEqual(
            plan["scope"]["incremental"],
            {
                "mode": "affected",
                "base": INCREMENTAL,
                "head": HEAD,
                "reason": "pr-incremental",
                "status": "planned",
            },
        )
        self.assertEqual(
            plan["scope"]["cumulative"],
            {
                "mode": "affected",
                "base": CUMULATIVE,
                "head": HEAD,
                "reason": "pr-cumulative",
                "status": "planned",
            },
        )
        self.assertEqual(plan["incremental"]["affectedProjects"], ["web-dashboard"])
        self.assertEqual(
            plan["cumulative"]["affectedProjects"],
            ["backends-bff", "web-dashboard"],
        )
        self.assertEqual(plan["incremental"]["targets"], ["lint", "build", "format:check"])
        self.assertEqual(plan["cumulative"]["targets"], ["test:coverage"])
        self.assertFalse(plan["incremental"]["validation"]["hasPythonTasks"])
        self.assertTrue(plan["cumulative"]["validation"]["hasPythonTasks"])
        self.assertTrue(plan["cumulative"]["hasPythonTasks"])
        self.assertEqual(plan["incremental"]["e2e"]["web"]["status"], "applicable")
        self.assertEqual(
            plan["incremental"]["e2e"]["bff"]["status"], "not-applicable-no-tasks"
        )
        self.assertTrue(plan["comparison"]["available"])
        self.assertEqual(plan["comparison"]["cumulativeOnlyProjects"], ["backends-bff"])
        self.assertEqual(plan["comparison"]["overlapProjectCount"], 1)

    def _assert_dual_plan_outputs(self, outputs: dict[str, str]) -> None:
        expected = {
            "plan_schema_version": "2",
            "head": HEAD,
            "incremental_base": INCREMENTAL,
            "incremental_mode": "affected",
            "incremental_reason": "pr-incremental",
            "incremental_status": "planned",
            "incremental_affected_projects": '["web-dashboard"]',
            "incremental_affected_projects_known": "true",
            "incremental_affected_projects_truncated": "false",
            "incremental_affected_project_count": "1",
            "incremental_validation_task_count": "3",
            "incremental_validation_targets": "lint,build,format:check",
            "incremental_has_python_tasks": "false",
            "incremental_needs_python_backend": "false",
            "incremental_needs_python_lint": "false",
            "cumulative_base": CUMULATIVE,
            "cumulative_mode": "affected",
            "cumulative_reason": "pr-cumulative",
            "cumulative_status": "planned",
            "cumulative_affected_projects": '["backends-bff","web-dashboard"]',
            "cumulative_affected_projects_known": "true",
            "cumulative_affected_project_count": "2",
            "cumulative_validation_targets": "test:coverage",
            "cumulative_has_python_tasks": "true",
            "cumulative_needs_python_backend": "true",
            "cumulative_needs_python_lint": "false",
            "has_python_tasks": "true",
            "needs_python_backend": "true",
            "has_web_e2e": "true",
            "has_bff_e2e": "false",
            "needs_python_lint": "false",
            "plan_file": "ci-reports/ci-plan.json",
        }
        for key, value in expected.items():
            self.assertEqual(outputs[key], value, key)

    def _assert_dual_plan_commands(self, runner: FakePlanNx) -> None:
        self.assertTrue(all(env.get("NX_NO_CLOUD") == "true" for env in runner.envs))
        affected_queries = [
            command
            for command in runner.commands
            if "show" in command and "--affected" in command
        ]
        self.assertTrue(any(f"--base={INCREMENTAL}" in command for command in affected_queries))
        self.assertTrue(any(f"--base={CUMULATIVE}" in command for command in affected_queries))
        e2e_commands = [command for command in runner.commands if "e2e" in command]
        self.assertTrue(e2e_commands)
        for command in e2e_commands:
            base, head = command_base_head(command)
            self.assertEqual(base, INCREMENTAL)
            self.assertEqual(head, HEAD)

    def test_affected_pr_dual_plan_sorted_projects_outputs_and_e2e(self):
        runner = self._dual_plan_runner()
        plan = build_plan(runner)
        self._assert_dual_plan_sections(plan)
        outputs = output_map(plan, plan_file="ci-reports/ci-plan.json")
        self._assert_dual_plan_outputs(outputs)
        self._assert_dual_plan_commands(runner)

    def test_coincident_root_scopes_reuse_equivalent_project_query(self):
        runner = FakePlanNx(affected_projects=["web-dashboard", "backends-bff"])
        lines = pr_scope_lines(incremental_base=BASE, cumulative_base=BASE)
        plan = build_plan(runner, scope_lines=lines)
        affected_queries = [
            command
            for command in runner.commands
            if "show" in command and "--affected" in command
        ]
        self.assertEqual(len(affected_queries), 1)
        self.assertEqual(plan["scope"]["incremental"]["base"], BASE)
        self.assertEqual(plan["scope"]["cumulative"]["base"], BASE)
        self.assertEqual(
            plan["incremental"]["affectedProjects"],
            plan["cumulative"]["affectedProjects"],
        )
        self.assertEqual(plan["incremental"]["affectedProjects"], ["backends-bff", "web-dashboard"])
        self.assertEqual(plan["comparison"]["cumulativeOnlyProjectCount"], 0)
        self.assertEqual(plan["comparison"]["incrementalOnlyProjectCount"], 0)

    def test_child_stack_parent_only_python_change_cumulative_covers_python(self):
        runner = FakePlanNx(
            affected_projects={
                INCREMENTAL: ["web-dashboard"],
                CUMULATIVE: ["backends-bff", "web-dashboard"],
            },
            incremental_validation_tasks=[
                ("web-dashboard", "lint"),
                ("web-dashboard", "build"),
                ("web-dashboard", "format:check"),
            ],
            cumulative_validation_tasks=[
                ("backends-bff", "test:coverage"),
                ("web-dashboard", "test:coverage"),
            ],
            angular_tasks=[("web-dashboard", "e2e")],
            python_tasks=[],
        )
        plan = build_plan(runner)
        self.assertTrue(plan["cumulative"]["validation"]["hasPythonTasks"])
        self.assertTrue(plan["cumulative"]["hasPythonTasks"])
        self.assertFalse(plan["incremental"]["validation"]["hasPythonTasks"])
        self.assertTrue(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertFalse(plan["incremental"]["e2e"]["bff"]["applicable"])
        self.assertEqual(plan["comparison"]["cumulativeOnlyProjects"], ["backends-bff"])
        outputs = output_map(plan)
        self.assertEqual(outputs["incremental_has_python_tasks"], "false")
        self.assertEqual(outputs["cumulative_has_python_tasks"], "true")
        self.assertEqual(outputs["has_python_tasks"], "true")
        self.assertEqual(outputs["has_web_e2e"], "true")
        self.assertEqual(outputs["has_bff_e2e"], "false")

    def test_inverse_stack_incremental_python_web_parent_only_cumulative(self):
        runner = FakePlanNx(
            affected_projects={
                INCREMENTAL: ["backends-bff"],
                CUMULATIVE: ["backends-bff", "web-dashboard"],
            },
            incremental_validation_tasks=[
                ("backends-bff", "build"),
                ("backends-bff", "lint"),
            ],
            cumulative_validation_tasks=[
                ("backends-bff", "test:coverage"),
                ("web-dashboard", "test:coverage"),
            ],
            angular_tasks=[],
            python_tasks=[("backends-bff", "e2e")],
        )
        plan = build_plan(runner)
        self.assertEqual(plan["incremental"]["e2e"]["web"]["status"], "not-applicable-no-tasks")
        self.assertEqual(plan["incremental"]["e2e"]["bff"]["status"], "applicable")
        self.assertTrue(plan["incremental"]["validation"]["hasPythonTasks"])
        self.assertTrue(plan["cumulative"]["hasPythonTasks"])
        self.assertEqual(plan["comparison"]["cumulativeOnlyProjects"], ["web-dashboard"])
        outputs = output_map(plan)
        self.assertEqual(outputs["has_web_e2e"], "false")
        self.assertEqual(outputs["has_bff_e2e"], "true")
        self.assertEqual(outputs["cumulative_has_python_tasks"], "true")

    def test_verified_empty_child_diff_still_runs_cumulative_parent_coverage(self):
        runner = FakePlanNx(
            affected_projects={INCREMENTAL: [], CUMULATIVE: ["backends-bff"]},
            incremental_validation_tasks=[],
            cumulative_validation_tasks=[("backends-bff", "test:coverage")],
            angular_tasks=[],
            python_tasks=[],
        )
        plan = build_plan(runner)
        self.assertEqual(plan["incremental"]["status"], "empty")
        self.assertEqual(plan["incremental"]["validation"]["status"], "empty")
        self.assertEqual(plan["cumulative"]["status"], "planned")
        self.assertEqual(plan["cumulative"]["validation"]["status"], "planned")
        self.assertEqual(plan["planStatus"], "planned")
        self.assertEqual(plan["incremental"]["e2e"]["web"]["status"], "not-applicable-no-tasks")
        self.assertEqual(plan["incremental"]["e2e"]["bff"]["status"], "not-applicable-no-tasks")
        outputs = output_map(plan)
        self.assertEqual(outputs["incremental_status"], "empty")
        self.assertEqual(outputs["incremental_affected_projects"], "[]")
        self.assertEqual(outputs["incremental_affected_projects_known"], "true")
        self.assertEqual(outputs["incremental_affected_projects_truncated"], "false")
        self.assertEqual(outputs["cumulative_affected_project_count"], "1")
        self.assertEqual(outputs["cumulative_has_python_tasks"], "true")

    def test_both_scopes_verified_empty_plan_status_empty(self):
        runner = FakePlanNx(
            affected_projects={INCREMENTAL: [], CUMULATIVE: []},
            incremental_validation_tasks=[],
            cumulative_validation_tasks=[],
            angular_tasks=[],
            python_tasks=[],
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "empty")
        self.assertEqual(plan["scope"]["incremental"]["status"], "empty")
        self.assertEqual(plan["scope"]["cumulative"]["status"], "empty")
        self.assertEqual(plan["comparison"]["overlapProjectCount"], 0)

    def test_python_lint_task_sets_planned_tool_flags(self):
        runner = FakePlanNx(incremental_validation_tasks=[("ci-cli", "lint")])
        plan = build_plan(runner)
        self.assertTrue(plan["incremental"]["validation"]["needsPythonLint"])
        self.assertFalse(plan["cumulative"]["validation"]["needsPythonLint"])
        outputs = output_map(plan)
        self.assertEqual(outputs["incremental_needs_python_lint"], "true")
        self.assertEqual(outputs["cumulative_needs_python_lint"], "false")
        self.assertEqual(outputs["needs_python_lint"], "true")

    def test_shared_dependency_overlap_is_reported(self):
        runner = FakePlanNx(
            affected_projects={
                INCREMENTAL: ["backends-bff", "web-dashboard"],
                CUMULATIVE: ["backends-bff", "backends-core", "web-dashboard"],
            },
        )
        plan = build_plan(runner)
        comparison = plan["comparison"]
        self.assertTrue(comparison["available"])
        self.assertEqual(comparison["overlapProjectCount"], 2)
        self.assertEqual(comparison["cumulativeOnlyProjectCount"], 1)
        self.assertEqual(comparison["cumulativeOnlyProjects"], ["backends-core"])
        self.assertTrue(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertTrue(plan["incremental"]["e2e"]["bff"]["applicable"])

    def test_main_ci_skips_both_e2e_for_push_and_dispatch(self):
        full_lines = [
            "mode=full",
            "reason=main-or-manual-full",
            "base=",
            f"head={HEAD}",
            "incremental_base=",
            "cumulative_base=",
            "incremental_reason=main-or-manual-full",
            "cumulative_reason=main-or-manual-full",
        ]
        for event_name in ("push", "workflow_dispatch"):
            with self.subTest(event=event_name):
                runner = FakePlanNx(projects=["web-dashboard", "backends-bff", "ci-cli"])
                plan = build_plan(
                    runner,
                    event_name=event_name,
                    ref="refs/heads/main",
                    scope_lines=full_lines,
                )
                self.assertEqual(plan["planStatus"], "full")
                self.assertEqual(plan["scope"]["incremental"]["mode"], "full")
                self.assertEqual(plan["scope"]["cumulative"]["mode"], "full")
                self.assertEqual(plan["scope"]["incremental"]["base"], "")
                self.assertEqual(plan["scope"]["cumulative"]["base"], "")
                self.assertEqual(plan["scope"]["incremental"]["status"], "full")
                self.assertEqual(plan["scope"]["cumulative"]["status"], "full")
                self.assertTrue(plan["policy"]["mainCiE2eExcluded"])
                for suite in ("web", "bff"):
                    self.assertFalse(plan["incremental"]["e2e"][suite]["applicable"])
                    self.assertEqual(
                        plan["incremental"]["e2e"][suite]["status"],
                        "not-applicable-main-policy",
                    )
                    self.assertEqual(
                        plan["incremental"]["e2e"][suite]["reason"],
                        "main-ci-e2e-excluded",
                    )
                outputs = output_map(plan)
                self.assertEqual(outputs["plan_status"], "full")
                self.assertEqual(outputs["e2e_policy"], "main-ci-e2e-excluded")
                self.assertEqual(outputs["has_web_e2e"], "false")
                self.assertEqual(outputs["has_bff_e2e"], "false")
                self.assertFalse(
                    any("e2e" in command for command in runner.commands)
                )

    def test_main_push_affected_plan_uses_validated_ancestor_and_skips_e2e(self):
        lines = [
            "mode=affected",
            "reason=main-validated-ancestor",
            f"base={INCREMENTAL}",
            f"head={HEAD}",
            f"incremental_base={INCREMENTAL}",
            f"cumulative_base={INCREMENTAL}",
            "incremental_reason=main-validated-ancestor",
            "cumulative_reason=main-validated-ancestor",
        ]
        runner = FakePlanNx(
            affected_projects=["web-dashboard"],
            incremental_validation_tasks=[("web-dashboard", "lint")],
            cumulative_validation_tasks=[("web-dashboard", "test:coverage")],
        )
        plan = build_plan(
            runner,
            event_name="push",
            ref="refs/heads/main",
            scope_lines=lines,
        )
        self.assertEqual(plan["planStatus"], "planned")
        self.assertEqual(plan["scope"]["incremental"]["mode"], "affected")
        self.assertEqual(plan["scope"]["cumulative"]["mode"], "affected")
        self.assertEqual(plan["scope"]["incremental"]["base"], INCREMENTAL)
        self.assertEqual(plan["scope"]["cumulative"]["base"], INCREMENTAL)
        self.assertEqual(plan["scope"]["incremental"]["reason"], "main-validated-ancestor")
        self.assertTrue(plan["policy"]["mainCiE2eExcluded"])
        for suite in ("web", "bff"):
            self.assertFalse(plan["incremental"]["e2e"][suite]["applicable"])
            self.assertEqual(
                plan["incremental"]["e2e"][suite]["status"],
                "not-applicable-main-policy",
            )
        outputs = output_map(plan)
        self.assertEqual(outputs["incremental_mode"], "affected")
        self.assertEqual(outputs["incremental_base"], INCREMENTAL)
        self.assertEqual(outputs["cumulative_mode"], "affected")
        self.assertEqual(outputs["cumulative_base"], INCREMENTAL)
        self.assertEqual(outputs["e2e_policy"], "main-ci-e2e-excluded")
        self.assertEqual(outputs["has_web_e2e"], "false")
        affected_queries = [
            command
            for command in runner.commands
            if "show" in command and "--affected" in command
        ]
        self.assertTrue(affected_queries)
        self.assertTrue(
            all(f"--base={INCREMENTAL}" in command for command in affected_queries)
        )

    def test_non_main_dispatch_full_conservative_e2e_plans(self):
        lines = [
            "mode=full",
            "reason=main-or-manual-full",
            "base=",
            f"head={HEAD}",
            "incremental_base=",
            "cumulative_base=",
        ]
        runner = FakePlanNx(
            projects=["web-dashboard", "backends-bff", "ci-cli"],
            angular_tasks=DEFAULT_ANGULAR_TASKS,
            python_tasks=DEFAULT_PYTHON_TASKS,
        )
        plan = build_plan(
            runner,
            event_name="workflow_dispatch",
            ref="refs/heads/feat/392-2-ci-planning",
            scope_lines=lines,
        )
        self.assertEqual(plan["planStatus"], "full")
        self.assertEqual(plan["scope"]["incremental"]["mode"], "full")
        self.assertEqual(plan["scope"]["cumulative"]["mode"], "full")
        self.assertEqual(plan["incremental"]["affectedProjects"], ["backends-bff", "ci-cli", "web-dashboard"])
        self.assertFalse(plan["policy"]["mainCiE2eExcluded"])
        self.assertTrue(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertTrue(plan["incremental"]["e2e"]["bff"]["applicable"])
        self.assertFalse(
            any(
                "--affected" in command
                for command in runner.commands
                if "show" in command
            )
        )

    def test_merge_group_does_not_apply_main_policy(self):
        lines = pr_scope_lines(incremental_base=BASE, cumulative_base=BASE, reason="direct-base")
        runner = FakePlanNx(
            angular_tasks=[],
            python_tasks=DEFAULT_PYTHON_TASKS,
        )
        plan = build_plan(
            runner,
            event_name="merge_group",
            ref="refs/heads/main",
            scope_lines=lines,
        )
        self.assertFalse(plan["policy"]["mainCiE2eExcluded"])
        self.assertEqual(plan["scope"]["incremental"]["mode"], "affected")
        self.assertEqual(plan["incremental"]["e2e"]["web"]["status"], "not-applicable-no-tasks")
        self.assertEqual(plan["incremental"]["e2e"]["bff"]["status"], "applicable")
        self.assertEqual(plan["planStatus"], "planned")

    def test_incremental_validation_plan_failure_conservatively_runs_all_flags(self):
        runner = FakePlanNx(
            incremental_validation_error=candidate_plan.CommandResult(
                2, "", "nx graph boom"
            )
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["incremental"]["status"], "conservative")
        self.assertEqual(plan["incremental"]["validation"]["status"], "conservative")
        self.assertTrue(plan["incremental"]["validation"]["conservative"])
        self.assertTrue(plan["incremental"]["validation"]["hasPythonTasks"])
        self.assertTrue(plan["incremental"]["validation"]["hasBicepTasks"])
        self.assertTrue(plan["incremental"]["validation"]["needsPythonCoverage"])
        self.assertTrue(plan["incremental"]["validation"]["needsPythonLint"])
        self.assertEqual(plan["cumulative"]["status"], "planned")
        for suite in ("web", "bff"):
            self.assertTrue(plan["incremental"]["e2e"][suite]["applicable"])
            self.assertTrue(plan["incremental"]["e2e"][suite]["conservative"])
            self.assertEqual(
                plan["incremental"]["e2e"][suite]["status"],
                "conservative-applicable",
            )
        self.assertFalse(any("e2e" in command for command in runner.commands))
        outputs = output_map(plan)
        self.assertEqual(outputs["plan_status"], "conservative")
        self.assertEqual(outputs["incremental_validation_conservative"], "true")
        self.assertEqual(outputs["cumulative_validation_conservative"], "false")
        self.assertEqual(outputs["has_python_tasks"], "true")
        self.assertEqual(outputs["has_web_e2e"], "true")
        self.assertEqual(outputs["has_bff_e2e"], "true")

    def test_cumulative_validation_failure_marks_cumulative_and_top_conservative(self):
        runner = FakePlanNx(
            cumulative_validation_error=candidate_plan.CommandResult(
                2, "", "coverage graph boom"
            )
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["incremental"]["status"], "planned")
        self.assertEqual(plan["cumulative"]["status"], "conservative")
        self.assertEqual(plan["cumulative"]["validation"]["status"], "conservative")
        self.assertTrue(plan["cumulative"]["hasPythonTasks"])
        outputs = output_map(plan)
        self.assertEqual(outputs["incremental_validation_conservative"], "false")
        self.assertEqual(outputs["cumulative_validation_conservative"], "true")

    def test_one_e2e_plan_failure_marks_plan_conservative(self):
        runner = FakePlanNx(
            angular_error=candidate_plan.CommandResult(124, "", "", timed_out=True),
            python_tasks=[],
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["incremental"]["validation"]["status"], "planned")
        self.assertTrue(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertEqual(
            plan["incremental"]["e2e"]["web"]["status"], "conservative-applicable"
        )
        self.assertEqual(
            plan["incremental"]["e2e"]["bff"]["status"], "not-applicable-no-tasks"
        )
        self.assertFalse(plan["incremental"]["e2e"]["bff"]["applicable"])

    def test_malformed_graph_fails_conservatively(self):
        runner = FakePlanNx(
            affected_projects=["ci-cli"],
            malformed_graphs={"incremental-validation"},
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["incremental"]["validation"]["status"], "conservative")
        self.assertEqual(
            plan["incremental"]["validation"]["reason"], "graph-unavailable"
        )
        self.assertTrue(plan["incremental"]["validation"]["hasPythonTasks"])

    def test_incremental_project_query_failure_marks_unknown_not_empty(self):
        runner = FakePlanNx(
            affected_error={
                INCREMENTAL: candidate_plan.CommandResult(2, "", "query failed")
            },
        )
        plan = build_plan(runner)
        self.assertFalse(plan["incremental"]["affectedProjectsKnown"])
        self.assertEqual(plan["incremental"]["status"], "conservative")
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["incremental"]["validation"]["status"], "conservative")
        self.assertEqual(
            plan["incremental"]["e2e"]["web"]["status"], "conservative-applicable"
        )
        self.assertEqual(
            plan["incremental"]["e2e"]["bff"]["status"], "conservative-applicable"
        )
        outputs = output_map(plan)
        self.assertEqual(outputs["incremental_affected_projects_known"], "false")
        self.assertEqual(outputs["incremental_affected_projects"], "[]")
        self.assertEqual(outputs["incremental_affected_projects_truncated"], "false")
        self.assertEqual(outputs["incremental_affected_project_count"], "0")
        self.assertEqual(outputs["incremental_status"], "conservative")
        self.assertEqual(outputs["plan_status"], "conservative")
        self.assertEqual(outputs["cumulative_status"], "planned")
        # Failed incremental proof does not trigger validation/E2E graph queries.
        self.assertFalse(any("e2e" in command for command in runner.commands))

    def test_incremental_project_query_malformed_marks_unknown(self):
        runner = FakePlanNx(
            affected_error={
                INCREMENTAL: candidate_plan.CommandResult(0, "not-json")
            },
        )
        plan = build_plan(runner)
        self.assertFalse(plan["incremental"]["affectedProjectsKnown"])
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["incremental"]["status"], "conservative")

    def test_cumulative_project_query_failure_marks_cumulative_unknown_not_empty(self):
        runner = FakePlanNx(
            affected_error={
                CUMULATIVE: candidate_plan.CommandResult(2, "", "query failed")
            },
        )
        plan = build_plan(runner)
        self.assertTrue(plan["incremental"]["affectedProjectsKnown"])
        self.assertFalse(plan["cumulative"]["affectedProjectsKnown"])
        self.assertEqual(plan["incremental"]["status"], "planned")
        self.assertEqual(plan["cumulative"]["status"], "conservative")
        self.assertEqual(plan["planStatus"], "conservative")
        outputs = output_map(plan)
        self.assertEqual(outputs["cumulative_affected_projects_known"], "false")
        self.assertEqual(outputs["cumulative_affected_projects"], "[]")
        self.assertEqual(outputs["cumulative_affected_project_count"], "0")
        self.assertEqual(outputs["cumulative_status"], "conservative")
        self.assertEqual(outputs["cumulative_has_python_tasks"], "true")

    def test_main_policy_still_excludes_e2e_even_on_validation_failure(self):
        lines = [
            "mode=full",
            "reason=main-or-manual-full",
            "base=",
            f"head={HEAD}",
            "incremental_base=",
            "cumulative_base=",
        ]
        runner = FakePlanNx(
            projects=["ci-cli"],
            affected_error=candidate_plan.CommandResult(2, "", "failed"),
            validation_error=candidate_plan.CommandResult(2, "", "failed"),
        )
        plan = build_plan(
            runner,
            event_name="push",
            ref="refs/heads/main",
            scope_lines=lines,
        )
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertTrue(plan["incremental"]["validation"]["conservative"])
        self.assertTrue(plan["cumulative"]["validation"]["conservative"])
        self.assertFalse(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertEqual(
            plan["incremental"]["e2e"]["web"]["status"],
            "not-applicable-main-policy",
        )
        self.assertEqual(
            plan["incremental"]["e2e"]["bff"]["status"],
            "not-applicable-main-policy",
        )

    def test_job_outputs_bound_each_project_list_independently(self):
        runner = FakePlanNx(
            affected_projects={
                INCREMENTAL: ["ci-cli"],
                CUMULATIVE: ["web-dashboard", "backends-bff"],
            },
            angular_tasks=[],
            python_tasks=[],
        )
        plan = build_plan(runner)
        bounded = output_map(plan, max_output_chars=12)
        self.assertEqual(bounded["incremental_affected_projects_truncated"], "false")
        self.assertEqual(bounded["incremental_affected_projects"], '["ci-cli"]')
        self.assertEqual(bounded["cumulative_affected_projects_truncated"], "true")
        self.assertEqual(bounded["cumulative_affected_projects"], "[]")
        self.assertEqual(bounded["cumulative_affected_projects_known"], "true")
        self.assertEqual(bounded["cumulative_affected_project_count"], "2")
        normal = output_map(plan)
        self.assertEqual(normal["incremental_affected_projects_truncated"], "false")
        self.assertEqual(normal["cumulative_affected_projects_truncated"], "false")

    def test_plan_file_is_valid_detailed_v2_json(self):
        runner = FakePlanNx(affected_projects=["ci-cli"])
        plan = build_plan(runner)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "ci-plan.json"
            candidate_plan.write_plan_file(path, plan)
            loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["schemaVersion"], 2)
        self.assertEqual(loaded["planStatus"], "planned")
        self.assertNotIn("affectedProjects", loaded)
        self.assertEqual(loaded["incremental"]["affectedProjects"], ["ci-cli"])
        self.assertIn("validation", loaded["incremental"])
        self.assertIn("web", loaded["incremental"]["e2e"])
        self.assertIn("validation", loaded["cumulative"])
        self.assertIn("comparison", loaded)
        self.assertIn("scope", loaded)

    def test_pre_resolved_scope_outputs_are_used_without_duplicate_git_resolution(self):
        runner = FakePlanNx(affected_projects=["ci-cli"])
        resolved = {
            "mode": "affected",
            "reason": "pr-cumulative",
            "base": CUMULATIVE,
            "head": HEAD,
            "incremental_base": INCREMENTAL,
            "cumulative_base": CUMULATIVE,
            "incremental_reason": "pr-incremental",
            "cumulative_reason": "pr-cumulative",
            "validation_mode": "affected",
            "validation_reason": "pr-cumulative",
        }
        with mock.patch.object(
            candidate_plan.scope,
            "resolve_scope",
            side_effect=AssertionError("scope resolver should not run twice"),
        ):
            plan = candidate_plan.build_candidate_plan(
                event_name="pull_request",
                base_sha=BASE,
                head_sha=HEAD,
                ref="refs/pull/392/merge",
                timeout=30,
                root=Path("/tmp"),
                runner=runner,
                resolved_scope=resolved,
            )
        self.assertEqual(plan["scope"]["incremental"]["base"], INCREMENTAL)
        self.assertEqual(plan["scope"]["cumulative"]["base"], CUMULATIVE)
        self.assertEqual(plan["scope"]["incremental"]["reason"], "pr-incremental")
        self.assertEqual(plan["scope"]["cumulative"]["reason"], "pr-cumulative")
        outputs = output_map(plan)
        self.assertEqual(outputs["event_name"], "pull_request")
        self.assertEqual(outputs["event_ref"], "refs/pull/392/merge")
        self.assertEqual(outputs["head"], HEAD)
        self.assertEqual(outputs["incremental_base"], INCREMENTAL)
        self.assertEqual(outputs["cumulative_base"], CUMULATIVE)
        affected_queries = [
            command
            for command in runner.commands
            if "show" in command and "--affected" in command
        ]
        self.assertTrue(
            any(f"--base={INCREMENTAL}" in command for command in affected_queries)
        )
        self.assertTrue(
            any(f"--base={CUMULATIVE}" in command for command in affected_queries)
        )

    def test_incomplete_resolved_scope_falls_back_to_full_mode(self):
        runner = FakePlanNx(
            projects=["web-dashboard", "backends-bff", "ci-cli"],
            angular_tasks=DEFAULT_ANGULAR_TASKS,
            python_tasks=DEFAULT_PYTHON_TASKS,
        )
        plan = candidate_plan.build_candidate_plan(
            event_name="workflow_dispatch",
            ref="refs/heads/feat/x",
            timeout=30,
            root=Path("/tmp"),
            runner=runner,
            resolved_scope={"mode": "", "reason": "", "head": HEAD},
        )
        self.assertEqual(plan["scope"]["incremental"]["mode"], "full")
        self.assertEqual(plan["scope"]["cumulative"]["mode"], "full")
        self.assertEqual(plan["planStatus"], "full")
        self.assertTrue(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertTrue(plan["incremental"]["e2e"]["bff"]["applicable"])

    def test_shallow_history_fallback_uses_full_scope_for_both(self):
        lines = [
            "mode=full",
            "reason=shallow-history",
            "base=",
            f"head={HEAD}",
            "incremental_base=",
            "cumulative_base=",
        ]
        runner = FakePlanNx(
            projects=["web-dashboard"],
            incremental_validation_tasks=[("web-dashboard", "build")],
            cumulative_validation_tasks=[("web-dashboard", "test:coverage")],
        )
        plan = build_plan(runner, scope_lines=lines)
        self.assertEqual(plan["planStatus"], "full")
        self.assertEqual(plan["scope"]["incremental"]["mode"], "full")
        self.assertEqual(plan["scope"]["cumulative"]["mode"], "full")
        self.assertEqual(plan["scope"]["incremental"]["reason"], "shallow-history")
        self.assertEqual(plan["scope"]["cumulative"]["reason"], "shallow-history")
        self.assertEqual(plan["scope"]["incremental"]["base"], "")
        self.assertEqual(plan["scope"]["cumulative"]["base"], "")

    def test_evaluator_engine_batches_dual_scope_queries_with_one_graph(self):
        evaluator = FakeEvaluator()
        resolved = {
            "mode": "affected",
            "reason": "pr-cumulative",
            "base": BASE,
            "head": HEAD,
            "incremental_base": BASE,
            "cumulative_base": BASE,
            "incremental_reason": "pr-incremental",
            "cumulative_reason": "pr-cumulative",
            "validation_mode": "affected",
            "validation_reason": "pr-cumulative",
        }
        plan = candidate_plan.build_candidate_plan(
            event_name="pull_request",
            base_sha=BASE,
            head_sha=HEAD,
            ref="refs/pull/413/merge",
            timeout=30,
            root=Path("/tmp"),
            resolved_scope=resolved,
            engine="evaluator",
            evaluator=evaluator,
        )
        self.assertEqual(len(evaluator.operations), 1)
        queries = evaluator.operations[0][0]["queries"]
        project_queries = [query for query in queries if "targets" not in query]
        self.assertEqual(len(project_queries), 1)
        self.assertEqual(plan["planStatus"], "planned")
        self.assertEqual(plan["incremental"]["affectedProjects"], ["web-dashboard"])
        self.assertEqual(plan["cumulative"]["affectedProjects"], ["web-dashboard"])
        self.assertTrue(plan["cumulative"]["hasPythonTasks"])
        self.assertEqual(plan["incremental"]["e2e"]["web"]["status"], "applicable")
        self.assertEqual(
            plan["incremental"]["e2e"]["bff"]["status"], "not-applicable-no-tasks"
        )
        self.assertEqual(plan["evaluation"]["engine"], "evaluator")
        self.assertEqual(plan["evaluation"]["graphInitializationCount"], 1)
        self.assertEqual(plan["evaluation"]["nxSubprocessCount"], 0)
        self.assertEqual(plan["evaluation"]["queryCount"], 5)
        self.assertEqual(evaluator.kwargs[0]["root"], Path("/tmp"))

    def test_evaluator_e2e_filters_dependency_tasks_to_the_suite_platform(self):
        evaluator = FakeEvaluator(mixed_platform_e2e=True)
        resolved = {
            "mode": "affected",
            "reason": "pr-cumulative",
            "base": BASE,
            "head": HEAD,
            "incremental_base": BASE,
            "cumulative_base": BASE,
            "incremental_reason": "pr-incremental",
            "cumulative_reason": "pr-cumulative",
            "validation_mode": "affected",
            "validation_reason": "pr-cumulative",
        }
        plan = candidate_plan.build_candidate_plan(
            event_name="pull_request",
            base_sha=BASE,
            head_sha=HEAD,
            ref="refs/pull/413/merge",
            timeout=30,
            root=Path("/tmp"),
            resolved_scope=resolved,
            engine="evaluator",
            evaluator=evaluator,
        )
        bff = plan["incremental"]["e2e"]["bff"]
        self.assertEqual(bff["status"], "applicable")
        self.assertEqual(bff["projects"], ["backends-bff"])
        self.assertEqual(bff["taskCount"], 1)

    def test_evaluator_failure_falls_back_conservatively_not_unaffected(self):
        evaluator = FakeEvaluator(error="incompatible-nx-api: missing filterAffected")
        plan = candidate_plan.build_candidate_plan(
            event_name="pull_request",
            base_sha=BASE,
            head_sha=HEAD,
            ref="refs/pull/413/merge",
            timeout=30,
            root=Path("/tmp"),
            resolved_scope={
                "mode": "affected",
                "reason": "pr-cumulative",
                "head": HEAD,
                "incremental_base": INCREMENTAL,
                "cumulative_base": CUMULATIVE,
                "incremental_reason": "pr-incremental",
                "cumulative_reason": "pr-cumulative",
            },
            engine="evaluator",
            evaluator=evaluator,
        )
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertFalse(plan["incremental"]["affectedProjectsKnown"])
        self.assertFalse(plan["cumulative"]["affectedProjectsKnown"])
        self.assertTrue(plan["incremental"]["validation"]["conservative"])
        self.assertTrue(plan["cumulative"]["validation"]["conservative"])
        self.assertTrue(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertTrue(plan["incremental"]["e2e"]["bff"]["applicable"])
        self.assertTrue(plan["cumulative"]["hasPythonTasks"])
        self.assertIn("incompatible-nx-api", plan["evaluation"]["error"])
        outputs = output_map(plan)
        self.assertEqual(outputs["plan_status"], "conservative")
        self.assertEqual(outputs["incremental_affected_projects_known"], "false")
        self.assertEqual(outputs["cumulative_affected_projects_known"], "false")
        self.assertEqual(outputs["has_web_e2e"], "true")
        self.assertEqual(outputs["has_bff_e2e"], "true")

    def test_evaluator_malformed_query_result_fails_closed_per_scope(self):
        evaluator = FakeEvaluator(malformed_task_for="cumulative.plan")
        plan = candidate_plan.build_candidate_plan(
            event_name="pull_request",
            base_sha=BASE,
            head_sha=HEAD,
            ref="refs/pull/413/merge",
            timeout=30,
            root=Path("/tmp"),
            resolved_scope={
                "mode": "affected",
                "reason": "pr-cumulative",
                "head": HEAD,
                "incremental_base": INCREMENTAL,
                "cumulative_base": CUMULATIVE,
                "incremental_reason": "pr-incremental",
                "cumulative_reason": "pr-cumulative",
            },
            engine="evaluator",
            evaluator=evaluator,
        )
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["incremental"]["status"], "planned")
        self.assertEqual(plan["cumulative"]["status"], "conservative")
        self.assertEqual(plan["cumulative"]["validation"]["status"], "conservative")
        self.assertIn("malformed-evaluator-response", plan["cumulative"]["validation"]["diagnostic"])

    def test_cli_writes_plan_and_emits_github_outputs(self):
        runner = FakePlanNx(affected_projects=["ci-cli"])
        plan = build_plan(runner)
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "ci-plan.json"
            output = io.StringIO()
            with mock.patch.object(candidate_plan, "build_candidate_plan", return_value=plan):
                with redirect_stdout(output):
                    code = cli.main(
                        [
                            "candidate-plan",
                            "--event-name",
                            "push",
                            "--ref",
                            "refs/heads/main",
                            "--plan-file",
                            str(plan_path),
                        ]
                    )
            self.assertEqual(code, 0)
            lines = output.getvalue().splitlines()
            outputs = dict(line.split("=", 1) for line in lines if "=" in line)
            self.assertEqual(outputs["plan_status"], "planned")
            self.assertEqual(outputs["plan_file"], str(plan_path))
            self.assertIn("incremental_affected_projects", outputs)
            self.assertIn("cumulative_affected_projects", outputs)
            self.assertTrue(plan_path.is_file())

    def test_cli_requires_event_name(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(["candidate-plan"])
        self.assertEqual(code, 2)
        self.assertIn("requires --event-name", output.getvalue())

    def test_main_ci_policy_detection(self):
        for event, ref, expected in [
            ("push", "refs/heads/main", True),
            ("workflow_dispatch", "refs/heads/main", True),
            ("push", "refs/heads/feat/x", False),
            ("workflow_dispatch", "main", True),
            ("pull_request", "refs/heads/main", False),
            ("merge_group", "refs/heads/main", False),
            ("push", "", False),
        ]:
            with self.subTest(event=event, ref=ref):
                self.assertIs(candidate_plan.is_main_ci_policy(event, ref), expected)


if __name__ == "__main__":
    unittest.main()
