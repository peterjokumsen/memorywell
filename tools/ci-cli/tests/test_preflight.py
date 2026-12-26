from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memwell_ci import preflight


def graph_payload(tasks: dict, nodes: dict) -> dict:
    return {
        "graph": {"nodes": nodes, "dependencies": {}},
        "tasks": {"roots": list(tasks), "tasks": tasks, "dependencies": {}},
    }


def node(*tags: str) -> dict:
    return {"name": "node", "type": "app", "data": {"tags": list(tags)}}


def task(project: str, target: str) -> dict:
    return {
        "id": f"{project}:{target}",
        "target": {"project": project, "target": target},
        "projectRoot": project,
    }


class PlanCommandTests(unittest.TestCase):
    def test_build_command_for_affected_and_full_platform_filters(self):
        graph = Path("/tmp/graph.json")
        affected = preflight.build_plan_command(
            "affected", "base", "head", ("e2e",), "angular", graph
        )
        self.assertEqual(
            affected,
            [
                "pnpm",
                "exec",
                "nx",
                "affected",
                "-t",
                "e2e",
                "--base=base",
                "--head=head",
                "--exclude=*,!tag:platform:angular",
                "--graph=/tmp/graph.json",
                "--skipSync",
            ],
        )
        full = preflight.build_plan_command(
            "full", "", "", ("lint", "build"), "python", graph
        )
        self.assertIn("run-many", full)
        self.assertIn("--projects=tag:platform:python", full)
        self.assertNotIn("affected", full)
        with self.assertRaises(preflight.PreflightError):
            preflight.build_plan_command("affected", "", "", ("e2e",), "", graph)
        with self.assertRaises(preflight.PreflightError):
            preflight.build_plan_command("weird", "a", "b", ("e2e",), "", graph)
        with self.assertRaises(preflight.PreflightError):
            preflight.build_plan_command("full", "", "", (), "", graph)

    def test_split_targets_normalizes_and_deduplicates(self):
        self.assertEqual(
            preflight.split_targets("lint, build test:coverage,lint"),
            ("lint", "build", "test:coverage"),
        )


class TaskGraphSummaryTests(unittest.TestCase):
    def test_summary_derives_projects_platforms_and_tool_needs(self):
        payload = graph_payload(
            {
                "web:build": task("web", "build"),
                "web:test:coverage": task("web", "test:coverage"),
                "backends-bff:lint": task("backends-bff", "lint"),
                "backends-bff:test:coverage": task("backends-bff", "test:coverage"),
                "ci-cli:test:coverage": task("ci-cli", "test:coverage"),
            },
            {
                "web": node("platform:angular", "scope:web"),
                "backends-bff": node("platform:python"),
                "ci-cli": node("platform:tools"),
            },
        )
        outcome = preflight.summarize_task_graph(payload, mode="affected")
        self.assertTrue(outcome.has_tasks)
        self.assertFalse(outcome.conservative)
        self.assertEqual(outcome.task_count, 5)
        self.assertEqual(outcome.projects, ("backends-bff", "ci-cli", "web"))
        self.assertEqual(
            outcome.platforms, ("platform:angular", "platform:python", "platform:tools")
        )
        self.assertEqual(outcome.targets, ("build", "lint", "test:coverage"))
        self.assertTrue(outcome.has_python_tasks)
        self.assertFalse(outcome.has_bicep_tasks)
        self.assertTrue(outcome.needs_python_backend)
        self.assertTrue(outcome.needs_python_coverage)
        self.assertTrue(outcome.needs_python_lint)
        lines = dict(line.split("=", 1) for line in preflight.output_lines(outcome))
        self.assertEqual(lines["has_tasks"], "true")
        self.assertEqual(lines["has_python_tasks"], "true")
        self.assertEqual(lines["has_bicep_tasks"], "false")
        self.assertEqual(lines["needs_python_backend"], "true")
        self.assertEqual(lines["needs_python_coverage"], "true")
        self.assertEqual(lines["needs_python_lint"], "true")

    def test_python_lint_task_sets_conditional_lint_need(self):
        payload = graph_payload(
            {"ci-cli:lint": task("ci-cli", "lint")},
            {"ci-cli": node("platform:tools")},
        )
        outcome = preflight.summarize_task_graph(payload, mode="affected")
        self.assertTrue(outcome.needs_python_lint)
        self.assertFalse(outcome.needs_python_coverage)
        self.assertFalse(outcome.needs_python_backend)
        self.assertFalse(outcome.has_python_tasks)
        lines = dict(line.split("=", 1) for line in preflight.output_lines(outcome))
        self.assertEqual(lines["needs_python_lint"], "true")
        self.assertEqual(lines["needs_python_coverage"], "false")
        self.assertEqual(lines["needs_python_backend"], "false")

    def test_backend_python_targets_set_backend_and_tool_needs(self):
        payload = graph_payload(
            {
                "backends-core:build": task("backends-core", "build"),
                "backends-core:test:coverage": task("backends-core", "test:coverage"),
            },
            {"backends-core": node("platform:python")},
        )
        outcome = preflight.summarize_task_graph(payload, mode="affected")
        self.assertTrue(outcome.has_python_tasks)
        self.assertTrue(outcome.needs_python_backend)
        self.assertTrue(outcome.needs_python_coverage)
        self.assertFalse(outcome.needs_python_lint)
        self.assertEqual(outcome.projects, ("backends-core",))

    def test_bicep_tasks_are_detected_for_conditional_setup(self):
        payload = graph_payload(
            {"infra:build": task("infra", "build")},
            {"infra": node("platform:bicep", "scope:infra")},
        )
        outcome = preflight.summarize_task_graph(payload, mode="affected")
        self.assertTrue(outcome.has_bicep_tasks)
        self.assertFalse(outcome.has_python_tasks)
        self.assertFalse(outcome.needs_python_backend)
        lines = dict(line.split("=", 1) for line in preflight.output_lines(outcome))
        self.assertEqual(lines["has_bicep_tasks"], "true")
        conservative = preflight._conservative_outcome("affected", "plan-failed", "x")
        self.assertTrue(conservative.has_bicep_tasks)

    def test_platform_filter_and_empty_graph(self):
        payload = graph_payload(
            {"web:build": task("web", "build")},
            {"web": node("platform:angular"), "bff": node("platform:python")},
        )
        angular = preflight.summarize_task_graph(
            payload, mode="affected", platform="angular"
        )
        self.assertTrue(angular.has_tasks)
        self.assertEqual(angular.projects, ("web",))
        self.assertFalse(angular.has_python_tasks)
        self.assertFalse(angular.needs_python_coverage)
        python = preflight.summarize_task_graph(
            payload, mode="affected", platform="python"
        )
        self.assertFalse(python.has_tasks)
        self.assertEqual(python.reason, "no-tasks")
        empty = preflight.summarize_task_graph(
            graph_payload({}, {"web": node("platform:angular")}), mode="affected"
        )
        self.assertFalse(empty.has_tasks)
        self.assertEqual(empty.reason, "no-tasks")

    def test_malformed_graph_falls_back_conservatively(self):
        for payload in (None, {}, {"tasks": []}, graph_payload({"x": {}}, {})):
            outcome = preflight.summarize_task_graph(payload, mode="affected")
            self.assertTrue(outcome.has_tasks)
            self.assertTrue(outcome.conservative)
            self.assertTrue(outcome.has_python_tasks)
            self.assertTrue(outcome.has_bicep_tasks)
            self.assertTrue(outcome.needs_python_backend)
            self.assertTrue(outcome.needs_python_coverage)
            self.assertTrue(outcome.needs_python_lint)
            self.assertIn(outcome.reason, {"invalid-graph"})

    def test_plan_reports_plan_failure_graph_error_and_conservative_runner_failure(self):
        def failing_runner(args, env, timeout):
            self.assertEqual(env["NX_NO_CLOUD"], "true")
            return 2, "nx graph boom"

        outcome = preflight.plan_tasks(
            mode="affected",
            base="a" * 40,
            head="b" * 40,
            platform="angular",
            runner=failing_runner,
        )
        self.assertTrue(outcome.has_tasks)
        self.assertTrue(outcome.conservative)
        self.assertEqual(outcome.reason, "plan-failed")

        def bad_graph_runner(args, env, timeout):
            graph_arg = next(arg for arg in args if arg.startswith("--graph="))
            Path(graph_arg.split("=", 1)[1]).write_text("{not json", encoding="utf-8")
            return 0, ""

        outcome = preflight.plan_tasks(
            mode="full", targets=("e2e",), runner=bad_graph_runner
        )
        self.assertTrue(outcome.conservative)
        self.assertEqual(outcome.reason, "graph-unavailable")

    def test_plan_reads_graph_and_removes_temporary_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            captured: dict[str, object] = {}

            def runner(args, env, timeout):
                graph_arg = next(arg for arg in args if arg.startswith("--graph="))
                graph_path = Path(graph_arg.split("=", 1)[1])
                captured["graph_path"] = graph_path
                graph_path.write_text(
                    json.dumps(
                        graph_payload(
                            {"web:e2e": task("web", "e2e")},
                            {"web": node("platform:angular")},
                        )
                    ),
                    encoding="utf-8",
                )
                return 0, "Nx JSON output created"

            outcome = preflight.plan_tasks(
                mode="affected",
                base="base",
                head="head",
                targets=("e2e",),
                platform="angular",
                root=root,
                runner=runner,
            )
            self.assertTrue(outcome.has_tasks)
            self.assertEqual(outcome.reason, "planned")
            self.assertEqual(outcome.projects, ("web",))
            self.assertFalse(Path(captured["graph_path"]).exists())

    def test_cli_handler_prints_contract_and_warns_on_conservative(self):
        class Args:
            mode = "affected"
            base = "a"
            head = "b"
            targets = "e2e"
            platform = "angular"
            timeout = 30

        conservative = preflight._conservative_outcome(
            "affected", "plan-failed", "graph failed"
        )
        with mock.patch.object(preflight, "plan_tasks", return_value=conservative):
            from contextlib import redirect_stdout

            import io

            output = io.StringIO()
            with redirect_stdout(output):
                code = preflight._cmd_plan(Args())
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn("::warning::Nx preflight was conservative", text)
        self.assertIn("has_tasks=true", text)


if __name__ == "__main__":
    unittest.main()
