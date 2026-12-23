from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import cli, dashboard, reports

ROOT = Path(__file__).resolve().parents[3]
REPORT_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reports"
GOLDEN = Path(__file__).resolve().parent / "fixtures" / "dashboard"
REFERENCE_WORKFLOW = REPORT_FIXTURES / "reference-51279026798.workflow.json"
FAILURE_IMAGE = REPORT_FIXTURES / "failure-image-sonar-green"
SHA = "2116b7dfd4fd3a41700938629fa3d714d649aabe"
FIXED_TIME = "2026-12-23T10:00:00Z"
ZERO_SUMMARY = {
    "total": 0,
    "passed": 0,
    "failed": 0,
    "skipped": 0,
    "cancelled": 0,
    "unknown": 0,
    "localCacheHits": 0,
    "remoteCacheHits": 0,
    "cacheMisses": 0,
    "nonCacheable": 0,
    "unknownCache": 0,
    "cacheableObserved": 0,
    "cacheHitRatePercent": None,
    "tasksTruncated": False,
}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


def reference_report() -> dict:
    return copy.deepcopy(load_json(REFERENCE_WORKFLOW))


def freeze(report: dict) -> dict:
    report["generatedAt"] = FIXED_TIME
    return report


def build_passing() -> dict:
    return reference_report()


def build_failure_first() -> dict:
    sources = [(path.stem, path) for path in sorted(FAILURE_IMAGE.glob("*.json"))]
    report = reports.aggregate_reports(
        sources,
        expected_repository="peterjokumsen/memorywell",
        expected_run_id=51279026798,
        expected_run_attempt=1,
        expected_candidate_sha=SHA,
    )
    return freeze(report)


def build_no_affected() -> dict:
    report = reference_report()
    report["scope"]["reason"] = "no-affected"
    report["scope"]["validationReason"] = "no-affected"
    report["noAffected"] = True
    nx = report["evidence"]["nx"]
    nx["executionMode"] = "no-op"
    nx["executionReason"] = "No affected Nx projects in scope; local no-op."
    nx["invocations"] = [
        {
            "id": "nx-validation",
            "command": "pnpm exec nx affected -t lint build test:coverage --base=base --head=head",
            "mode": "no-op",
            "scope": "affected",
            "available": True,
            "startedAt": "2026-12-23T09:29:59Z",
            "finishedAt": "2026-12-23T09:30:00Z",
            "durationSeconds": 0.4,
            "exitCode": 0,
            "tasks": [],
            "summary": dict(ZERO_SUMMARY),
        }
    ]
    nx["aggregate"] = {
        **ZERO_SUMMARY,
        "invocations": 1,
        "failedTasks": [],
        "slowestTasks": [],
        "byTarget": [],
        "byProject": [],
        "incompatibleData": False,
        "invalidTaskEntries": 0,
    }
    return freeze(report)


def build_fork_limited_auth() -> dict:
    report = reference_report()
    report["status"] = "failure"
    report["reportingStatus"] = "partial"
    report["missingProducers"] = ["sonar"]
    report["invalidProducers"] = []
    report["producers"] = [
        item for item in report["producers"] if item.get("producer") != "sonar"
    ]
    report["diagnostics"] = [
        {
            "severity": "warning",
            "code": "sonar-fork-unavailable",
            "message": "Fork pull request: SonarCloud analysis skipped because OIDC is unavailable.",
        }
    ]
    report["checks"] = [
        item for item in report["checks"] if item.get("producer") != "sonar"
    ]
    report["links"] = [
        link
        for link in report["links"]
        if "sonarcloud" not in str(link.get("url") or "").lower()
    ]
    report["evidence"].pop("sonar", None)
    gate = report["evidence"]["gate"]
    gate["status"] = "failure"
    gate["forkPr"] = True
    gate["failedJobs"] = ["sonar"]
    for result in gate["results"]:
        if result.get("job") == "sonar":
            result["result"] = "skipped"
            result["status"] = "skipped"
            result["reason"] = "Fork pull requests do not receive OIDC tokens."
    report["gate"] = gate
    return freeze(report)


def build_no_cloud_fallback() -> dict:
    report = reference_report()
    nx = report["evidence"]["nx"]
    nx["executionMode"] = "local-fallback"
    nx["executionReason"] = (
        "Distributed worker startup failed (quota-exhausted); ran bounded clean "
        "local fallback with NX_NO_CLOUD=true and --skip-nx-cache."
    )
    nx["cloud"] = {
        "state": "quota-exhausted",
        "reason": "Nx Cloud reported quota/credit exhaustion.",
    }
    nx["workers"] = {
        "template": "pilot",
        "requested": True,
        "started": False,
        "cleanupAttempted": True,
        "cleanupSucceeded": True,
        "stopReason": "quota-exhausted",
        "counts": {
            "template": "pilot",
            "kind": "dynamic",
            "counts": {"small": 1, "medium": 2, "large": 3},
            "maxWorkers": 3,
        },
    }
    nx["fallback"] = {
        "used": True,
        "classification": "quota-exhausted",
        "reason": "no credits left for workspace",
        "cleanedOutputs": ["coverage", "dist"],
    }
    nx["resourceUsage"] = {
        "status": "unavailable",
        "source": "nx-cloud-local-metrics",
        "mode": "non-distributed",
        "reason": "Resource usage collection is unavailable because this invocation ran without Nx Cloud (quota-exhausted).",
        "credits": {
            "status": "unavailable",
            "measured": None,
            "reason": "Nx Cloud credit usage is owner billing data; CI tokens do not expose a reliable measured balance.",
            "estimate": None,
            "estimateBasis": "No credit estimate issued because Cloud execution/resource reporting is disabled, bypassed or unavailable for this invocation.",
        },
    }
    report["diagnostics"] = [
        {
            "severity": "warning",
            "code": "nx-local-fallback",
            "message": "Distributed execution fell back to bounded clean local validation (quota-exhausted); see Nx workflow logs and resource links.",
        }
    ]
    return freeze(report)


def build_distributed() -> dict:
    report = reference_report()
    nx = report["evidence"]["nx"]
    nx["executionMode"] = "distributed"
    nx["executionReason"] = (
        "Distributed lint,build,test:coverage via Nx Cloud Workers template 'pilot'."
    )
    nx["workers"] = {
        "template": "pilot",
        "requested": True,
        "started": True,
        "cleanupAttempted": True,
        "cleanupSucceeded": True,
        "stopReason": "completed",
        "counts": {
            "template": "pilot",
            "kind": "dynamic",
            "counts": {"small": 1, "medium": 2, "large": 3},
            "maxWorkers": 3,
        },
    }
    nx["fallback"] = {"used": False}
    nx["resourceUsage"] = {
        "status": "unavailable",
        "source": "nx-cloud-local-metrics",
        "mode": "distributed",
        "reason": "Worker CPU/memory timelines are collected in Nx Cloud's Resource usage reports; no coordinator-local metrics were captured. Open the Nx Cloud run's Resource usage tab.",
        "runUrl": nx["cloud"]["runUrl"],
        "credits": {
            "status": "unavailable",
            "measured": None,
            "reason": "Nx Cloud credit usage is owner billing data; CI tokens do not expose a reliable measured balance.",
            "estimate": {
                "credits": 1160,
                "kind": "estimate",
                "basis": "Upper bound using worker-template max workers x distributed Nx wall time x published 10 credits per medium worker-minute, plus 500 credits per CIPE and 10 credits per worker resource report.",
            },
            "estimateBasis": "Upper bound using worker-template max workers x distributed Nx wall time x published 10 credits per medium worker-minute, plus 500 credits per CIPE and 10 credits per worker resource report.",
        },
    }
    return freeze(report)


def build_unavailable_baseline() -> dict:
    report = reference_report()
    visual = report["evidence"]["visual"]
    visual["baseline"] = {
        "status": "unavailable",
        "reason": "No baseline artifact found for this run.",
        "label": None,
        "provenance": None,
    }
    visual["comparison"] = {
        "status": "unavailable",
        "complete": False,
        "comparable": False,
        "reason": "No valid baseline available for comparison.",
        "counts": None,
    }
    visual["counts"] = None
    visual["provenance"] = {
        "current": {
            "runId": 51279026798,
            "runUrl": "https://github.com/peterjokumsen/memorywell/actions/runs/51279026798",
            "commit": SHA,
            "capturedAt": "2026-12-23T09:30:10Z",
            "branch": "nx-cloud-setup",
        }
    }
    return freeze(report)


def build_cases() -> dict[str, dict]:
    return {
        "passing": build_passing(),
        "failure-image-sonar-green": build_failure_first(),
        "no-affected": build_no_affected(),
        "fork-limited-auth": build_fork_limited_auth(),
        "no-cloud-fallback": build_no_cloud_fallback(),
        "distributed": build_distributed(),
        "unavailable-baseline": build_unavailable_baseline(),
    }


class DashboardGoldenTests(unittest.TestCase):
    def test_render_cases_match_golden_markdown_fixtures(self):
        for name, report in build_cases().items():
            with self.subTest(case=name):
                self.assertEqual(reports.validate_workflow_report(report), [])
                rendered = dashboard.render_workflow_report(report)
                golden = (GOLDEN / f"{name}.md").read_text(encoding="utf-8")
                self.assertEqual(rendered + "\n", golden)

    def test_passing_dashboard_reports_authoritative_evidence_first(self):
        rendered = dashboard.render_workflow_report(build_passing())
        self.assertTrue(rendered.startswith("## CI workflow dashboard — **PASS**"))
        self.assertIn("**Cache hit rate:** 7/67 (10.4%)", rendered)
        self.assertIn("total 69", rendered)
        self.assertIn("| Validate Nx workspace | required | success |", rendered)
        self.assertIn("**Compared screenshots (measured):** changed 38 · new 54 · removed 0 · unchanged 42", rendered)
        self.assertIn("**SonarCloud:** success · gate OK", rendered)

    def test_failure_first_dashboard_puts_failed_gate_before_success_info(self):
        rendered = dashboard.render_workflow_report(build_failure_first())
        self.assertIn("## CI workflow dashboard — **FAIL**", rendered)
        self.assertLess(rendered.index("### Needs attention"), rendered.index("### Run context"))
        self.assertIn("**Required gate failed** for: ci-image", rendered)
        self.assertIn("**CI image validation**:", rendered)
        self.assertIn("**SonarCloud:** success · gate OK", rendered)
        self.assertIn("**Workspace image:** **failure**", rendered)

    def test_no_affected_and_unavailable_baseline_never_fabricate_values(self):
        no_affected = dashboard.render_workflow_report(build_no_affected())
        self.assertIn("**No affected tasks:** yes", no_affected)
        self.assertIn("**Cache hit rate:** unavailable", no_affected)
        self.assertNotIn("0/0 (", no_affected)
        unavailable = dashboard.render_workflow_report(build_unavailable_baseline())
        self.assertIn("**Baseline:** **unavailable**", unavailable)
        self.assertIn("**Screenshot comparison counts:** unavailable", unavailable)
        self.assertNotIn("Compared screenshots", unavailable)
        self.assertNotIn("changed 38", unavailable)

    def test_fork_fallback_and_distributed_states_are_explicit(self):
        fork = dashboard.render_workflow_report(build_fork_limited_auth())
        self.assertIn("**Reporting status:** partial", fork)
        self.assertIn("Fork pull requests do not receive OIDC tokens.", fork)
        self.assertIn("**SonarCloud:** unavailable", fork)
        fallback = dashboard.render_workflow_report(build_no_cloud_fallback())
        self.assertIn("**Execution mode:** local-fallback", fallback)
        self.assertIn("**Nx Cloud:** quota-exhausted", fallback)
        self.assertIn("**Local fallback:** used (quota-exhausted)", fallback)
        self.assertIn("**Credits (estimate):** unavailable", fallback)
        distributed = dashboard.render_workflow_report(build_distributed())
        self.assertIn("**Execution mode:** distributed", distributed)
        self.assertIn("small=1, medium=2, large=3, kind dynamic, max 3", distributed)
        self.assertIn("**Credits (estimate, not billed):** 1160 credits", distributed)
        self.assertIn("Nx Cloud resource view:", distributed)

    def test_escaping_redaction_and_output_bounds(self):
        report = reference_report()
        secret = "ghp_" + "a" * 36
        report["diagnostics"] = [
            {
                "severity": "error",
                "code": "redaction-test",
                "message": f"failed <script>alert(1)</script> with {secret} | pipe\nnext",
                "url": "https://example.com/details?q=(x)",
            }
        ]
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn(secret, rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("\\| pipe", rendered)
        self.assertIn("%28x%29", rendered)
        self.assertEqual(dashboard._safe_url("javascript:alert(1)"), "")
        self.assertEqual(dashboard._link("bad", "javascript:alert(1)"), "bad")
        bounded = dashboard.render_workflow_report(reference_report(), max_chars=600)
        self.assertLessEqual(len(bounded), 600)
        self.assertIn("truncated", bounded.lower())
        self.assertLessEqual(
            len(dashboard.render_error_markdown("x" * 1000, max_chars=250)), 250
        )
        self.assertLessEqual(
            len(dashboard.render_invalid_markdown(["y" * 500] * 20, max_chars=300)),
            300,
        )


def run_cli(args: list[str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(args)
    return code, stdout.getvalue(), stderr.getvalue()


class DashboardCliTests(unittest.TestCase):
    def test_report_render_cli_valid_missing_invalid_and_stdout_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = root / "workflow.json"
            write_json(valid, build_passing())
            output = root / "ci-report.md"
            summary = root / "summary.md"
            code, stdout, stderr = run_cli(
                [
                    "report",
                    "render",
                    "--report",
                    str(valid),
                    "--output",
                    str(output),
                    "--summary-file",
                    str(summary),
                ]
            )
            self.assertEqual(code, 0, stdout + stderr)
            expected = (GOLDEN / "passing.md").read_text(encoding="utf-8")
            self.assertEqual(output.read_text(encoding="utf-8"), expected)
            self.assertEqual(summary.read_text(encoding="utf-8"), expected)

            missing_output = root / "missing.md"
            missing_summary = root / "missing-summary.md"
            code, stdout, _ = run_cli(
                [
                    "report",
                    "render",
                    "--report",
                    str(root / "missing.json"),
                    "--output",
                    str(missing_output),
                    "--summary-file",
                    str(missing_summary),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("::error::", stdout)
            missing_text = missing_output.read_text(encoding="utf-8")
            self.assertIn("**UNKNOWN**", missing_text)
            self.assertIn("Structured workflow report unavailable", missing_text)
            self.assertEqual(missing_summary.read_text(encoding="utf-8"), missing_text)

            invalid = root / "invalid.json"
            write_json(invalid, {"schemaVersion": 1, "kind": "wrong"})
            invalid_output = root / "invalid.md"
            code, stdout, _ = run_cli(
                [
                    "report",
                    "render",
                    "--report",
                    str(invalid),
                    "--output",
                    str(invalid_output),
                    "--summary-file",
                    str(summary),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("::error::", stdout)
            invalid_text = invalid_output.read_text(encoding="utf-8")
            self.assertIn("failed contract validation", invalid_text)
            self.assertIn(invalid_text, summary.read_text(encoding="utf-8"))

            code, stdout, _ = run_cli(
                ["report", "render", "--report", str(valid), "--max-chars", "800"]
            )
            self.assertEqual(code, 0)
            self.assertIn("## CI workflow dashboard — **PASS**", stdout)
            self.assertLessEqual(len(stdout.strip()), 800)
            self.assertIn("truncated", stdout.lower())


if __name__ == "__main__":
    unittest.main()
