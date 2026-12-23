from __future__ import annotations

import json
import runpy
import sys
import unittest
from unittest import mock

from memwell_ci import cli, release, scope, sonar, validation


class ReleaseTests(unittest.TestCase):
    def test_first_and_conventional_release_commands(self):
        calls: list[list[str]] = []

        def runner(args: list[str]) -> str:
            calls.append(list(args))
            if args[:4] == ["pnpm", "exec", "nx", "show"]:
                return json.dumps(
                    ["proj-a", "backends-bff-tests", "proj-b", "proj-c", "infra"]
                )
            if args[:3] == ["git", "tag", "--list"]:
                return "proj-b@1.0.0\n" if "proj-b" in args[-1] else ""
            return ""

        messages = release.run_release(dry_run=True, runner=runner)
        self.assertIn("Running first releases at 0.1.0 for: proj-a proj-c", messages[0])
        self.assertIn("Running conventional releases for: proj-b", messages[1])
        release_calls = [call for call in calls if call[:4] == ["pnpm", "exec", "nx", "release"]]
        self.assertTrue(any("--first-release" in call and "--dry-run" in call for call in release_calls))
        self.assertTrue(any("--projects=proj-a,proj-c" in call for call in release_calls))
        self.assertTrue(any("--projects=proj-b" in call for call in release_calls))

        def none_runner(args: list[str]) -> str:
            if args[:4] == ["pnpm", "exec", "nx", "show"]:
                return json.dumps([])
            return ""

        self.assertEqual(release.run_release(runner=none_runner), ["No releasable projects found."])

    def test_legacy_release_tags_are_recognized_for_renamed_backend_projects(self):
        calls: list[list[str]] = []

        def runner(args: list[str]) -> str:
            calls.append(list(args))
            if args[:4] == ["pnpm", "exec", "nx", "show"]:
                return json.dumps(["backends-bff", "backends-bff-tests", "backends-core"])
            if args[:3] == ["git", "tag", "--list"]:
                return "MemoryWell.WebBff@0.1.2\n" if args[-1].startswith("MemoryWell.WebBff@") else ""
            return ""

        messages = release.run_release(dry_run=True, runner=runner)
        self.assertIn("Running conventional releases for: backends-bff", messages[1])
        self.assertIn("Running first releases at 0.1.0 for: backends-core", messages[0])
        release_calls = [call for call in calls if call[:4] == ["pnpm", "exec", "nx", "release"]]
        self.assertTrue(any("--projects=backends-bff" in call for call in release_calls))
        self.assertTrue(any("--first-release" in call and "--projects=backends-core" in call for call in release_calls))

    def test_runner_failure_and_cli(self):
        original = release._run
        try:
            release._run = lambda args: (_ for _ in ()).throw(RuntimeError("boom"))
            with self.assertRaises(RuntimeError):
                release.run_release()
        finally:
            release._run = original

        original_run_release = release.run_release
        try:
            release.run_release = lambda dry_run=False: ["done"]
            class Args:
                dry_run = True

            self.assertEqual(release._cmd_release(Args()), 0)
        finally:
            release.run_release = original_run_release

    def test_cli_parser_and_errors(self):
        parser = cli.build_parser()
        self.assertIsNotNone(parser)
        original_func = release._cmd_release
        try:
            release._cmd_release = lambda args: 7
            self.assertEqual(cli.main(["release"]), 7)

            try:
                release._cmd_release = lambda args: (_ for _ in ()).throw(
                    RuntimeError("bad release")
                )
                self.assertEqual(cli.main(["release"]), 1)
            finally:
                release._cmd_release = original_func
        finally:
            release._cmd_release = original_func

    def test_module_commands_exposed_and_main_module(self):
        self.assertTrue(callable(scope.resolve_scope))
        self.assertTrue(callable(sonar.verify_sonar_gate))
        self.assertTrue(callable(validation.watch_pr))
        with mock.patch.object(sys, "argv", ["memwell_ci", "--help"]):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_module("memwell_ci", run_name="__main__")
        self.assertEqual(raised.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
