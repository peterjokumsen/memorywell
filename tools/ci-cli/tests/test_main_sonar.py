from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import cli, main_sonar

SHA = "a" * 40


def _write_reports(root: Path) -> None:
    (root / "sonar-project.properties").write_text(
        "\n".join(
            [
                "sonar.sourceEncoding=UTF-8",
                "sonar.javascript.lcov.reportPaths=coverage/**/lcov.info",
                "sonar.go.coverage.reportPaths=coverage/tools/memwell-cli/coverage.out",
                "sonar.python.coverage.reportPaths=coverage/backends/core/coverage.xml,coverage/backends/bff/coverage.xml,coverage/backends/workers/coverage.xml,coverage/tools/ci-cli/coverage.xml",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    files = [
        "coverage/backends/core/coverage.xml",
        "coverage/backends/bff/coverage.xml",
        "coverage/backends/workers/coverage.xml",
        "coverage/apps/web/lcov.info",
        "coverage/tools/memwell-cli/coverage.out",
        "coverage/tools/ci-cli/coverage.xml",
    ]
    for relative in files:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("<coverage>ok</coverage>\n", encoding="utf-8")


class MainSonarProvenanceTests(unittest.TestCase):
    def _provenance(self, root: Path) -> dict:
        return main_sonar.build_coverage_provenance(
            root=root,
            candidate_sha=SHA,
            run_id=123,
            run_attempt=1,
            event="push",
            ref="refs/heads/main",
        )

    def _verify(self, root: Path, payload: dict, **overrides: object) -> dict:
        path = root / "coverage" / "sonar-provenance.json"
        main_sonar.write_coverage_provenance(path, payload)
        values = {
            "root": root,
            "expected_candidate_sha": SHA,
            "expected_run_id": 123,
            "expected_run_attempt": 1,
            "expected_event": "push",
            "expected_ref": "refs/heads/main",
        }
        values.update(overrides)
        return main_sonar.verify_coverage_provenance(path, **values)

    def test_write_and_verify_full_coverage_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            payload = self._provenance(root)
            self.assertEqual(payload["selection"], "full")
            self.assertEqual(payload["scopeMode"], "full")
            self.assertEqual(payload["candidateSha"], SHA)
            self.assertEqual(len(payload["coveragePatterns"]), 6)
            summary = self._verify(root, payload)
            self.assertEqual(summary["patternCount"], 6)
            self.assertEqual(summary["fileCount"], 6)

    def test_missing_empty_partial_and_stale_coverage_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            (root / "coverage/apps/web/lcov.info").write_text("", encoding="utf-8")
            with self.assertRaises(main_sonar.MainSonarError):
                self._provenance(root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            (root / "coverage/tools/memwell-cli/coverage.out").unlink()
            with self.assertRaises(main_sonar.MainSonarError):
                self._provenance(root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            (root / "coverage/.no-coverage").write_text("partial\n", encoding="utf-8")
            with self.assertRaises(main_sonar.MainSonarError):
                self._provenance(root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            payload = self._provenance(root)
            for override in (
                {"expected_candidate_sha": "b" * 40},
                {"expected_run_id": 999},
                {"expected_run_attempt": 2},
                {"expected_event": "workflow_dispatch"},
                {"expected_ref": "refs/heads/feature"},
            ):
                with self.subTest(override=override):
                    with self.assertRaises(main_sonar.MainSonarError):
                        self._verify(root, json.loads(json.dumps(payload)), **override)

    def test_tampered_missing_or_pattern_drift_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            payload = self._provenance(root)
            (root / "coverage/tools/ci-cli/coverage.xml").write_text(
                "<changed/>\n", encoding="utf-8"
            )
            with self.assertRaises(main_sonar.MainSonarError):
                self._verify(root, payload)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            payload = self._provenance(root)
            (root / "coverage/apps/web/lcov.info").unlink()
            with self.assertRaises(main_sonar.MainSonarError):
                self._verify(root, payload)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            payload = self._provenance(root)
            (root / "sonar-project.properties").write_text(
                "sonar.python.coverage.reportPaths=coverage/tools/ci-cli/coverage.xml\n",
                encoding="utf-8",
            )
            with self.assertRaises(main_sonar.MainSonarError):
                self._verify(root, payload)

    def test_pattern_parser_rejects_traversal_and_empty_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(main_sonar.MainSonarError):
                main_sonar.expected_coverage_patterns(root)
            (root / "sonar-project.properties").write_text(
                "sonar.python.coverage.reportPaths=../outside.xml\n", encoding="utf-8"
            )
            with self.assertRaises(main_sonar.MainSonarError):
                main_sonar.expected_coverage_patterns(root)

    def test_cli_write_and_verify_use_environment_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_reports(root)
            old = Path.cwd()
            import os

            previous = {
                key: os.environ.get(key)
                for key in (
                    "CANDIDATE_SHA",
                    "GITHUB_RUN_ID",
                    "GITHUB_RUN_ATTEMPT",
                    "GITHUB_EVENT_NAME",
                    "GITHUB_REF",
                )
            }
            os.environ.update(
                {
                    "CANDIDATE_SHA": SHA,
                    "GITHUB_RUN_ID": "123",
                    "GITHUB_RUN_ATTEMPT": "1",
                    "GITHUB_EVENT_NAME": "push",
                    "GITHUB_REF": "refs/heads/main",
                }
            )
            os.chdir(root)
            try:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = cli.main(
                        [
                            "sonar-coverage",
                            "write",
                            "--output",
                            "coverage/sonar-provenance.json",
                        ]
                    )
                self.assertEqual(code, 0, output.getvalue())
                with contextlib.redirect_stdout(io.StringIO()):
                    code = cli.main(
                        [
                            "sonar-coverage",
                            "verify",
                            "--provenance",
                            "coverage/sonar-provenance.json",
                        ]
                    )
                self.assertEqual(code, 0)
            finally:
                os.chdir(old)
                for key, value in previous.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
