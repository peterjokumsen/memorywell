"""Regression tests for the consolidated CI dashboard renderer.

Only ``passing.md`` is a full-dashboard golden snapshot. Scenario fixtures are
focused section snapshots paired with targeted assertions so unrelated dashboard
changes only require updating the comprehensive passing snapshot.

Regenerate snapshots intentionally from ``tools/ci-cli`` after an intended
renderer change, then review the diff before committing::

    UPDATE_DASHBOARD_SNAPSHOTS=1 python3 -m unittest tests.test_dashboard.DashboardGoldenTests
    python3 -m unittest tests.test_dashboard
"""

from __future__ import annotations

import contextlib
import copy
import difflib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from memwell_ci import cli, dashboard, reports, sonar_plan

ROOT = Path(__file__).resolve().parents[3]
REPORT_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reports"
GOLDEN = Path(__file__).resolve().parent / "fixtures" / "dashboard"
REFERENCE_WORKFLOW = REPORT_FIXTURES / "reference-51279026798.workflow.json"
SHA = "2116b7dfd4fd3a41700938629fa3d714d649aabe"
UPDATE_ENV = "UPDATE_DASHBOARD_SNAPSHOTS"
CREDITS_REASON = (
    "Nx Cloud credit usage is owner billing data; CI tokens do not expose a "
    "reliable measured balance."
)
NO_ESTIMATE_BASIS = (
    "No credit estimate issued because Cloud execution/resource reporting is "
    "disabled, bypassed or unavailable for this invocation."
)
DISTRIBUTED_ESTIMATE_BASIS = (
    "Estimate using published BYO CI rates (2026-12-23): 500 credits per "
    "CIPE, 10 credits per medium Linux AMD64 worker-minute, and 10 credits "
    "per worker resource report; worker minutes use max worker count x "
    "distributed Nx wall time rounded up to whole minutes once. Excludes "
    "worker startup/idle/shutdown, fewer workers than the template maximum, "
    "other runs and unmeasured usage. Not a billed amount."
)
WORKSPACE_TEST_REASON = (
    "No structured workspace JUnit report was produced; existing coverage "
    "artifacts do not contain test counts."
)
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


def _gate_result(report: dict, job: str) -> dict:
    return next(
        item
        for item in report["evidence"]["gate"]["results"]
        if item.get("job") == job
    )


def _check(report: dict, check_id: str) -> dict:
    return next(item for item in report["checks"] if item.get("id") == check_id)


def _pilot_worker_counts() -> dict:
    return {
        "template": "pilot",
        "kind": "dynamic",
        "counts": {"small": 1, "medium": 2, "large": 3},
        "maxWorkers": 3,
    }


def build_passing() -> dict:
    return reference_report()


def build_failure_first() -> dict:
    report = reference_report()
    report["status"] = "failure"
    gate = report["evidence"]["gate"]
    gate["status"] = "failure"
    gate["failedJobs"] = ["ci-image"]
    _gate_result(report, "ci-image").update(
        {
            "result": "failure",
            "status": "failure",
            "reason": "Candidate workspace image smoke test failed.",
        }
    )
    report["gate"] = gate
    image = report["evidence"]["image"]
    image["status"] = "failure"
    image["verificationStatus"] = "failure"
    _check(report, "ci-image-smoke")["status"] = "failure"
    _check(report, "gate-ci-image").update(
        {
            "status": "failure",
            "reason": "Candidate workspace image smoke test failed.",
        }
    )
    _check(report, "required-gate").update(
        {
            "status": "failure",
            "reason": "Required dependencies did not succeed: ci-image",
        }
    )
    report["diagnostics"] = [
        {
            "severity": "error",
            "code": "image-validation-not-passed",
            "message": "CI image validation did not pass (mode: build, status: failure).",
            "checkId": "ci-image",
        },
        {
            "severity": "error",
            "code": "required-job-not-succeeded",
            "message": "Required job 'ci-image' did not succeed (result: failure).",
            "checkId": "gate-ci-image",
        },
        {
            "severity": "error",
            "code": "gate-failed",
            "message": "Required gate failed because these jobs did not succeed: ci-image.",
        },
    ]
    return report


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
            "command": "pnpm exec nx affected -t lint build format:check test:coverage --base=base --head=head",
            "mode": "no-op",
            "scope": "affected",
            "available": True,
            "startedAt": "2026-12-23T09:29:59Z",
            "finishedAt": "2026-12-23T09:30:00Z",
            "durationSeconds": 0.4,
            "exitCode": 0,
            "tasks": [],
            "summary": dict(ZERO_SUMMARY),
            "metadataComplete": True,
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
        "availableInvocations": 1,
        "unavailableInvocations": 0,
        "incompleteInvocations": 0,
        "tasksAvailable": True,
    }
    return report


def build_stacked_scope() -> dict:
    report = reference_report()
    scope = report["scope"]
    scope.update(
        {
            "base": "1" * 40,
            "head": SHA,
            "incrementalBase": "2" * 40,
            "cumulativeBase": "3" * 40,
            "reason": "stacked-pr",
            "validationReason": "pr-cumulative",
        }
    )
    report["run"]["candidate"].update(
        {"baseSha": "1" * 40, "baseRef": "feat/349-nx-cloud-workers"}
    )
    return report


def build_unavailable_nx_metadata() -> dict:
    report = reference_report()
    report["noAffected"] = None
    nx = report["evidence"]["nx"]
    nx["executionMode"] = "local"
    nx["executionReason"] = (
        "Non-distributed local Nx execution; Nx profile/run metadata was unavailable."
    )
    reason = (
        "Nx metadata unavailable: nx-profile.json and nx-run.json were missing; "
        "task totals were not inferred."
    )
    nx["invocations"] = [
        {
            "id": "nx-validation",
            "command": "pnpm exec nx affected -t lint build format:check test:coverage --parallel=2",
            "mode": "local",
            "scope": "affected",
            "available": False,
            "unavailableReason": reason,
            "metadataComplete": False,
            "startedAt": "2026-12-23T09:26:56Z",
            "finishedAt": "2026-12-23T09:27:08Z",
            "durationSeconds": 12.0,
            "exitCode": 0,
            "tasks": [],
            "summary": {
                **ZERO_SUMMARY,
                "total": None,
                "passed": None,
                "failed": None,
                "skipped": None,
                "cancelled": None,
                "unknown": None,
                "localCacheHits": None,
                "remoteCacheHits": None,
                "cacheMisses": None,
                "nonCacheable": None,
                "unknownCache": None,
                "cacheableObserved": None,
            },
        }
    ]
    aggregate = nx["aggregate"]
    for key in (
        "total",
        "passed",
        "failed",
        "skipped",
        "cancelled",
        "unknown",
        "localCacheHits",
        "remoteCacheHits",
        "cacheMisses",
        "nonCacheable",
        "unknownCache",
        "cacheableObserved",
        "cacheHitRatePercent",
    ):
        aggregate[key] = None
    aggregate.update(
        {
            "invocations": 1,
            "availableInvocations": 0,
            "unavailableInvocations": 1,
            "incompleteInvocations": 0,
            "tasksAvailable": False,
            "incompatibleData": True,
            "invalidTaskEntries": 0,
            "tasksTruncated": False,
            "failedTasks": [],
            "slowestTasks": [],
            "byTarget": [],
            "byProject": [],
        }
    )
    report["diagnostics"] = [
        {
            "severity": "warning",
            "code": "nx-evidence-unavailable",
            "message": reason,
            "checkId": "nx-validation",
        }
    ]
    return report


def build_fork_limited_auth() -> dict:
    report = reference_report()
    report["status"] = "failure"
    report["reportingStatus"] = "partial"
    report["missingProducers"] = ["sonar"]
    report["invalidProducers"] = []
    report["producers"] = [
        item for item in report["producers"] if item.get("producer") != "sonar"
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
    _gate_result(report, "sonar").update(
        {
            "result": "skipped",
            "status": "skipped",
            "reason": "Fork pull requests do not receive OIDC tokens.",
        }
    )
    report["gate"] = gate
    report["diagnostics"] = [
        {
            "severity": "warning",
            "code": "sonar-fork-unavailable",
            "message": "Fork pull request: SonarCloud analysis skipped because OIDC is unavailable.",
        }
    ]
    return report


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
        "counts": _pilot_worker_counts(),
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
        "reason": (
            "Resource usage collection is unavailable because this invocation "
            "ran without Nx Cloud (quota-exhausted)."
        ),
        "credits": {
            "status": "unavailable",
            "measured": None,
            "reason": CREDITS_REASON,
            "estimate": None,
            "estimateBasis": NO_ESTIMATE_BASIS,
        },
    }
    report["diagnostics"] = [
        {
            "severity": "warning",
            "code": "nx-local-fallback",
            "message": (
                "Distributed execution fell back to bounded clean local "
                "validation (quota-exhausted); see Nx workflow logs and "
                "resource links."
            ),
        }
    ]
    return report


def build_distributed() -> dict:
    report = reference_report()
    nx = report["evidence"]["nx"]
    nx["executionMode"] = "distributed"
    nx["executionReason"] = (
        "Distributed lint,build,format:check,test:coverage via Nx Cloud Workers template 'pilot'."
    )
    nx["workers"] = {
        "template": "pilot",
        "requested": True,
        "started": True,
        "cleanupAttempted": True,
        "cleanupSucceeded": True,
        "stopReason": "completed",
        "counts": _pilot_worker_counts(),
    }
    nx["fallback"] = {"used": False}
    nx["resourceUsage"] = {
        "status": "unavailable",
        "source": "nx-cloud-local-metrics",
        "mode": "distributed",
        "reason": (
            "Worker CPU/memory timelines are collected in Nx Cloud's Resource "
            "usage reports; no coordinator-local metrics were captured. Open "
            "the Nx Cloud run's Resource usage tab."
        ),
        "runUrl": nx["cloud"]["runUrl"],
        "credits": {
            "status": "unavailable",
            "measured": None,
            "reason": CREDITS_REASON,
            "estimate": {
                "credits": 630,
                "kind": "estimate",
                "basis": DISTRIBUTED_ESTIMATE_BASIS,
                "components": [
                    {"name": "ci-pipeline-execution", "credits": 500},
                    {
                        "name": "worker-minutes-estimate",
                        "credits": 100,
                        "workerMinutes": 9.7,
                        "billedWorkerMinutes": 10,
                        "maxWorkers": 3,
                    },
                    {"name": "worker-resource-reports-estimate", "credits": 30},
                ],
            },
            "estimateBasis": DISTRIBUTED_ESTIMATE_BASIS,
        },
    }
    return report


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
    return report


def _normalize_snapshot(text: str) -> str:
    return text.rstrip("\n") + "\n"


def _slice_markdown(markdown: str, start_marker: str, end_marker: str) -> str:
    start = markdown.index(start_marker)
    end = markdown.find(end_marker, start + len(start_marker))
    if end == -1:
        end = len(markdown)
    return markdown[start:end].rstrip()


class DashboardGoldenTests(unittest.TestCase):
    def _assert_snapshot(self, name: str, actual: str) -> None:
        normalized = _normalize_snapshot(actual)
        path = GOLDEN / name
        if os.environ.get(UPDATE_ENV) == "1":
            path.write_text(normalized, encoding="utf-8")
            return
        if not path.is_file():
            self.fail(
                f"Missing dashboard snapshot {name}. Regenerate intentionally with "
                "UPDATE_DASHBOARD_SNAPSHOTS=1 from tools/ci-cli."
            )
        expected = path.read_text(encoding="utf-8")
        if expected == normalized:
            return
        diff = "\n".join(
            difflib.unified_diff(
                expected.splitlines(),
                normalized.splitlines(),
                fromfile=f"fixtures/dashboard/{name}",
                tofile="rendered dashboard",
                lineterm="",
            )
        )
        self.fail(
            f"Dashboard snapshot mismatch: {name}\n"
            "Regenerate intentionally with:\n"
            "  cd tools/ci-cli && UPDATE_DASHBOARD_SNAPSHOTS=1 "
            "python3 -m unittest tests.test_dashboard.DashboardGoldenTests\n\n"
            f"{diff}"
        )

    def test_passing_dashboard_matches_comprehensive_snapshot(self):
        report = build_passing()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot("passing.md", rendered)

    def test_nx_diagnostics_render_timeline_critical_path_and_fallback(self):
        report = build_passing()
        nx = report["evidence"]["nx"]
        nx["invocations"][0]["timeline"] = {
            "status": "available",
            "basis": "task-timestamps",
            "spanSeconds": 50.6,
            "peakConcurrency": 3,
            "summedTaskSeconds": 130.2,
            "unaccountedWallSeconds": 4.4,
        }
        nx["invocations"][0]["criticalPath"] = {
            "status": "available",
            "basis": "nx-cli-summary",
            "durationSeconds": 50.6,
            "taskCount": 12,
            "path": None,
        }
        nx["fallback"] = {
            "used": True,
            "classification": "cloud-outage",
            "reason": "Nx Cloud 503 outage; local fallback ran.",
        }
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn("- **Cache fallback:** cloud-outage — Nx Cloud 503 outage", rendered)
        self.assertIn(
            "- **Task timeline:** span 50.6s · peak concurrency 3 · summed task time 2m 10s · unaccounted wall 4.4s",
            rendered,
        )
        self.assertIn(
            "- **Critical path:** 50.6s (basis nx-cli-summary, 12 tasks)", rendered
        )
        self.assertIn("Slowest Nx tasks (top", rendered)
        self.assertIn("| Cache |", rendered)

    def test_passing_dashboard_reports_authoritative_evidence_first(self):
        rendered = dashboard.render_workflow_report(build_passing())
        self.assertTrue(rendered.startswith("## CI Dashboard — **PASS**"))
        self.assertIn("> Schema v1 · reporting complete", rendered)
        self.assertLessEqual(len(rendered), 16000)
        self.assertNotIn("Consolidated dashboard truncated", rendered)
        self.assertLess(len(rendered), dashboard.DEFAULT_MAX_CHARS)
        self.assertIn("**Cache hit rate:** 7/67 (10.4%)", rendered)
        self.assertIn("total 69", rendered)
        self.assertIn("| Validate Nx workspace | required | success |", rendered)
        self.assertIn("All recorded checks (32):", rendered)
        self.assertIn("Direct links (14)", rendered)
        self.assertIn(
            "_Showing 10 of 69 tasks (failed first); full task evidence is in `ci-report-workflow` JSON._",
            rendered,
        )
        self.assertIn(
            "_Showing 10 of 28 projects (failed first); full breakdown in `ci-report-workflow` JSON._",
            rendered,
        )
        self.assertIn(
            "**Compared screenshots (measured):** changed 38 · new 54 · removed 0 · unchanged 42",
            rendered,
        )
        self.assertIn("**SonarCloud:** success · gate OK", rendered)
        self.assertIn(
            "| Workspace tests | workspace | not-collected | unavailable | "
            "unavailable | unavailable | unavailable | unavailable | "
            f"{WORKSPACE_TEST_REASON} |",
            rendered,
        )

    def test_dashboard_context_lists_affected_projects_when_plan_available(self):
        report = reference_report()
        report["evidence"]["plan"] = {
            "schemaVersion": 2,
            "status": "planned",
            "reason": "",
            "policy": "default",
            "eventName": "pull_request",
            "eventRef": "refs/pull/343/merge",
            "scope": {
                "head": SHA,
                "incremental": {
                    "mode": "affected",
                    "base": "a" * 40,
                    "head": SHA,
                    "reason": "pr-incremental",
                    "status": "planned",
                },
                "cumulative": {
                    "mode": "affected",
                    "base": "b" * 40,
                    "head": SHA,
                    "reason": "pr-cumulative",
                    "status": "planned",
                },
            },
            "incremental": {
                "affectedProjects": ["ci-dashboard", "web-dashboard"],
                "affectedProjectCount": 2,
                "affectedProjectsKnown": True,
                "targets": ["build", "lint"],
                "validation": {
                    "status": "planned", "reason": "", "conservative": False,
                    "hasTasks": True, "taskCount": 4, "targets": ["build", "lint"],
                },
                "e2e": {
                    "web": {"status": "applicable", "reason": "affected"},
                    "bff": {"status": "not-applicable-no-tasks", "reason": "none"},
                },
            },
            "cumulative": {
                "affectedProjects": ["ci-dashboard", "web-dashboard", "backends-core"],
                "affectedProjectCount": 3,
                "affectedProjectsKnown": True,
                "targets": ["test:coverage"],
                "hasDotnetTasks": True,
                "validation": {
                    "status": "planned", "reason": "", "conservative": False,
                    "hasTasks": True, "taskCount": 3, "targets": ["test:coverage"],
                    "hasDotnetTasks": True,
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
        rendered = dashboard.render_workflow_report(report)
        self.assertIn(
            "- **Affected projects:** incremental `ci-dashboard`, `web-dashboard` · cumulative `ci-dashboard`, `web-dashboard`, `backends-core`",
            rendered,
        )
        self.assertIn("## CI Dashboard — **PASS**", rendered)

    def test_main_push_not_applicable_visual_is_healthy_without_attention(self):
        report = reference_report()
        report["run"]["event"] = "push"
        report["run"]["candidate"]["pullRequest"] = None
        report["evidence"]["visual"] = reports._not_applicable_visual(
            {
                "VISUAL_SCOPE": "full",
                "RUN_ID": "51279026798",
                "RUN_URL": "https://github.com/peterjokumsen/memorywell/actions/runs/51279026798",
                "CANDIDATE_SHA": SHA,
                "CANDIDATE_REF": "main",
            }
        )
        report["diagnostics"] = []
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertNotIn("### Needs attention", rendered)
        self.assertIn("**Baseline:** **unavailable**", rendered)
        self.assertIn("Screenshot capture and comparison run only on pull_request events", rendered)

    def test_failing_tests_are_visible_with_actionable_diagnostics(self):
        report = reference_report()
        report["status"] = "failure"
        report["evidence"]["tests"][0].update({"status": "failed", "failed": 2, "passed": 197})
        report["diagnostics"] = [
            {
                "severity": "error",
                "code": "e2e-tests-not-passed",
                "message": "Web E2E tests did not produce a passing, non-empty test result (failed).",
                "checkId": "e2e-tests",
                "url": "https://github.com/peterjokumsen/memorywell/runs/158607936911",
            }
        ]
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn("### Needs attention", rendered)
        self.assertIn("e2e-tests-not-passed", rendered)
        self.assertIn(
            "| Web E2E tests | angular | **failed** | 197 | 2 | 4 | 203 |",
            rendered,
        )

    def test_nx_breakdowns_prioritize_failed_entries(self):
        report = reference_report()
        aggregate = report["evidence"]["nx"]["aggregate"]
        aggregate["byProject"] = [
            {
                "project": f"passing-{index}",
                "tasks": 10,
                "failed": 0,
                "cacheHits": 0,
                "cacheMisses": 0,
            }
            for index in range(12)
        ] + [
            {
                "project": "failing-project",
                "tasks": 1,
                "failed": 2,
                "cacheHits": 0,
                "cacheMisses": 1,
            }
        ]
        aggregate["byTarget"] = [
            {
                "target": f"passing-target-{index}",
                "tasks": 10,
                "failed": 0,
                "cacheHits": 0,
                "cacheMisses": 0,
            }
            for index in range(12)
        ] + [
            {
                "target": "failing-target",
                "tasks": 1,
                "failed": 3,
                "cacheHits": 0,
                "cacheMisses": 1,
            }
        ]
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn("| failing-project | 1 | 2 |", rendered)
        self.assertIn("| failing-target | 1 | 3 |", rendered)

    def test_truncation_balances_details_and_caps_attention(self):
        report = reference_report()
        full = dashboard.render_workflow_report(report)
        spans = []
        start = 0
        while True:
            open_at = full.find("<details>", start)
            if open_at < 0:
                break
            close_at = full.find("</details>", open_at)
            spans.append((open_at, close_at))
            start = open_at + 1
        open_at, close_at = max(spans, key=lambda pair: pair[1] - pair[0])
        cut = open_at + (close_at - open_at) // 2
        bounded = dashboard.render_workflow_report(report, max_chars=cut)
        self.assertLessEqual(len(bounded), cut)
        self.assertIn("Consolidated dashboard truncated", bounded)
        self.assertEqual(bounded.count("<details>"), bounded.count("</details>"))

        checks = [
            {
                "label": f"Failing check {index}",
                "producer": "validate",
                "required": True,
                "status": "failure",
                "reason": "boom",
            }
            for index in range(25)
        ]
        attention = dashboard._check_attention({"checks": checks})
        self.assertEqual(len(attention), dashboard.MAX_ATTENTION_ITEMS + 1)
        self.assertIn(
            f"{25 - dashboard.MAX_ATTENTION_ITEMS} more failing checks",
            attention[-1],
        )
        gate_items = dashboard._gate_attention(
            {"status": "failure"},
            [{"job": f"job-{index}", "result": "failure"} for index in range(12)],
        )
        self.assertIn("+2 more", gate_items[0])

    def test_stacked_and_retargeted_scope_snapshot(self):
        report = build_stacked_scope()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot(
            "scope-refs.context.md",
            _slice_markdown(rendered, "### Run context", "### Check matrix"),
        )
        self.assertIn(
            f"base `{'1' * 40}` · head `{SHA}` · incremental base `{'2' * 40}` · "
            f"cumulative base `{'3' * 40}`",
            rendered,
        )

    def test_full_validation_scope_refs_show_unavailable_fallback(self):
        report = reference_report()
        report["scope"].update(
            {
                "mode": "full",
                "validationMode": "full",
                "reason": "full-validation",
                "validationReason": "full-validation",
                "base": "",
                "head": "",
                "incrementalBase": "",
                "cumulativeBase": "",
            }
        )
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn(
            "base unavailable (full validation) · head unavailable (full validation) · "
            "incremental base unavailable (full validation) · "
            "cumulative base unavailable (full validation)",
            rendered,
        )

    def test_unavailable_nx_metadata_snapshot_on_successful_gate(self):
        report = build_unavailable_nx_metadata()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        nx_section = _slice_markdown(
            rendered,
            "### Nx execution and cache",
            "### Workers, resources and credits",
        )
        self._assert_snapshot("unavailable-nx-metadata.nx.md", nx_section)
        self.assertIn("**No affected tasks:** unavailable", rendered)
        self.assertIn("- **Nx task metadata:** **unavailable**", nx_section)
        self.assertIn("**Cache hit rate:** unavailable", nx_section)
        self.assertIn("- **Tasks:** unavailable", nx_section)
        self.assertNotIn("total 0", nx_section)
        self.assertIn("**PASS**", rendered)
        self.assertIn("**Gate decision:** success (authoritative)", rendered)

    def test_partial_nx_invocation_metadata_is_annotated(self):
        report = reference_report()
        nx = report["evidence"]["nx"]
        nx["invocations"][0]["metadataComplete"] = False
        nx["aggregate"]["incompleteInvocations"] = 1
        nx["aggregate"]["incompatibleData"] = True
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn("- **Nx task metadata:** **partial**", rendered)
        self.assertIn("69 (partial metadata)", rendered)

    def test_workspace_test_evidence_counts_when_collected(self):
        report = reference_report()
        workspace = next(
            item
            for item in report["evidence"]["tests"]
            if item["id"] == "workspace-tests"
        )
        workspace.update(
            {
                "status": "passed",
                "total": 12,
                "passed": 11,
                "failed": 0,
                "skipped": 1,
                "durationSeconds": 3.5,
                "source": "junit-xml",
                "reason": None,
            }
        )
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn(
            "| Workspace tests | workspace | passed | 11 | 0 | 1 | 12 | 3.5s | - |",
            rendered,
        )

    def test_failure_first_scenario_snapshot_and_gate_semantics(self):
        report = build_failure_first()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot(
            "failure-image-sonar-green.attention.md",
            _slice_markdown(rendered, "### Needs attention", "### Run context"),
        )
        self.assertLess(
            rendered.index("### Needs attention"), rendered.index("### Run context")
        )
        self.assertIn("**Required gate failed** for: ci-image", rendered)
        self.assertIn("| CI image validation | required | **failure** |", rendered)
        self.assertIn("**SonarCloud:** success · gate OK", rendered)
        self.assertIn("**Workspace image:** **failure**", rendered)

    def test_no_affected_scenario_snapshot_and_unavailable_cache_rate(self):
        report = build_no_affected()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot(
            "no-affected.nx.md",
            _slice_markdown(
                rendered,
                "### Nx execution and cache",
                "### Workers, resources and credits",
            ),
        )
        self.assertIn("**No affected tasks:** yes", rendered)
        self.assertIn("**Cache hit rate:** unavailable", rendered)
        self.assertNotIn("0/0 (", rendered)

    def test_fork_limited_auth_scenario_snapshot_and_sonar_absence(self):
        report = build_fork_limited_auth()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot(
            "fork-limited-auth.reporting.md",
            _slice_markdown(rendered, "### Needs attention", "### Run context"),
        )
        self.assertIn("**Reporting status:** partial", rendered)
        self.assertIn("Fork pull requests do not receive OIDC tokens.", rendered)
        self.assertIn("**SonarCloud:** unavailable", rendered)

    def test_no_cloud_fallback_scenario_snapshot_and_fallback_semantics(self):
        report = build_no_cloud_fallback()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot(
            "no-cloud-fallback.workers.md",
            _slice_markdown(
                rendered,
                "### Workers, resources and credits",
                "### Tests, coverage and visual evidence",
            ),
        )
        self.assertIn("**Execution mode:** local-fallback", rendered)
        self.assertIn("**Nx Cloud:** quota-exhausted", rendered)
        self.assertIn("**Local fallback:** used (quota-exhausted)", rendered)
        self.assertIn("**Credits (estimate):** unavailable", rendered)

    def test_distributed_scenario_snapshot_and_estimate(self):
        report = build_distributed()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot(
            "distributed.workers.md",
            _slice_markdown(
                rendered,
                "### Workers, resources and credits",
                "### Tests, coverage and visual evidence",
            ),
        )
        self.assertIn("**Execution mode:** distributed", rendered)
        self.assertIn(
            "small=1, medium=2, large=3, kind dynamic, max 3", rendered
        )
        self.assertIn("**Credits (estimate, not billed):** 630 credits", rendered)
        self.assertIn("Nx Cloud resource view:", rendered)

    def test_unavailable_baseline_scenario_snapshot_and_no_fabricated_counts(self):
        report = build_unavailable_baseline()
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self._assert_snapshot(
            "unavailable-baseline.visual.md",
            _slice_markdown(
                rendered,
                "**Visual regression evidence**",
                "\n### SonarCloud",
            ),
        )
        self.assertIn("**Baseline:** **unavailable**", rendered)
        self.assertIn("**Screenshot comparison counts:** unavailable", rendered)
        self.assertNotIn("Compared screenshots", rendered)
        self.assertNotIn("changed 38", rendered)

    def test_sonar_scanner_mode_and_fallback_proof_are_rendered(self):
        report = reference_report()
        report["evidence"]["sonar"]["scanner"] = sonar_plan.scanner_evidence({})
        report["evidence"]["sonar"]["scanner"].update(
            {
                "mode": "full-dotnet-scanner-build",
                "classification": "dotnet-impact",
                "reason": "shared-dotnet-input",
                "fallbackReason": "shared-dotnet-input",
                "buildRequired": True,
                "buildFreeEligible": False,
                "proof": sonar_plan.normalize_proof(
                    json.dumps(
                        {
                            "candidatePlan": {
                                "status": "planned",
                                "scopeMode": "affected",
                                "validationMode": "affected",
                                "validationStatus": "planned",
                                "validationConservative": False,
                                "hasDotnetTasks": False,
                                "affectedProjectsKnown": True,
                                "cumulativeBase": "1" * 40,
                                "head": SHA,
                            },
                            "changedFiles": {
                                "status": "available",
                                "count": 3,
                                "matchedInputs": ["backends/core/Service.cs"],
                                "matchedInputsTruncated": False,
                                "categories": ["dotnet-tree"],
                                "reason": None,
                            },
                            "vendorConstraints": {
                                "generalCliSupportsDotnet": False,
                                "dotnetScannerRequiresBuild": True,
                                "buildFreeEquivalentProven": False,
                                "supportedIncrementalCacheDefault": True,
                            },
                        }
                    )
                ),
            }
        )
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn(
            "Scanner mode: full-dotnet-scanner-build · classification dotnet-impact",
            rendered,
        )
        self.assertIn(".NET build required yes · build-free eligible no", rendered)
        self.assertIn("fallback shared-dotnet-input", rendered)
        self.assertIn("3 cumulative", rendered)
        self.assertIn("backends/core/Service.cs", rendered)

    def test_sonar_phase_and_verifier_timings_are_rendered(self):
        report = reference_report()
        report["evidence"]["sonar"]["phaseTimings"] = {
            "status": "available",
            "reason": None,
            "phases": [
                {"id": "prepare", "label": "Preparation", "durationSeconds": 24},
                {"id": "scanner-install", "label": "Install", "durationSeconds": 3},
                {"id": "begin", "label": "Begin", "durationSeconds": 7},
                {"id": "build", "label": "Build", "durationSeconds": 33},
                {"id": "end", "label": "End", "durationSeconds": 79},
                {"id": "verify", "label": "Verify", "durationSeconds": 2},
            ],
            "totalSeconds": 148,
        }
        report["evidence"]["sonar"]["verifierTimings"] = {
            "ceTaskWaitSeconds": 5.5,
            "pollCount": 2,
            "gateQuerySeconds": 0.4,
            "totalSeconds": 6.1,
        }
        self.assertEqual(reports.validate_workflow_report(report), [])
        rendered = dashboard.render_workflow_report(report)
        self.assertIn(
            "Phase timings (measured): prepare 24s · scanner-install 3s · begin 7s · "
            "build 33s · end 1m 19s · verify 2s · total 2m 28s",
            rendered,
        )
        self.assertIn(
            "Verify timing (measured): CE wait 5.5s · polls 2 · gate query 0.4s · "
            "verifier total 6.1s",
            rendered,
        )

        partial = copy.deepcopy(report)
        partial["evidence"]["sonar"]["phaseTimings"].update(
            {
                "status": "partial",
                "reason": "Some <partial> timings were invalid",
                "phases": [
                    {"id": "build", "label": "Build", "durationSeconds": 33}
                ],
                "totalSeconds": None,
            }
        )
        partial["evidence"]["sonar"]["verifierTimings"] = None
        rendered_partial = dashboard.render_workflow_report(partial)
        self.assertIn(
            "Phase timings (measured): build 33s · incomplete: Some &lt;partial&gt; timings were invalid",
            rendered_partial,
        )
        self.assertNotIn("Verify timing (measured)", rendered_partial)

        unavailable = copy.deepcopy(report)
        unavailable["evidence"]["sonar"]["phaseTimings"] = {
            "status": "not-collected",
            "reason": "No timings recorded.",
            "phases": [],
            "totalSeconds": None,
        }
        rendered_unavailable = dashboard.render_workflow_report(unavailable)
        self.assertIn("Phase timings: unavailable — No timings recorded.", rendered_unavailable)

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
            expected = _normalize_snapshot(
                dashboard.render_workflow_report(build_passing())
            )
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
            self.assertIn("## CI Dashboard — **PASS**", stdout)
            self.assertLessEqual(len(stdout.strip()), 800)
            self.assertIn("truncated", stdout.lower())


if __name__ == "__main__":
    unittest.main()
