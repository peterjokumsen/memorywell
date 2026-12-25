from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import coverage


class CoverageTests(unittest.TestCase):
    def metadata(self, root: Path, project: str, *, with_outputs: bool = True) -> str:
        target = {
            "executor": "nx:run-commands",
            "outputs": [f"{{workspaceRoot}}/coverage/apps/{project}"],
        }
        if not with_outputs:
            target.pop("outputs")
        payload = {"name": project, "targets": {"test:coverage": target}}
        return json.dumps(payload)

    def test_verify_coverage_passes_for_affected_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "coverage" / "apps" / "web" / "lcov.info"
            report.parent.mkdir(parents=True)
            report.write_text("SF:file\nend_of_record\n")

            def runner(args: list[str]) -> tuple[int, str, str]:
                if args[:2] == ["show", "projects"]:
                    self.assertIn("--affected", args)
                    self.assertIn("--base=base", args)
                    self.assertIn("--head=head", args)
                    return 0, json.dumps(["web"]), ""
                if args[:2] == ["show", "project"]:
                    return 0, self.metadata(root, "web"), ""
                return 1, "", "unexpected"

            messages = coverage.verify_coverage(
                "affected", "base", "head", root=root, runner=runner
            )
            self.assertEqual(len(messages), 1)
            self.assertIn("web: verified", messages[0])


    def test_verify_coverage_covers_python_backend_projects_and_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects = ["backends-core", "backends-bff", "backends-workers"]
            for project in projects:
                short = project.removeprefix("backends-")
                report = root / "coverage" / "backends" / short / "coverage.xml"
                report.parent.mkdir(parents=True)
                report.write_text(
                    '<coverage><sources><source>backends/'
                    f'{short}/memorywell_{short}</source></sources></coverage>\n'
                )

            def runner(args: list[str]) -> tuple[int, str, str]:
                if args[:2] == ["show", "projects"]:
                    return 0, json.dumps(projects), ""
                if args[:2] == ["show", "project"]:
                    name = args[2]
                    short = name.removeprefix("backends-")
                    payload = {
                        "name": name,
                        "targets": {
                            "test:coverage": {
                                "executor": "nx:run-commands",
                                "outputs": [f"{{workspaceRoot}}/coverage/backends/{short}"],
                            }
                        },
                    }
                    return 0, json.dumps(payload), ""
                return 1, "", "unexpected"

            messages = coverage.verify_coverage("full", root=root, runner=runner)
            self.assertEqual(len(messages), 3)
            for project in projects:
                self.assertTrue(
                    any(message.startswith(f"{project}: verified") for message in messages),
                    messages,
                )

    def test_verify_coverage_fails_missing_or_undeclared_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def missing_runner(args: list[str]) -> tuple[int, str, str]:
                if args[:2] == ["show", "projects"]:
                    return 0, json.dumps(["web"]), ""
                return 0, self.metadata(root, "web"), ""

            with self.assertRaisesRegex(coverage.CoverageError, "missing non-empty"):
                coverage.verify_coverage(
                    "affected", "base", "head", root=root, runner=missing_runner
                )

            def no_outputs_runner(args: list[str]) -> tuple[int, str, str]:
                if args[:2] == ["show", "projects"]:
                    return 0, json.dumps(["web"]), ""
                return 0, self.metadata(root, "web", with_outputs=False), ""

            with self.assertRaisesRegex(coverage.CoverageError, "must declare outputs"):
                coverage.verify_coverage("full", root=root, runner=no_outputs_runner)

    def test_verify_coverage_full_noop_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def no_projects(args: list[str]) -> tuple[int, str, str]:
                self.assertIn("--with-target=test:coverage", args)
                return 0, "[]", ""

            messages = coverage.verify_coverage("full", root=root, runner=no_projects)
            self.assertIn("No test:coverage projects", messages[0])
            with self.assertRaisesRegex(coverage.CoverageError, "base and head"):
                coverage.verify_coverage("affected", "", "head", root=root, runner=no_projects)
            with self.assertRaisesRegex(coverage.CoverageError, "Unsupported"):
                coverage.verify_coverage("other", root=root, runner=no_projects)

            def bad_runner(args: list[str]) -> tuple[int, str, str]:
                return 1, "", "nx failed"

            with self.assertRaisesRegex(coverage.CoverageError, "nx show projects failed"):
                coverage.verify_coverage("full", root=root, runner=bad_runner)
            with self.assertRaisesRegex(coverage.CoverageError, "invalid JSON"):
                coverage.verify_coverage(
                    "full", root=root, runner=lambda args: (0, "not json", "")
                )
            with self.assertRaisesRegex(coverage.CoverageError, "unexpected payload"):
                coverage.verify_coverage(
                    "full", root=root, runner=lambda args: (0, '{"ok":true}', "")
                )

    def test_cli_returns_nonzero_on_missing_coverage(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as tmp:
            args = type(
                "Args",
                (),
                {"scope_mode": "full", "base": "", "head": "", "root": tmp},
            )()
            original_verify = coverage.verify_coverage
            try:
                coverage.verify_coverage = lambda *a, **k: (_ for _ in ()).throw(
                    coverage.CoverageError("missing report")
                )
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(coverage._cmd_verify_coverage(args), 1)
                self.assertIn("missing report", stdout.getvalue())
            finally:
                coverage.verify_coverage = original_verify


if __name__ == "__main__":
    unittest.main()
