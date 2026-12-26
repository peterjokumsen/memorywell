from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from memwell_ci import cli, public_report

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_FIXTURE = (
    ROOT
    / "tools"
    / "ci-cli"
    / "tests"
    / "fixtures"
    / "reports"
    / "reference-51279026798.workflow.json"
)


def source_report() -> dict:
    return json.loads(WORKFLOW_FIXTURE.read_text(encoding="utf-8"))


def add_plan(report: dict) -> dict:
    report = copy.deepcopy(report)
    report["evidence"]["plan"] = {
        "schemaVersion": 2,
        "status": "planned",
        "reason": "verified",
        "policy": "default",
        "eventName": "pull_request",
        "eventRef": "refs/pull/343/merge",
        "scope": {
            "head": report["run"]["candidate"]["sha"],
            "incremental": {
                "mode": "affected",
                "base": "e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3",
                "head": report["run"]["candidate"]["sha"],
                "reason": "pr-incremental",
                "status": "planned",
            },
            "cumulative": {
                "mode": "affected",
                "base": "e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3",
                "head": report["run"]["candidate"]["sha"],
                "reason": "pr-cumulative",
                "status": "planned",
            },
        },
        "incremental": {
            "affectedProjects": ["ci-dashboard", "web-dashboard"],
            "affectedProjectCount": 2,
            "affectedProjectsKnown": True,
            "targets": ["build", "lint", "test:coverage"],
            "validation": {
                "status": "planned",
                "reason": "",
                "conservative": False,
                "hasTasks": True,
                "taskCount": 6,
                "targets": ["build", "lint", "test:coverage"],
                "hasPythonTasks": False,
                "needsPythonBackend": False,
                "hasBicepTasks": False,
                "needsPythonCoverage": False,
                "needsPythonLint": False,
            },
            "e2e": {
                "web": {"status": "applicable", "reason": "affected", "applicable": True, "conservative": False, "taskCount": 1},
                "bff": {"status": "not-applicable-no-tasks", "reason": "none", "applicable": False, "conservative": False, "taskCount": 0},
            },
        },
        "cumulative": {
            "affectedProjects": ["ci-dashboard", "web-dashboard", "backends-core"],
            "affectedProjectCount": 3,
            "affectedProjectsKnown": True,
            "targets": ["test:coverage"],
            "hasPythonTasks": True,
            "needsPythonBackend": True,
            "validation": {
                "status": "planned",
                "reason": "",
                "conservative": False,
                "hasTasks": True,
                "taskCount": 3,
                "targets": ["test:coverage"],
                "hasPythonTasks": True,
                "needsPythonBackend": True,
                "hasBicepTasks": False,
                "needsPythonCoverage": False,
                "needsPythonLint": False,
            },
        },
        "comparison": {
            "available": True,
            "overlapProjectCount": 2,
            "cumulativeOnlyProjectCount": 1,
            "incrementalOnlyProjectCount": 0,
            "cumulativeOnlyProjects": ["backends-core"],
            "incrementalOnlyProjects": [],
        },
    }
    return report


class PublicProjectionTests(unittest.TestCase):
    def project(self, report: dict | None = None, **kwargs) -> dict:
        return public_report.project_public_report(
            report if report is not None else source_report(), **kwargs
        )

    def test_projects_canonical_metrics_provenance_and_plan_names(self):
        payload = self.project(add_plan(source_report()), pr_title="Add <dashboard>", run_conclusion="success")
        self.assertEqual(payload["schemaVersion"], 1)
        self.assertEqual(payload["kind"], "ci-dashboard-report")
        self.assertEqual(payload["run"]["title"], "Add <dashboard>")
        self.assertEqual(payload["run"]["conclusion"], "success")
        self.assertEqual(payload["candidate"]["pullRequest"], 343)
        self.assertEqual(
            payload["nx"]["aggregate"]["total"], 69, "canonical Nx aggregate total"
        )
        self.assertEqual(payload["nx"]["aggregate"]["remoteCacheHits"], 7)
        self.assertEqual(payload["nx"]["aggregate"]["cacheMisses"], 60)
        self.assertEqual(payload["nx"]["aggregate"]["cacheHitRatePercent"], 10.45)
        self.assertEqual(payload["tests"][0]["passed"], 199)
        self.assertEqual(payload["coverage"]["groups"][0]["totals"]["linesCovered"], 8043)
        self.assertEqual(payload["coverage"]["groups"][0]["source"], "coverage-summary")
        self.assertEqual(payload["visual"]["comparison"]["counts"]["changed"], 38)
        self.assertEqual(payload["sonar"]["gateStatus"], "OK")
        self.assertEqual(payload["scope"]["incremental"]["affectedProjects"], ["ci-dashboard", "web-dashboard"])
        self.assertEqual(payload["scope"]["cumulative"]["affectedProjects"], ["ci-dashboard", "web-dashboard", "backends-core"])
        self.assertEqual(payload["scope"]["overlap"]["cumulativeOnlyProjects"], ["backends-core"])
        self.assertEqual(payload["scope"]["incremental"]["e2eWebStatus"], "applicable")
        self.assertFalse(payload["scope"]["incremental"]["affectedProjectsTruncated"])
        self.assertEqual(payload["visual"]["scope"], "affected")

    def test_strips_commands_paths_secrets_and_unsafe_links(self):
        report = source_report()
        report["checks"][0]["label"] = "token=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 <script>alert(1)</script>"
        report["diagnostics"] = [
            {
                "severity": "error",
                "code": "unsafe",
                "message": "github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 password=supersecret",
                "checkId": "validate",
                "url": "https://evil.example/steal",
            }
        ]
        report["links"] = [
            {"label": "Evil", "url": "https://evil.example/steal", "kind": "run"},
            {"label": "GitHub run", "url": "https://github.com/peterjokumsen/memorywell/actions/runs/1", "kind": "run"},
        ]
        payload = self.project(report)
        serialized = json.dumps(payload)
        self.assertNotIn("ghp_", serialized)
        self.assertNotIn("github_pat_", serialized)
        self.assertNotIn("supersecret", serialized)
        self.assertNotIn("nx affected -t", serialized)
        self.assertNotIn("ci-reports/coverage-python-backend.json", serialized)
        self.assertNotIn("evil.example", serialized)
        self.assertEqual(
            [link["url"] for link in payload["links"]],
            ["https://github.com/peterjokumsen/memorywell/actions/runs/1"],
        )
        self.assertIsNone(payload["diagnostics"][0]["url"])

    def test_visual_counts_are_removed_when_baseline_is_not_valid(self):
        report = source_report()
        report["evidence"]["visual"]["baseline"]["status"] = "unavailable"
        payload = self.project(report)
        self.assertIsNone(payload["visual"]["comparison"]["counts"])
        self.assertIsNone(payload["visual"]["counts"])

    def test_missing_plan_reports_unknown_affected_scope(self):
        payload = self.project()
        incremental = payload["scope"]["incremental"]
        self.assertFalse(incremental["affectedProjectsKnown"])
        self.assertEqual(incremental["affectedProjects"], [])
        self.assertIsNone(incremental["affectedProjectCount"])
        self.assertIsNone(incremental["taskCount"])

    def test_invalid_contract_and_missing_plan_are_explicit(self):
        with self.assertRaises(public_report.PublicReportError):
            self.project({"schemaVersion": 1, "kind": "ci-workflow-report"})

    def test_cli_writes_projection_and_rejects_oversized_symlink_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "workflow.json"
            output = root / "dashboard.json"
            source.write_text(json.dumps(source_report()), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = cli.main(
                    [
                        "report",
                        "public-projection",
                        "--report",
                        str(source),
                        "--output",
                        str(output),
                        "--pr-title",
                        "Safe title",
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["run"]["title"], "Safe title")

            symlink = root / "link.json"
            symlink.symlink_to(source)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    cli.main(["report", "public-projection", "--report", str(symlink), "--output", str(output)]),
                    1,
                )

            oversized = root / "big.json"
            oversized.write_text("x" * (public_report.MAX_WORKFLOW_REPORT_BYTES + 1), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    cli.main(["report", "public-projection", "--report", str(oversized), "--output", str(output)]),
                    1,
                )

            invalid = root / "invalid.json"
            invalid.write_text("{}", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    cli.main(["report", "public-projection", "--report", str(invalid), "--output", str(output)]),
                    1,
                )


if __name__ == "__main__":
    unittest.main()
