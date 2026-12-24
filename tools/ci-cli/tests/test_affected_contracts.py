from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from memwell_ci import affected_contracts, cli, command_runner

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURE = affected_contracts.DEFAULT_FIXTURE


def fixture_payload(cases: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schemaVersion": 1, "cases": cases}


def simple_case(**overrides: Any) -> dict[str, Any]:
    case: dict[str, Any] = {
        "id": "case",
        "files": ["src/a.ts"],
        "requiredProjects": ["web"],
    }
    case.update(overrides)
    return case


def graph_payload(tasks: list[tuple[str, str]]) -> dict[str, Any]:
    entries = {
        f"{project}:{target}": {
            "id": f"{project}:{target}",
            "target": {"project": project, "target": target},
        }
        for project, target in tasks
    }
    return {
        "graph": {"nodes": {}, "dependencies": {}},
        "tasks": {"roots": list(entries), "tasks": entries, "dependencies": {}},
    }


class FakeNx:
    def __init__(
        self,
        *,
        projects: list[str] | None = None,
        targets: dict[str, list[str]] | None = None,
        selections: dict[str, Any] | None = None,
        graph_tasks: dict[str, list[tuple[str, str]]] | None = None,
        project_query: affected_contracts.CommandResult | None = None,
        graph_query: affected_contracts.CommandResult | None = None,
    ) -> None:
        self.projects = projects or ["web", "other"]
        self.targets = targets or {"web": ["build", "test:coverage"], "other": ["build"]}
        self.selections = selections or {}
        self.graph_tasks = graph_tasks or {}
        self.project_query = project_query
        self.graph_query = graph_query
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []

    def __call__(
        self,
        command: list[str],
        env: dict[str, str],
        timeout: int,
        cwd: Path,
    ) -> affected_contracts.CommandResult:
        self.calls.append(command)
        self.envs.append(env)
        if command[3:] == ["show", "projects", "--json"]:
            if self.project_query:
                return self.project_query
            return affected_contracts.CommandResult(0, json.dumps(self.projects))
        if command[3] == "graph":
            if self.graph_query:
                return self.graph_query
            path = Path(next(arg for arg in command if arg.startswith("--file=")).split("=", 1)[1])
            nodes = {
                name: {"data": {"targets": {target: {} for target in names}}}
                for name, names in self.targets.items()
            }
            path.write_text(json.dumps({"graph": {"nodes": nodes}}), encoding="utf-8")
            return affected_contracts.CommandResult(0, "")
        if command[3:5] == ["show", "projects"]:
            files = next(arg for arg in command if arg.startswith("--files=")).split("=", 1)[1]
            outcome = self.selections.get(files, [])
            if isinstance(outcome, affected_contracts.CommandResult):
                return outcome
            return affected_contracts.CommandResult(0, json.dumps(outcome))
        if command[3] == "affected":
            files = next(arg for arg in command if arg.startswith("--files=")).split("=", 1)[1]
            graph_arg = next(arg for arg in command if arg.startswith("--graph="))
            Path(graph_arg.split("=", 1)[1]).write_text(
                json.dumps(graph_payload(self.graph_tasks.get(files, []))),
                encoding="utf-8",
            )
            return affected_contracts.CommandResult(0, "")
        raise AssertionError(f"Unexpected command: {command}")


class FixtureSchemaTests(unittest.TestCase):
    def test_valid_fixture_and_unknown_fields(self):
        payload = fixture_payload([simple_case(), simple_case(id="noop", files=["docs/a.md"], requiredProjects=[], expectNoProjects=True)])
        cases, errors = affected_contracts.validate_fixture_payload(
            payload, {"src/a.ts", "docs/a.md"}
        )
        self.assertEqual(errors, ())
        self.assertEqual(len(cases), 2)
        self.assertTrue(cases[1].expect_no_projects)
        self.assertEqual(cases[1].required_projects, ())

    def test_schema_rejects_malformed_cases(self):
        tracked = {"src/a.ts", "src/b.ts"}
        bad_payloads = [
            (None, "root must be a JSON object"),
            ({"schemaVersion": 2, "cases": [simple_case()]}, "schemaVersion must be 1"),
            ({"schemaVersion": 1, "cases": [], "extra": 1}, "unknown field"),
            ({"schemaVersion": 1, "cases": []}, "cases must be a non-empty list"),
            (fixture_payload([simple_case(extra=1)]), "unknown field"),
            (fixture_payload([simple_case(id="")]), "id must be a non-empty string"),
            (fixture_payload([simple_case(id="dup"), simple_case(id="dup")]), "duplicate id"),
            (fixture_payload([simple_case(files=[])]), "files must not be empty"),
            (fixture_payload([simple_case(files=["/abs.ts"])]), "workspace-relative"),
            (fixture_payload([simple_case(files=["../escape.ts"])]), "workspace-relative"),
            (fixture_payload([simple_case(files=["missing.ts"])]), "stale or untracked file"),
            (fixture_payload([simple_case(files=["src/a.ts", "src/a.ts"])]), "duplicate value"),
            (fixture_payload([simple_case(requiredProjects=[])]), "requires requiredProjects"),
            (fixture_payload([simple_case(forbiddenProjects=["web"])]), "overlapping"),
            (fixture_payload([simple_case(requiredProjects=["web", "web"])]), "duplicate value"),
            (fixture_payload([simple_case(forbiddenProjects=[1])]), "non-empty strings"),
            (
                fixture_payload([simple_case(requiredProjects=[], expectNoProjects=True, requiredTasks=[{"project": "web", "target": "build"}])]),
                "cannot be combined",
            ),
            (
                fixture_payload([simple_case(requiredTasks=[{"project": "web"}])]),
                "exactly project and target",
            ),
            (
                fixture_payload([simple_case(requiredTasks=[{"project": "web", "target": "build"}, {"project": "web", "target": "build"}])]),
                "duplicates",
            ),
            (fixture_payload([simple_case(expectNoProjects="yes")]), "must be a boolean"),
            (fixture_payload([simple_case(description=3)]), "description must be a string"),
        ]
        for payload, expected in bad_payloads:
            with self.subTest(expected=expected, payload=payload):
                _cases, errors = affected_contracts.validate_fixture_payload(payload, tracked)
                self.assertTrue(any(expected in error for error in errors), errors)

    def test_unreadable_or_malformed_fixture_fails_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            malformed = root / "bad.json"
            malformed.write_text("{nope", encoding="utf-8")
            outcome = affected_contracts.run_contracts(
                malformed, root=root, tracked_files=set(), runner=FakeNx()
            )
            self.assertFalse(outcome.passed)
            self.assertIn("not valid JSON", outcome.errors[0])
            missing = affected_contracts.run_contracts(
                root / "missing.json", root=root, tracked_files=set(), runner=FakeNx()
            )
            self.assertFalse(missing.passed)
            self.assertIn("could not read fixture", missing.errors[0])


class CaseEvaluationTests(unittest.TestCase):
    def write_fixture(self, root: Path, payload: dict[str, Any]) -> Path:
        path = root / "fixture.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def run_fake(
        self,
        runner: FakeNx,
        cases: list[dict[str, Any]],
        tracked: set[str] | None = None,
        timeout: int = 5,
    ) -> affected_contracts.SuiteOutcome:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self.write_fixture(root, fixture_payload(cases))
            return affected_contracts.run_contracts(
                fixture,
                root=root,
                tracked_files=tracked if tracked is not None else {"src/a.ts"},
                runner=runner,
                timeout=timeout,
            )

    def test_passing_project_and_task_cases_use_real_nx_queries(self):
        cases = [
            simple_case(id="projects", files=["src/a.ts"], requiredProjects=["web"], forbiddenProjects=["other"]),
            simple_case(
                id="tasks",
                files=["src/b.ts"],
                requiredProjects=["web"],
                requiredTasks=[{"project": "web", "target": "build"}],
            ),
            simple_case(id="docs", files=["docs/a.md"], requiredProjects=[], expectNoProjects=True),
        ]
        runner = FakeNx(
            selections={"src/a.ts": ["web", "extra"], "src/b.ts": ["web"], "docs/a.md": []},
            graph_tasks={"src/b.ts": [("web", "build"), ("other", "build")]},
        )
        outcome = self.run_fake(runner, cases, tracked={"src/a.ts", "src/b.ts", "docs/a.md"})
        self.assertTrue(outcome.passed, affected_contracts.render_outcome(outcome))
        self.assertEqual([result.reason for result in outcome.results], ["passed"] * 3)
        self.assertTrue(any(call[3:6] == ["show", "projects", "--json"] for call in runner.calls))
        self.assertTrue(
            any("--affected" in call and "--files=src/a.ts" in call for call in runner.calls)
        )
        self.assertTrue(any(call[3] == "affected" and "-t" in call for call in runner.calls))
        self.assertTrue(all(env.get("NX_NO_CLOUD") == "true" for env in runner.envs))

    def test_failures_cover_missing_unexpected_empty_and_tasks(self):
        cases = [
            simple_case(id="missing", files=["src/a.ts"], requiredProjects=["web", "absent"]),
            simple_case(id="unexpected", files=["src/b.ts"], requiredProjects=["web"], forbiddenProjects=["other"]),
            simple_case(id="empty", files=["src/c.ts"], requiredProjects=["web"]),
            simple_case(id="noop", files=["docs/a.md"], requiredProjects=[], expectNoProjects=True),
            simple_case(
                id="missing-task",
                files=["src/d.ts"],
                requiredProjects=["web"],
                requiredTasks=[{"project": "web", "target": "build"}],
            ),
        ]
        runner = FakeNx(
            projects=["web", "other", "absent"],
            selections={
                "src/a.ts": ["web"],
                "src/b.ts": ["web", "other"],
                "src/c.ts": [],
                "docs/a.md": ["web"],
                "src/d.ts": ["web"],
            },
            graph_tasks={"src/d.ts": [("other", "build")]},
        )
        outcome = self.run_fake(
            runner,
            cases,
            tracked={"src/a.ts", "src/b.ts", "src/c.ts", "src/d.ts", "docs/a.md"},
        )
        self.assertFalse(outcome.passed)
        reasons = {result.case_id: result.reason for result in outcome.results}
        self.assertEqual(
            reasons,
            {
                "missing": "missing-projects",
                "unexpected": "unexpected-projects",
                "empty": "empty-result",
                "noop": "unexpected-projects",
                "missing-task": "missing-tasks",
            },
        )
        self.assertEqual(outcome.results[0].missing_projects, ("absent",))
        self.assertEqual(outcome.results[1].unexpected_projects, ("other",))
        self.assertEqual(outcome.results[4].missing_tasks, ("web:build",))

    def test_command_timeout_and_malformed_outputs_fail(self):
        cases = [
            simple_case(id="timeout", files=["src/timeout.ts"]),
            simple_case(id="failed", files=["src/failed.ts"]),
            simple_case(id="malformed", files=["src/malformed.ts"]),
            simple_case(
                id="graph-failed",
                files=["src/graph.ts"],
                requiredTasks=[{"project": "web", "target": "build"}],
            ),
        ]
        runner = FakeNx(
            selections={
                "src/timeout.ts": affected_contracts.CommandResult(124, "", "timed out", timed_out=True),
                "src/failed.ts": affected_contracts.CommandResult(
                    2, "", "nx command failed token=ghp_supersecretvalue1234567890"
                ),
                "src/malformed.ts": affected_contracts.CommandResult(0, "not-json"),
                "src/graph.ts": ["web"],
            },
            graph_tasks={"src/graph.ts": []},
        )
        original = runner.__call__

        def failing_graph(command, env, timeout, cwd):
            if command[3] == "affected":
                return affected_contracts.CommandResult(3, "", "graph command failed")
            return original(command, env, timeout, cwd)

        outcome = self.run_fake(
            failing_graph,
            cases,
            tracked={"src/timeout.ts", "src/failed.ts", "src/malformed.ts", "src/graph.ts"},
        )
        self.assertFalse(outcome.passed)
        by_id = {result.case_id: result for result in outcome.results}
        self.assertEqual(by_id["timeout"].reason, "timeout")
        self.assertEqual(by_id["failed"].reason, "command-failed")
        self.assertNotIn("ghp_supersecretvalue1234567890", by_id["failed"].detail)
        self.assertEqual(by_id["malformed"].reason, "malformed-json")
        self.assertEqual(by_id["graph-failed"].reason, "command-failed")

    def test_malformed_graph_and_graph_unavailable_fail(self):
        cases = [
            simple_case(
                id="bad-graph",
                files=["src/a.ts"],
                requiredProjects=["web"],
                requiredTasks=[{"project": "web", "target": "build"}],
            )
        ]

        def invalid_graph_runner(command, env, timeout, cwd):
            if command[3] == "affected":
                path = Path(next(arg for arg in command if arg.startswith("--graph=")).split("=", 1)[1])
                path.write_text(json.dumps({"graph": {}, "tasks": {}}), encoding="utf-8")
                return affected_contracts.CommandResult(0, "")
            return FakeNx(selections={"src/a.ts": ["web"]})(command, env, timeout, cwd)

        outcome = self.run_fake(invalid_graph_runner, cases)
        self.assertFalse(outcome.passed)
        self.assertEqual(outcome.results[0].reason, "malformed-graph")

        def missing_graph_runner(command, env, timeout, cwd):
            if command[3] == "affected":
                return affected_contracts.CommandResult(0, "")
            return FakeNx(selections={"src/a.ts": ["web"]})(command, env, timeout, cwd)

        outcome = self.run_fake(missing_graph_runner, cases)
        self.assertFalse(outcome.passed)
        self.assertEqual(outcome.results[0].reason, "graph-unavailable")

    def test_unknown_expected_projects_and_targets_fail_closed(self):
        runner = FakeNx(
            projects=["web"],
            targets={"web": ["build"]},
            selections={"src/a.ts": ["web"]},
        )
        unknown_project = self.run_fake(
            runner, [simple_case(requiredProjects=["missing-project"])]
        )
        self.assertFalse(unknown_project.passed)
        self.assertIn("unknown Nx project", unknown_project.errors[0])
        unknown_target = self.run_fake(
            runner,
            [
                simple_case(
                    requiredProjects=["web"],
                    requiredTasks=[{"project": "web", "target": "missing-target"}],
                )
            ],
        )
        self.assertFalse(unknown_target.passed)
        self.assertIn("unknown Nx target", unknown_target.errors[0])

    def test_workspace_query_failures_fail_closed(self):
        runner = FakeNx(project_query=affected_contracts.CommandResult(1, "", "boom"))
        outcome = self.run_fake(runner, [simple_case()])
        self.assertFalse(outcome.passed)
        self.assertIn("workspace project query failed", outcome.errors[0])
        graph_failure = FakeNx(graph_query=affected_contracts.CommandResult(124, "", "", timed_out=True))
        outcome = self.run_fake(graph_failure, [simple_case()])
        self.assertFalse(outcome.passed)
        self.assertIn("workspace graph query timed out", outcome.errors[0])

    def test_render_is_failure_first_and_prints_reproduction(self):
        runner = FakeNx(
            projects=["web", "absent"],
            selections={"src/a.ts": ["web"]},
        )
        outcome = self.run_fake(
            runner,
            [simple_case(id="needs-absent", requiredProjects=["web", "absent"])],
        )
        text = affected_contracts.render_outcome(outcome)
        self.assertIn("Affected dependency contracts: FAIL", text)
        self.assertIn("FAIL needs-absent [missing-projects]", text)
        self.assertIn("files: src/a.ts", text)
        self.assertIn("missing projects: absent", text)
        self.assertIn("actual projects: web", text)
        self.assertIn("NX_NO_CLOUD=true pnpm exec nx show projects --affected", text)
        self.assertIn("Reproduce locally", text)

    def test_test_affected_cli_returns_nonzero_on_fixture_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "bad.json"
            fixture.write_text("{bad", encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(["test-affected", "--fixture", str(fixture)])
            self.assertEqual(code, 1)
            self.assertIn("Affected dependency contracts: FAIL", output.getvalue())

    def test_nx_target_is_uncached_and_not_a_default_validate_target(self):
        project = json.loads((ROOT / "tools" / "ci-cli" / "project.json").read_text())
        target = project["targets"]["test-affected"]
        self.assertIs(target["cache"], False)
        self.assertEqual(target["options"]["command"], "./tools/shims/ci test-affected")
        self.assertNotIn("dependsOn", target)
        self.assertIn("default", target["inputs"])
        self.assertIn("pythonShared", target["inputs"])


class CommandRunnerTests(unittest.TestCase):
    def test_run_process_handles_success_timeout_and_os_error(self):
        ok = command_runner.run_process(
            ["python3", "-c", "print('ok')"],
            command_runner.nx_env(),
            timeout=5,
        )
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(ok.stdout.strip(), "ok")
        self.assertFalse(ok.timed_out)
        self.assertGreaterEqual(ok.duration_seconds, 0)

        timed_out = command_runner.run_process(
            ["python3", "-c", "import time; time.sleep(2)"],
            command_runner.nx_env(),
            timeout=0,
        )
        self.assertTrue(timed_out.timed_out)
        self.assertEqual(timed_out.returncode, 124)

        missing = command_runner.run_process(
            ["definitely-not-a-real-command-392"],
            command_runner.nx_env(),
            timeout=5,
        )
        self.assertEqual(missing.returncode, 127)
        self.assertNotEqual(missing.stderr, "")


@unittest.skipUnless(
    shutil.which("pnpm") and (ROOT / "node_modules" / "nx").exists(),
    "real Nx workspace dependencies are required",
)
class RealNxIntegrationTests(unittest.TestCase):
    def test_tracked_fixture_passes_against_actual_workspace_graph(self):
        outcome = affected_contracts.run_contracts(
            DEFAULT_FIXTURE, root=ROOT, timeout=120
        )
        self.assertTrue(outcome.passed, affected_contracts.render_outcome(outcome))
        self.assertGreaterEqual(len(outcome.results), 10)
        self.assertTrue(all(result.passed for result in outcome.results))

    def test_controlled_broken_expectation_fails_with_actionable_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "broken-contract.json"
            fixture.write_text(
                json.dumps(
                    fixture_payload(
                        [
                            {
                                "id": "deliberate-broken-contract",
                                "files": ["apps/web-dashboard/src/main.ts"],
                                "requiredProjects": ["backends-bff"],
                                "forbiddenProjects": ["web-dashboard"],
                            }
                        ]
                    )
                ),
                encoding="utf-8",
            )
            outcome = affected_contracts.run_contracts(
                fixture, root=ROOT, timeout=120
            )
            text = affected_contracts.render_outcome(outcome)
            self.assertFalse(outcome.passed)
            self.assertEqual(outcome.results[0].reason, "missing-projects")
            self.assertIn("missing projects: backends-bff", text)
            self.assertIn("unexpected projects: web-dashboard", text)
            self.assertIn("actual projects: web-dashboard", text)
            self.assertIn("Reproduce locally", text)


if __name__ == "__main__":
    unittest.main()
