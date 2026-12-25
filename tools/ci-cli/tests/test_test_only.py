from __future__ import annotations

import json
import unittest
from pathlib import Path

from memwell_ci import test_only
from memwell_ci.command_runner import CommandResult

ROOT = Path("/tmp")


class FakeRunner:
    def __init__(self, test_projects: list[str], coverage_projects: list[str], fail: str = ""):
        self.test_projects = test_projects
        self.coverage_projects = coverage_projects
        self.fail = fail
        self.commands: list[list[str]] = []

    def __call__(self, command, env, timeout, root):
        self.commands.append(command)
        if "show" in command:
            target = command[command.index("--with-target") + 1]
            if target == self.fail:
                return CommandResult(2, "", "query failed")
            projects = (
                self.test_projects if target == "test" else self.coverage_projects
            )
            return CommandResult(0, json.dumps(projects))
        if self.fail == "run-many":
            return CommandResult(1, "", "test failed")
        return CommandResult(0, "ok")


class TestOnlyTargetTests(unittest.TestCase):
    def test_discovers_test_only_projects_from_nx_selection(self):
        runner = FakeRunner(
            ["web-dashboard", "ci-cli", "legacy-tool"],
            ["web-dashboard", "ci-cli"],
        )
        projects = test_only.discover_test_only_projects(
            mode="affected",
            base="a" * 40,
            head="b" * 40,
            runner=runner,
            root=ROOT,
        )
        self.assertEqual(projects, ("legacy-tool",))
        show_commands = [command for command in runner.commands if "show" in command]
        self.assertEqual(len(show_commands), 2)
        for command in show_commands:
            self.assertIn("--affected", command)
            self.assertIn(f"--base={'a' * 40}", command)
            self.assertIn(f"--head={'b' * 40}", command)
            self.assertIn("--json", command)

    def test_runs_only_test_only_projects_and_noop_when_none(self):
        runner = FakeRunner(["legacy-tool"], [])
        projects = test_only.validate_test_only_targets(
            mode="full",
            parallel=3,
            runner=runner,
            root=ROOT,
        )
        self.assertEqual(projects, ("legacy-tool",))
        run_commands = [command for command in runner.commands if "run-many" in command]
        self.assertEqual(len(run_commands), 1)
        self.assertIn("--projects=legacy-tool", run_commands[0])
        self.assertIn("--parallel=3", run_commands[0])
        self.assertIn("test", run_commands[0])
        self.assertFalse(any("--affected" in command for command in runner.commands))

        noop_runner = FakeRunner(["web-dashboard"], ["web-dashboard"])
        self.assertEqual(
            test_only.validate_test_only_targets(
                mode="full", runner=noop_runner, root=ROOT
            ),
            (),
        )
        self.assertFalse(
            any("run-many" in command for command in noop_runner.commands)
        )

    def test_query_and_execution_failures_are_explicit(self):
        with self.assertRaises(test_only.TestOnlyTargetError):
            test_only.discover_test_only_projects(
                mode="affected",
                base="",
                head="b" * 40,
                runner=FakeRunner([], []),
                root=ROOT,
            )
        with self.assertRaises(test_only.TestOnlyTargetError):
            test_only.discover_test_only_projects(
                mode="affected",
                base="a" * 40,
                head="b" * 40,
                runner=FakeRunner([], [], fail="test"),
                root=ROOT,
            )
        with self.assertRaises(test_only.TestOnlyTargetError):
            test_only.validate_test_only_targets(
                mode="full",
                parallel=0,
                runner=FakeRunner([], []),
                root=ROOT,
            )
        with self.assertRaises(test_only.TestOnlyTargetError):
            test_only.validate_test_only_targets(
                mode="full",
                runner=FakeRunner(["legacy-tool"], [], fail="run-many"),
                root=ROOT,
            )

        class MalformedRunner(FakeRunner):
            def __call__(self, command, env, timeout, root):
                return CommandResult(0, "not-json")

        with self.assertRaises(test_only.TestOnlyTargetError):
            test_only.discover_test_only_projects(
                mode="full",
                runner=MalformedRunner([], []),
                root=ROOT,
            )

        class TimeoutRunner(FakeRunner):
            def __call__(self, command, env, timeout, root):
                return CommandResult(124, "", "", timed_out=True)

        with self.assertRaises(test_only.TestOnlyTargetError):
            test_only.validate_test_only_targets(
                mode="full", runner=TimeoutRunner(["legacy-tool"], []), root=ROOT
            )


if __name__ == "__main__":
    unittest.main()
