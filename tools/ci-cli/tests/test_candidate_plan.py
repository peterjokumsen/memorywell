from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from memwell_ci import candidate_plan, cli

BASE = "1" * 40
HEAD = "2" * 40
INCREMENTAL = "3" * 40
CUMULATIVE = "4" * 40
PROJECT_TAGS = {
    "web-dashboard": ["platform:angular"],
    "web-shell": ["platform:angular"],
    "web-capture": ["platform:angular"],
    "backends-bff": ["platform:dotnet"],
    "backends-bff-tests": ["platform:dotnet"],
    "backends-core": ["platform:dotnet"],
    "backends-workers": ["platform:dotnet"],
    "ci-cli": ["platform:tools"],
    "memwell-cli": ["platform:tools"],
    "infra": ["platform:bicep"],
}
DEFAULT_VALIDATION_TASKS = [
    ("web-dashboard", "build"),
    ("web-dashboard", "test:coverage"),
    ("backends-bff", "build"),
    ("backends-bff-tests", "test:coverage"),
    ("ci-cli", "test:coverage"),
    ("infra", "build"),
]
DEFAULT_ANGULAR_TASKS = [
    ("web-dashboard", "build"),
    ("web-dashboard", "e2e"),
    ("web-shell", "build"),
]
DEFAULT_DOTNET_TASKS = [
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


class FakePlanNx:
    def __init__(
        self,
        *,
        projects: list[str] | None = None,
        affected_projects: list[str] | None = None,
        affected_error: candidate_plan.CommandResult | None = None,
        validation_tasks: list[tuple[str, str]] | None = None,
        angular_tasks: list[tuple[str, str]] | None = None,
        dotnet_tasks: list[tuple[str, str]] | None = None,
        validation_error: candidate_plan.CommandResult | None = None,
        angular_error: candidate_plan.CommandResult | None = None,
        dotnet_error: candidate_plan.CommandResult | None = None,
        malformed_graphs: set[str] | None = None,
    ) -> None:
        self.projects = projects or ["web-dashboard", "backends-bff", "ci-cli"]
        self.affected_projects = affected_projects if affected_projects is not None else []
        self.affected_error = affected_error
        self.tasks = {
            "validation": DEFAULT_VALIDATION_TASKS
            if validation_tasks is None
            else validation_tasks,
            "angular": DEFAULT_ANGULAR_TASKS if angular_tasks is None else angular_tasks,
            "dotnet": DEFAULT_DOTNET_TASKS if dotnet_tasks is None else dotnet_tasks,
        }
        self.errors = {
            "validation": validation_error,
            "angular": angular_error,
            "dotnet": dotnet_error,
        }
        self.malformed_graphs = malformed_graphs or set()
        self.commands: list[list[str]] = []
        self.envs: list[dict[str, str]] = []

    def __call__(
        self,
        command: list[str],
        env: dict[str, str],
        timeout: int,
        cwd: Path,
    ) -> candidate_plan.CommandResult:
        self.commands.append(command)
        self.envs.append(env)
        if command[3:6] == ["show", "projects", "--json"]:
            return candidate_plan.CommandResult(0, json.dumps(self.projects))
        if command[3:5] == ["show", "projects"] and "--affected" in command:
            if self.affected_error:
                return self.affected_error
            return candidate_plan.CommandResult(0, json.dumps(self.affected_projects))
        if command[3] in {"affected", "run-many"}:
            targets, platform = command_targets(command)
            key = "validation"
            if "e2e" in targets:
                key = platform or "unknown"
            error = self.errors.get(key)
            if error:
                return error
            graph_path = Path(
                next(arg for arg in command if arg.startswith("--graph=")).split("=", 1)[1]
            )
            if key in self.malformed_graphs:
                graph_path.write_text("{not json", encoding="utf-8")
            else:
                graph_path.write_text(
                    json.dumps(graph_payload(self.tasks.get(key, []))), encoding="utf-8"
                )
            return candidate_plan.CommandResult(0, "")
        raise AssertionError(f"Unexpected command: {command}")


def pr_scope_lines() -> list[str]:
    return [
        "mode=affected",
        "reason=pr-cumulative",
        f"base={CUMULATIVE}",
        f"head={HEAD}",
        f"incremental_base={INCREMENTAL}",
        f"cumulative_base={CUMULATIVE}",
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


class CandidatePlanTests(unittest.TestCase):
    def test_affected_pr_plan_publishes_sorted_projects_and_e2e_applicability(self):
        runner = FakePlanNx(
            affected_projects=["web-dashboard", "backends-bff"],
            angular_tasks=DEFAULT_ANGULAR_TASKS,
            dotnet_tasks=[],
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "planned")
        self.assertEqual(
            plan["scope"],
            {
                "mode": "affected",
                "reason": "pr-cumulative",
                "base": CUMULATIVE,
                "head": HEAD,
                "incrementalBase": INCREMENTAL,
                "cumulativeBase": CUMULATIVE,
                "validationMode": "affected",
                "validationReason": "pr-cumulative",
            },
        )
        self.assertEqual(plan["affectedProjects"], ["backends-bff", "web-dashboard"])
        self.assertEqual(plan["affectedProjectCount"], 2)
        self.assertTrue(plan["affectedProjectsKnown"])
        self.assertEqual(plan["validation"]["status"], "planned")
        self.assertTrue(plan["validation"]["hasTasks"])
        self.assertTrue(plan["validation"]["hasDotnetTasks"])
        self.assertTrue(plan["validation"]["hasBicepTasks"])
        self.assertTrue(plan["validation"]["needsPythonCoverage"])
        self.assertEqual(plan["e2e"]["web"]["status"], "applicable")
        self.assertTrue(plan["e2e"]["web"]["applicable"])
        self.assertEqual(plan["e2e"]["bff"]["status"], "not-applicable-no-tasks")
        self.assertFalse(plan["e2e"]["bff"]["applicable"])
        self.assertFalse(plan["policy"]["mainCiE2eExcluded"])
        self.assertTrue(all(env.get("NX_NO_CLOUD") == "true" for env in runner.envs))
        outputs = output_map(plan, plan_file="ci-reports/ci-plan.json")
        self.assertEqual(outputs["scope_base"], CUMULATIVE)
        self.assertEqual(outputs["scope_head"], HEAD)
        self.assertEqual(outputs["scope_incremental_base"], INCREMENTAL)
        self.assertEqual(outputs["scope_cumulative_base"], CUMULATIVE)
        self.assertEqual(outputs["validation_mode"], "affected")
        self.assertEqual(outputs["validation_reason"], "pr-cumulative")
        self.assertEqual(outputs["affected_projects"], '["backends-bff","web-dashboard"]')
        self.assertEqual(outputs["affected_projects_known"], "true")
        self.assertEqual(outputs["affected_projects_truncated"], "false")
        self.assertEqual(outputs["has_dotnet_tasks"], "true")
        self.assertEqual(outputs["has_bicep_tasks"], "true")
        self.assertEqual(outputs["needs_python_coverage"], "true")
        self.assertEqual(outputs["has_web_e2e"], "true")
        self.assertEqual(outputs["web_e2e_status"], "applicable")
        self.assertEqual(outputs["has_bff_e2e"], "false")
        self.assertEqual(outputs["bff_e2e_status"], "not-applicable-no-tasks")
        self.assertEqual(outputs["plan_file"], "ci-reports/ci-plan.json")
        show_commands = [
            command for command in runner.commands if "--affected" in command
        ]
        self.assertTrue(any(f"--base={CUMULATIVE}" in command for command in show_commands))
        self.assertTrue(any(f"--head={HEAD}" in command for command in show_commands))
        self.assertTrue(
            any(
                "--exclude=*,!tag:platform:angular" in command
                for command in runner.commands
            )
        )

    def test_main_ci_skips_both_e2e_graph_plans_by_policy(self):
        scope_lines = [
            "mode=affected",
            "reason=direct-base",
            f"base={BASE}",
            f"head={HEAD}",
            f"incremental_base={BASE}",
            f"cumulative_base={BASE}",
        ]
        for event_name in ("push", "workflow_dispatch"):
            with self.subTest(event=event_name):
                runner = FakePlanNx(projects=["web-dashboard", "backends-bff", "ci-cli"])
                plan = build_plan(
                    runner,
                    event_name=event_name,
                    ref="refs/heads/main",
                    scope_lines=scope_lines,
                )
                self.assertEqual(plan["planStatus"], "full")
                self.assertEqual(plan["scope"]["mode"], "full")
                self.assertEqual(plan["scope"]["reason"], "main-or-manual-full")
                self.assertEqual(plan["scope"]["base"], "")
                self.assertEqual(plan["scope"]["head"], HEAD)
                self.assertEqual(plan["scope"]["validationMode"], "full")
                self.assertTrue(plan["policy"]["mainCiE2eExcluded"])
                for suite in ("web", "bff"):
                    self.assertFalse(plan["e2e"][suite]["applicable"])
                    self.assertEqual(
                        plan["e2e"][suite]["status"], "not-applicable-main-policy"
                    )
                    self.assertEqual(
                        plan["e2e"][suite]["reason"], "main-ci-e2e-excluded"
                    )
                outputs = output_map(plan)
                self.assertEqual(outputs["plan_status"], "full")
                self.assertEqual(outputs["e2e_policy"], "main-ci-e2e-excluded")
                self.assertEqual(outputs["has_web_e2e"], "false")
                self.assertEqual(outputs["has_bff_e2e"], "false")
                self.assertFalse(
                    any("e2e" in command for command in runner.commands),
                    runner.commands,
                )

    def test_non_main_dispatch_runs_full_conservative_e2e_plans(self):
        scope_lines = [
            "mode=affected",
            "reason=direct-base",
            f"base={BASE}",
            f"head={HEAD}",
            f"incremental_base={BASE}",
            f"cumulative_base={BASE}",
        ]
        runner = FakePlanNx(
            projects=["web-dashboard", "backends-bff", "ci-cli"],
            validation_tasks=DEFAULT_VALIDATION_TASKS,
            angular_tasks=DEFAULT_ANGULAR_TASKS,
            dotnet_tasks=DEFAULT_DOTNET_TASKS,
        )
        plan = build_plan(
            runner,
            event_name="workflow_dispatch",
            ref="refs/heads/feat/392-2-ci-planning",
            scope_lines=scope_lines,
        )
        self.assertEqual(plan["planStatus"], "full")
        self.assertEqual(plan["scope"]["validationMode"], "full")
        self.assertEqual(
            plan["affectedProjects"],
            ["backends-bff", "ci-cli", "web-dashboard"],
        )
        self.assertFalse(plan["policy"]["mainCiE2eExcluded"])
        self.assertEqual(plan["e2e"]["web"]["status"], "applicable")
        self.assertEqual(plan["e2e"]["bff"]["status"], "applicable")
        self.assertTrue(plan["e2e"]["web"]["applicable"])
        self.assertTrue(plan["e2e"]["bff"]["applicable"])
        self.assertFalse(any("--affected" in command for command in runner.commands if "show" in command))

    def test_merge_group_does_not_apply_main_policy(self):
        scope_lines = [
            "mode=affected",
            "reason=direct-base",
            f"base={BASE}",
            f"head={HEAD}",
            f"incremental_base={BASE}",
            f"cumulative_base={BASE}",
        ]
        runner = FakePlanNx(angular_tasks=[], dotnet_tasks=DEFAULT_DOTNET_TASKS)
        plan = build_plan(
            runner,
            event_name="merge_group",
            ref="refs/heads/main",
            scope_lines=scope_lines,
        )
        self.assertFalse(plan["policy"]["mainCiE2eExcluded"])
        self.assertEqual(plan["scope"]["validationMode"], "affected")
        self.assertEqual(plan["e2e"]["web"]["status"], "not-applicable-no-tasks")
        self.assertEqual(plan["e2e"]["bff"]["status"], "applicable")
        self.assertEqual(plan["planStatus"], "planned")

    def test_confirmed_empty_affected_plan(self):
        runner = FakePlanNx(
            affected_projects=[],
            validation_tasks=[],
            angular_tasks=[],
            dotnet_tasks=[],
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "empty")
        self.assertEqual(plan["validation"]["status"], "empty")
        self.assertFalse(plan["validation"]["hasTasks"])
        self.assertFalse(plan["validation"]["hasDotnetTasks"])
        self.assertFalse(plan["validation"]["hasBicepTasks"])
        self.assertFalse(plan["validation"]["needsPythonCoverage"])
        self.assertEqual(plan["e2e"]["web"]["status"], "not-applicable-no-tasks")
        self.assertEqual(plan["e2e"]["bff"]["status"], "not-applicable-no-tasks")
        outputs = output_map(plan)
        self.assertEqual(outputs["plan_status"], "empty")
        self.assertEqual(outputs["affected_projects"], "[]")
        self.assertEqual(outputs["affected_project_count"], "0")
        self.assertEqual(outputs["has_dotnet_tasks"], "false")
        self.assertEqual(outputs["has_web_e2e"], "false")
        self.assertEqual(outputs["has_bff_e2e"], "false")

    def test_validation_plan_failure_conservatively_runs_all_flags(self):
        runner = FakePlanNx(
            affected_projects=["ci-cli"],
            validation_error=candidate_plan.CommandResult(2, "", "nx graph boom"),
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["validation"]["status"], "conservative")
        self.assertTrue(plan["validation"]["conservative"])
        self.assertTrue(plan["validation"]["hasDotnetTasks"])
        self.assertTrue(plan["validation"]["hasBicepTasks"])
        self.assertTrue(plan["validation"]["needsPythonCoverage"])
        for suite in ("web", "bff"):
            self.assertTrue(plan["e2e"][suite]["applicable"])
            self.assertTrue(plan["e2e"][suite]["conservative"])
            self.assertEqual(
                plan["e2e"][suite]["status"], "conservative-applicable"
            )
        self.assertFalse(any("e2e" in command for command in runner.commands))
        outputs = output_map(plan)
        self.assertEqual(outputs["plan_status"], "conservative")
        self.assertEqual(outputs["validation_conservative"], "true")
        self.assertEqual(outputs["has_dotnet_tasks"], "true")
        self.assertEqual(outputs["has_web_e2e"], "true")
        self.assertEqual(outputs["has_bff_e2e"], "true")

    def test_one_e2e_plan_failure_marks_plan_conservative(self):
        runner = FakePlanNx(
            affected_projects=["web-dashboard", "backends-bff"],
            angular_error=candidate_plan.CommandResult(124, "", "", timed_out=True),
            dotnet_tasks=[],
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["validation"]["status"], "planned")
        self.assertTrue(plan["e2e"]["web"]["applicable"])
        self.assertEqual(plan["e2e"]["web"]["status"], "conservative-applicable")
        self.assertEqual(plan["e2e"]["bff"]["status"], "not-applicable-no-tasks")
        self.assertFalse(plan["e2e"]["bff"]["applicable"])

    def test_malformed_graph_fails_conservatively(self):
        runner = FakePlanNx(
            affected_projects=["ci-cli"],
            malformed_graphs={"validation"},
        )
        plan = build_plan(runner)
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["validation"]["status"], "conservative")
        self.assertEqual(plan["validation"]["reason"], "graph-unavailable")
        self.assertTrue(plan["validation"]["hasDotnetTasks"])

    def test_affected_project_query_failure_marks_projects_unknown(self):
        runner = FakePlanNx(
            affected_error=candidate_plan.CommandResult(2, "", "query failed"),
        )
        plan = build_plan(runner)
        self.assertFalse(plan["affectedProjectsKnown"])
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertEqual(plan["validation"]["status"], "conservative")
        self.assertEqual(plan["e2e"]["web"]["status"], "conservative-applicable")
        self.assertEqual(plan["e2e"]["bff"]["status"], "conservative-applicable")
        outputs = output_map(plan)
        self.assertEqual(outputs["affected_projects_known"], "false")
        self.assertEqual(outputs["affected_projects"], "[]")
        self.assertEqual(outputs["affected_project_count"], "0")
        self.assertEqual(outputs["plan_status"], "conservative")
        self.assertEqual(len(runner.commands), 1)

    def test_affected_project_query_malformed_marks_unknown(self):
        runner = FakePlanNx(
            affected_error=candidate_plan.CommandResult(0, "not-json"),
        )
        plan = build_plan(runner)
        self.assertFalse(plan["affectedProjectsKnown"])
        self.assertEqual(plan["planStatus"], "conservative")

    def test_main_policy_still_excludes_e2e_even_on_validation_failure(self):
        scope_lines = [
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
            scope_lines=scope_lines,
        )
        self.assertEqual(plan["planStatus"], "conservative")
        self.assertTrue(plan["validation"]["conservative"])
        self.assertFalse(plan["e2e"]["web"]["applicable"])
        self.assertEqual(plan["e2e"]["web"]["status"], "not-applicable-main-policy")
        self.assertEqual(plan["e2e"]["bff"]["status"], "not-applicable-main-policy")

    def test_job_outputs_bound_large_affected_project_lists(self):
        runner = FakePlanNx(
            affected_projects=["web-dashboard", "backends-bff"],
            angular_tasks=[],
            dotnet_tasks=[],
        )
        plan = build_plan(runner)
        bounded = output_map(plan, max_output_chars=10)
        self.assertEqual(bounded["affected_projects_truncated"], "true")
        self.assertEqual(bounded["affected_projects"], "[]")
        self.assertEqual(bounded["affected_projects_known"], "true")
        self.assertEqual(bounded["affected_project_count"], "2")
        normal = output_map(plan)
        self.assertEqual(normal["affected_projects_truncated"], "false")
        self.assertEqual(json.loads(normal["affected_projects"]), ["backends-bff", "web-dashboard"])

    def test_plan_file_is_valid_detailed_json(self):
        runner = FakePlanNx(affected_projects=["ci-cli"])
        plan = build_plan(runner)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "ci-plan.json"
            candidate_plan.write_plan_file(path, plan)
            loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["schemaVersion"], 1)
        self.assertEqual(loaded["planStatus"], "planned")
        self.assertEqual(loaded["affectedProjects"], ["ci-cli"])
        self.assertIn("diagnostic", loaded["validation"])
        self.assertIn("web", loaded["e2e"])

    def test_pre_resolved_scope_outputs_are_used_without_duplicate_git_resolution(self):
        runner = FakePlanNx(affected_projects=["ci-cli"])
        resolved = {
            "mode": "affected",
            "reason": "pr-cumulative",
            "base": CUMULATIVE,
            "head": HEAD,
            "incremental_base": INCREMENTAL,
            "cumulative_base": CUMULATIVE,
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
        self.assertEqual(plan["scope"]["base"], CUMULATIVE)
        self.assertEqual(plan["scope"]["incrementalBase"], INCREMENTAL)
        self.assertEqual(plan["scope"]["validationReason"], "pr-cumulative")
        outputs = output_map(plan)
        self.assertEqual(outputs["event_name"], "pull_request")
        self.assertEqual(outputs["event_ref"], "refs/pull/392/merge")
        self.assertEqual(outputs["scope_base"], CUMULATIVE)
        affected_queries = [
            command for command in runner.commands if "--affected" in command
        ]
        self.assertTrue(any(f"--base={CUMULATIVE}" in command for command in affected_queries))

    def test_incomplete_resolved_scope_falls_back_to_full_mode(self):
        runner = FakePlanNx(
            projects=["web-dashboard", "backends-bff", "ci-cli"],
            angular_tasks=DEFAULT_ANGULAR_TASKS,
            dotnet_tasks=DEFAULT_DOTNET_TASKS,
        )
        plan = candidate_plan.build_candidate_plan(
            event_name="workflow_dispatch",
            ref="refs/heads/feat/x",
            timeout=30,
            root=Path("/tmp"),
            runner=runner,
            resolved_scope={"mode": "", "reason": "", "head": HEAD},
        )
        self.assertEqual(plan["scope"]["mode"], "full")
        self.assertEqual(plan["scope"]["validationMode"], "full")
        self.assertEqual(plan["planStatus"], "full")
        self.assertTrue(plan["e2e"]["web"]["applicable"])
        self.assertTrue(plan["e2e"]["bff"]["applicable"])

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
