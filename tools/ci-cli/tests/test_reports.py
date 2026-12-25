from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from memwell_ci import cli, dashboard, diagnostics, reports

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reports"
REFERENCE = FIXTURES / "reference-51279026798"
FAILURE_IMAGE = FIXTURES / "failure-image-sonar-green"
WORKFLOW_REFERENCE = FIXTURES / "reference-51279026798.workflow.json"
SHA = "2116b7dfd4fd3a41700938629fa3d714d649aabe"
BASE = "e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3"

BASE_ENV = {
    "RUN_REPOSITORY": "peterjokumsen/memorywell",
    "RUN_ID": "51279026798",
    "RUN_ATTEMPT": "1",
    "RUN_EVENT": "pull_request",
    "RUN_URL": "https://github.com/peterjokumsen/memorywell/actions/runs/51279026798",
    "CANDIDATE_SHA": SHA,
    "CANDIDATE_REF": "feat/349-structured-ci-reports",
    "BASE_SHA": BASE,
    "BASE_REF": "main",
    "PR_NUMBER": "349",
    "SCOPE_MODE": "affected",
    "SCOPE_REASON": "pr-cumulative",
    "SCOPE_BASE": BASE,
    "SCOPE_HEAD": SHA,
    "SCOPE_INCREMENTAL_BASE": BASE,
    "SCOPE_CUMULATIVE_BASE": BASE,
    "VALIDATION_MODE": "affected",
    "VALIDATION_REASON": "pr-cumulative",
    "JOB_STATUS": "success",
}


def load_fixture(path: Path) -> dict:
    return json.loads(path.read_text())


def write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))
    return path


@contextlib.contextmanager
def chdir(path: Path):
    old = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def validation_env(**overrides: str) -> dict[str, str]:
    env = {
        **BASE_ENV,
        "NX_OUTCOME": "success",
        "PRE_COMMIT_OUTCOME": "success",
        "FORMAT_NX_OUTCOME": "success",
        "FORMAT_GO_OUTCOME": "success",
        "SHELL_OUTCOME": "success",
        "CONFORMANCE_OUTCOME": "success",
        "DOCS_DUP_OUTCOME": "success",
        "VERIFY_COVERAGE_OUTCOME": "success",
        "COVERAGE_DOTNET_OUTCOME": "success",
        "COVERAGE_WEB_OUTCOME": "success",
        "COVERAGE_TOOLS_OUTCOME": "success",
        "NX_COMMAND": "nx affected -t lint build format:check test:coverage",
    }
    env.update(overrides)
    return env


def _pick_list(explicit: list[str] | None, fallback: list[str]) -> list[str]:
    return list(fallback if explicit is None else explicit)


def _pick_known(explicit_known: bool, explicit_projects: list[str] | None, fallback: bool) -> bool:
    return explicit_known if explicit_projects is not None else fallback


def _or_default(explicit: dict | None, default: dict) -> dict:
    return explicit if explicit else default


def _default_e2e_entry(
    *, applicable: bool, status: str, reason: str, task_count: int
) -> dict:
    return {
        "applicable": applicable,
        "status": status,
        "reason": reason,
        "conservative": False,
        "taskCount": task_count,
    }


def _default_validation(
    *,
    status: str,
    projects: list[str],
    targets: list[str],
    task_count: int,
    has_dotnet: bool,
    needs_coverage: bool,
) -> dict:
    return {
        "status": status,
        "reason": "planned",
        "conservative": status == "conservative",
        "hasTasks": status not in {"empty", "conservative"},
        "taskCount": 0 if status in {"empty", "conservative"} else task_count,
        "projects": projects,
        "platforms": [],
        "targets": targets,
        "hasDotnetTasks": has_dotnet,
        "hasBicepTasks": False,
        "needsPythonCoverage": needs_coverage,
        "needsPythonLint": False,
        "diagnostic": "",
    }


def _comparison_payload(
    inc_projects: list[str], cum_projects: list[str], known: bool
) -> dict:
    inc = set(inc_projects)
    cum = set(cum_projects)
    if not known:
        return {
            "available": False,
            "overlapProjectCount": None,
            "cumulativeOnlyProjectCount": None,
            "incrementalOnlyProjectCount": None,
            "cumulativeOnlyProjects": [],
            "incrementalOnlyProjects": [],
        }
    return {
        "available": True,
        "overlapProjectCount": len(inc & cum),
        "cumulativeOnlyProjectCount": len(cum - inc),
        "incrementalOnlyProjectCount": len(inc - cum),
        "cumulativeOnlyProjects": sorted(cum - inc),
        "incrementalOnlyProjects": sorted(inc - cum),
    }


def dual_plan_payload(
    *,
    planStatus: str = "planned",
    affectedProjects: list[str] | None = None,
    affectedProjectsKnown: bool = True,
    incrementalProjects: list[str] | None = None,
    cumulativeProjects: list[str] | None = None,
    incrementalKnown: bool = True,
    cumulativeKnown: bool = True,
    incrementalStatus: str = "planned",
    cumulativeStatus: str = "planned",
    incrementalMode: str = "affected",
    cumulativeMode: str = "affected",
    incrementalBase: str = BASE,
    cumulativeBase: str = BASE,
    head: str = SHA,
    web: dict | None = None,
    bff: dict | None = None,
    incrementalValidation: dict | None = None,
    cumulativeValidation: dict | None = None,
    policy: bool = False,
    eventName: str = "pull_request",
    eventRef: str = "refs/pull/392/merge",
) -> dict:
    default_projects = _pick_list(affectedProjects, ["web-dashboard"])
    inc_projects = _pick_list(incrementalProjects, default_projects)
    cum_projects = _pick_list(cumulativeProjects, default_projects)
    inc_known = _pick_known(incrementalKnown, incrementalProjects, affectedProjectsKnown)
    cum_known = _pick_known(cumulativeKnown, cumulativeProjects, affectedProjectsKnown)
    web_entry = _or_default(
        web,
        _default_e2e_entry(
            applicable=False,
            status="not-applicable-no-tasks",
            reason="no-tasks",
            task_count=0,
        ),
    )
    bff_entry = _or_default(
        bff,
        _default_e2e_entry(
            applicable=True,
            status="applicable",
            reason="planned",
            task_count=2,
        ),
    )
    inc_validation = _or_default(
        incrementalValidation,
        _default_validation(
            status=incrementalStatus,
            projects=inc_projects,
            targets=["lint", "build", "format:check"],
            task_count=3,
            has_dotnet=False,
            needs_coverage=False,
        ),
    )
    cum_validation = _or_default(
        cumulativeValidation,
        _default_validation(
            status=cumulativeStatus,
            projects=cum_projects,
            targets=["test:coverage"],
            task_count=2,
            has_dotnet=True,
            needs_coverage=True,
        ),
    )
    incremental_targets = inc_validation.get("targets", [])
    cumulative_targets = cum_validation.get("targets", [])
    return {
        "schemaVersion": 2,
        "planStatus": planStatus,
        "policy": {"mainCiE2eExcluded": policy},
        "event": {"name": eventName, "ref": eventRef},
        "scope": {
            "head": head,
            "incremental": {
                "mode": incrementalMode,
                "base": incrementalBase,
                "head": head,
                "reason": "pr-incremental",
                "status": incrementalStatus,
            },
            "cumulative": {
                "mode": cumulativeMode,
                "base": cumulativeBase,
                "head": head,
                "reason": "pr-cumulative",
                "status": cumulativeStatus,
            },
        },
        "incremental": {
            "affectedProjects": inc_projects,
            "affectedProjectCount": len(inc_projects),
            "affectedProjectsKnown": inc_known,
            "targets": incremental_targets,
            "validation": inc_validation,
            "e2e": {"web": web_entry, "bff": bff_entry},
        },
        "cumulative": {
            "affectedProjects": cum_projects,
            "affectedProjectCount": len(cum_projects),
            "affectedProjectsKnown": cum_known,
            "targets": cumulative_targets,
            "validation": cum_validation,
            "hasDotnetTasks": bool(cum_validation.get("hasDotnetTasks")),
        },
        "comparison": _comparison_payload(
            inc_projects, cum_projects, inc_known and cum_known
        ),
    }


def aggregate_with_required(validate_path: Path) -> dict:
    return reports.aggregate_reports(
        [("validate", validate_path), ("required", REFERENCE / "required.json")],
        expected_repository="peterjokumsen/memorywell",
        expected_run_id=51279026798,
        expected_run_attempt=1,
        expected_candidate_sha=SHA,
    )


class UnifiedValidationEnvironmentTests(unittest.TestCase):
    def test_empty_dual_phase_keys_do_not_mark_report_dual(self):
        env = validation_env(
            NX_OUTCOME="success",
            NX_INCREMENTAL_OUTCOME="",
            NX_CUMULATIVE_OUTCOME="",
        )
        with tempfile.TemporaryDirectory() as tmp:
            report_dir = Path(tmp)
            self.assertFalse(reports._is_dual_validation_report(report_dir, env))
            self.assertEqual(reports._combined_nx_outcome(env), "success")
            env["NX_OUTCOME"] = "failure"
            self.assertEqual(reports._combined_nx_outcome(env), "failure")

    def test_dual_phase_keys_remain_authoritative_when_present(self):
        env = validation_env(
            NX_OUTCOME="",
            NX_INCREMENTAL_OUTCOME="success",
            NX_CUMULATIVE_OUTCOME="failure",
        )
        with tempfile.TemporaryDirectory() as tmp:
            report_dir = Path(tmp)
            self.assertTrue(reports._is_dual_validation_report(report_dir, env))
            self.assertEqual(reports._combined_nx_outcome(env), "failure")
            env["NX_CUMULATIVE_OUTCOME"] = "success"
            self.assertEqual(reports._combined_nx_outcome(env), "success")
            env["NX_INCREMENTAL_OUTCOME"] = ""
            self.assertEqual(reports._combined_nx_outcome(env), "unknown")

    def test_test_only_target_check_is_reported_when_present(self):
        checks = reports._validate_checks(
            validation_env(TEST_ONLY_OUTCOME="success")
        )
        by_id = {item["id"]: item for item in checks}
        self.assertIn("test-only-targets", by_id)
        self.assertEqual(by_id["test-only-targets"]["status"], "success")
        self.assertTrue(by_id["test-only-targets"]["required"])
        absent = {item["id"] for item in reports._validate_checks(validation_env())}
        self.assertNotIn("test-only-targets", absent)


class ProducerBuilderTests(unittest.TestCase):
    def _write_validate_report_fixture(self, report_dir: Path) -> None:
        report_dir.mkdir()
        write_json(
            report_dir / "nx-run.json",
            {
                "run": {
                    "command": "nx affected -t lint build format:check test:coverage",
                    "startTime": "2026-01-01T00:00:00Z",
                    "endTime": "2026-01-01T00:00:05Z",
                },
                "tasks": [
                    {
                        "taskId": "web:build",
                        "target": "build",
                        "projectName": "web",
                        "hash": "a",
                        "startTime": "2026-01-01T00:00:01Z",
                        "endTime": "2026-01-01T00:00:02Z",
                        "cacheStatus": "remote-cache-hit",
                        "status": 0,
                    },
                    {
                        "taskId": "web:lint",
                        "target": "lint",
                        "projectName": "web",
                        "hash": "b",
                        "startTime": "2026-01-01T00:00:02Z",
                        "endTime": "2026-01-01T00:00:03Z",
                        "cacheStatus": "cache-miss",
                        "status": 0,
                    },
                ],
            },
        )
        write_json(
            report_dir / "nx-profile.json",
            [
                {
                    "name": "web:build",
                    "ph": "X",
                    "dur": 1_000_000,
                    "args": {
                        "target": {"project": "web", "target": "build"},
                        "status": "remote-cache",
                    },
                }
            ],
        )
        (report_dir / "nx-output.log").write_text(
            "Error: token=ghp_supersecrettokenvalue1234567890\nSuccessfully ran targets\n"
        )
        (report_dir / "nx-exit-code.txt").write_text("0\n")
        (report_dir / "coverage-verify.log").write_text(
            "web: verified 2 coverage report(s)\n"
        )
        write_json(
            report_dir / "coverage-web.json",
            {
                "schemaVersion": 1,
                "label": "Web",
                "reports": [{"name": "web", "linesCovered": 8, "linesTotal": 10}],
                "totals": {
                    "linesCovered": 8,
                    "linesTotal": 10,
                    "linePercent": 80.0,
                },
            },
        )
        (report_dir / "go-coverage-percent.txt").write_text("84.2\n")
        metrics = report_dir / "nx-metrics"
        metrics.mkdir()
        (metrics / "run-metrics-uuid").write_text(
            json.dumps(
                {
                    "timestamp": 1760000000000,
                    "processes": [{"pid": 1, "cpu": 100, "memory": 104857600}],
                    "metadata": {
                        "groups": {
                            "web:build": {
                                "groupType": "Task",
                                "displayName": "web:build",
                                "id": "web:build",
                            }
                        },
                        "processes": {"1": {"groupId": "web:build"}},
                    },
                }
            )
            + "\n"
        )

    def _validate_env(self) -> dict[str, str]:
        return {**validation_env(), "NX_CLOUD_ACCESS_TOKEN": "read-token-not-reported"}

    def _assert_validate_evidence(self, report: dict) -> None:
        self.assertEqual(reports.validate_producer_report(report), [])
        self.assertEqual(report["status"], "success")
        self.assertEqual(report["scope"]["mode"], "affected")
        nx = report["evidence"]["nx"]
        self.assertEqual(nx["executionMode"], "local")
        self.assertEqual(nx["cloud"]["state"], "enabled")
        self.assertEqual(nx["aggregate"]["total"], 2)
        self.assertEqual(nx["aggregate"]["remoteCacheHits"], 1)
        self.assertEqual(nx["aggregate"]["cacheHitRatePercent"], 50.0)
        self.assertEqual(nx["resourceUsage"]["status"], "available")
        self.assertEqual(nx["resourceUsage"]["mode"], "non-distributed")
        self.assertEqual(nx["resourceUsage"]["peakMemoryMiB"], 100.0)
        self.assertIsNone(nx["resourceUsage"]["credits"]["measured"])
        self.assertEqual(nx["resourceUsage"]["credits"]["estimate"]["credits"], 510)
        self.assertEqual(nx["resourceUsage"]["credits"]["estimate"]["kind"], "estimate")
        checks = {item["id"]: item for item in report["checks"]}
        for removed in ("bicep-build", "bicep-format", "format-dotnet"):
            self.assertNotIn(removed, checks)
        self.assertEqual(checks["coverage-summary-web"]["required"], False)
        coverage = report["evidence"]["coverage"]
        self.assertEqual(coverage["status"], "success")
        self.assertEqual(
            {group["id"]: group["status"] for group in coverage["groups"]}["go-cli"],
            "available",
        )
        tests = {item["id"]: item for item in report["evidence"]["tests"]}
        self.assertEqual(tests["workspace-tests"]["status"], "not-collected")
        self.assertIsNone(tests["workspace-tests"]["total"])
        self.assertEqual(tests["workspace-tests"]["source"], "workspace-test-reports")
        serialized = json.dumps(report)
        self.assertNotIn("ghp_supersecrettokenvalue1234567890", serialized)
        self.assertNotIn("read-token-not-reported", serialized)

    def test_validate_report_collects_structured_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            report_dir = Path(tmp) / "ci-reports"
            self._write_validate_report_fixture(report_dir)
            report = reports.build_validate_report(
                report_dir, self._validate_env(), auto_discover_nx=False
            )
            self._assert_validate_evidence(report)

    def test_validate_report_network_state_fallbacks_are_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
            self._write_validate_report_fixture(report_dir)
            env = self._validate_env()
            no_cloud = {
                **env,
                "NX_NO_CLOUD": "true",
                "NX_CLOUD_ACCESS_TOKEN": "",
                "NX_EXECUTION_MODE": "no-cloud",
                "NX_EXECUTION_REASON": "no-cloud validation",
            }
            report_no_cloud = reports.build_validate_report(
                report_dir, no_cloud, auto_discover_nx=False
            )
            nx_no_cloud = report_no_cloud["evidence"]["nx"]
            self.assertEqual(nx_no_cloud["cloud"]["state"], "disabled")
            self.assertEqual(nx_no_cloud["resourceUsage"]["status"], "unavailable")
            self.assertIsNone(nx_no_cloud["resourceUsage"]["credits"]["estimate"])
            self.assertEqual(reports.validate_producer_report(report_no_cloud), [])

            fresh = {**env, "FRESH_VALIDATION": "true"}
            self.assertEqual(
                reports.build_validate_report(
                    report_dir, fresh, auto_discover_nx=False
                )["evidence"]["nx"]["cloud"]["state"],
                "bypassed",
            )
            outage_report_dir = root / "outage"
            outage_report_dir.mkdir()
            (outage_report_dir / "nx-output.log").write_text(
                "Nx Cloud encountered some problems\nconnect ECONNREFUSED\n"
            )
            outage = reports.build_validate_report(
                outage_report_dir, env, auto_discover_nx=False
            )
            self.assertEqual(reports.validate_producer_report(outage), [])
            self.assertEqual(outage["evidence"]["nx"]["cloud"]["state"], "cloud-outage")
            self.assertEqual(
                outage["evidence"]["nx"]["resourceUsage"]["status"], "unavailable"
            )
            self.assertEqual(
                outage["evidence"]["nx"]["invocations"][0]["summary"]["total"], 0
            )
            self.assertIsNone(
                outage["evidence"]["nx"]["aggregate"]["cacheHitRatePercent"]
            )
            startup_report_dir = root / "startup"
            startup_report_dir.mkdir()
            (startup_report_dir / "nx-output.log").write_text(
                "Nx Cloud worker startup failed: launch template provisioning failed\n"
            )
            startup = reports.build_validate_report(
                startup_report_dir, env, auto_discover_nx=False
            )
            self.assertEqual(
                startup["evidence"]["nx"]["cloud"]["state"], "worker-startup-failed"
            )
            self.assertEqual(reports.validate_producer_report(startup), [])
            self.assertEqual(
                startup["evidence"]["nx"]["resourceUsage"]["status"], "unavailable"
            )

    def test_validate_summary_exposes_timings_cache_bottlenecks_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
            report_dir.mkdir()
            write_json(
                report_dir / "nx-run.json",
                {
                    "run": {
                        "command": "nx affected -t lint build test:coverage",
                        "startTime": "2026-01-01T00:00:00Z",
                        "endTime": "2026-01-01T00:00:20Z",
                    },
                    "tasks": [
                        {
                            "taskId": f"proj{i}:build",
                            "target": "build",
                            "projectName": f"proj{i}",
                            "hash": f"h{i}",
                            "startTime": f"2026-01-01T00:00:{i:02d}Z",
                            "endTime": f"2026-01-01T00:00:{i + 2:02d}Z",
                            "cacheStatus": "cache-miss" if i else "remote-cache-hit",
                            "status": 1 if i == 3 else 0,
                        }
                        for i in range(1, 13)
                    ],
                },
            )
            (report_dir / "nx-output.log").write_text(
                "  Run duration:      20.0s\n"
                "  Critical path:     12.0s (4 tasks)\n"
                "  authorization: bearer ghp_supersecrettokenvalue1234567890\n"
            )
            (report_dir / "nx-exit-code.txt").write_text("1\n")
            env = validation_env(NX_OUTCOME="failure")
            report = reports.build_validate_report(
                report_dir, env, auto_discover_nx=False
            )
            report["evidence"]["nx"]["executionMode"] = "local-fallback"
            report["evidence"]["nx"]["executionReason"] = (
                "Nx Cloud outage; ran local fallback."
            )
            report["evidence"]["nx"]["fallback"] = {
                "used": True,
                "classification": "cloud-outage",
                "reason": "Nx Cloud 503 service unavailable; local fallback used.",
            }
            self.assertEqual(reports.validate_producer_report(report), [])
            text = diagnostics.render_validate_summary(report)
            self.assertIn("Nx validation diagnostics", text)
            self.assertIn("Execution: local-fallback", text)
            self.assertIn("Cache fallback: cloud-outage", text)
            self.assertIn("Task timeline: span 13.000s", text)
            self.assertIn("peak concurrency", text)
            self.assertIn("Critical path: 12.000s (basis nx-cli-summary, 4 tasks)", text)
            self.assertIn("Slowest tasks (top 10", text)
            self.assertIn("proj3:build", text)
            self.assertIn("Failed tasks (1 of 1):", text)
            self.assertNotIn("ghp_supersecrettokenvalue1234567890", text)
            path = write_json(root / "validate.json", report)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(["report", "summarize", "--report", str(path)])
            self.assertEqual(code, 0)
            self.assertIn("Nx validation diagnostics", stdout.getvalue())
            bad = write_json(root / "bad.json", {"producer": "validate"})
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code_bad = cli.main(["report", "summarize", "--report", str(bad)])
            self.assertEqual(code_bad, 1)
            self.assertIn("Invalid validate report", output.getvalue())

    def test_task_aggregate_slowest_and_failed_entries_include_cache_and_status(self):
        invocation = {
            "id": "nx-validation",
            "available": True,
            "summary": {"tasksTruncated": False},
            "tasks": [
                {
                    "id": "a:build",
                    "project": "a",
                    "target": "build",
                    "status": "failure",
                    "cache": "local-hit",
                    "durationSeconds": 2.5,
                    "startedAt": "2026-01-01T00:00:00Z",
                    "finishedAt": "2026-01-01T00:00:02.5Z",
                }
            ],
        }
        aggregate = reports.aggregate_nx_invocations([invocation])
        self.assertEqual(aggregate["slowestTasks"][0]["cache"], "local-hit")
        self.assertEqual(
            aggregate["slowestTasks"][0]["startedAt"], "2026-01-01T00:00:00Z"
        )
        self.assertEqual(aggregate["failedTasks"][0]["cache"], "local-hit")
        self.assertEqual(aggregate["failedTasks"][0]["status"], "failure")

    def test_workspace_test_evidence_collects_existing_junit_or_not_collected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
            report_dir.mkdir()
            with chdir(root):
                report = reports.build_validate_report(
                    report_dir, validation_env(), auto_discover_nx=False
                )
            record = {
                item["id"]: item for item in report["evidence"]["tests"]
            }["workspace-tests"]
            self.assertEqual(record["status"], "not-collected")
            self.assertIsNone(record["total"])
            self.assertEqual(reports.validate_producer_report(report), [])

            junit = root / "coverage/workspace/junit.xml"
            junit.parent.mkdir(parents=True)
            junit.write_text(
                '<testsuites tests="5" failures="1" errors="0" skipped="1" time="2.5">'
                '<testsuite tests="5" failures="1" errors="0" skipped="1" time="2.5"/>'
                "</testsuites>"
            )
            with chdir(root):
                collected = reports.build_validate_report(
                    report_dir, validation_env(), auto_discover_nx=False
                )
            record = {
                item["id"]: item for item in collected["evidence"]["tests"]
            }["workspace-tests"]
            self.assertEqual(record["status"], "failed")
            self.assertEqual(record["total"], 5)
            self.assertEqual(record["passed"], 3)
            self.assertEqual(record["failed"], 1)
            self.assertEqual(record["skipped"], 1)
            self.assertEqual(record["durationSeconds"], 2.5)
            self.assertEqual(record["source"], "junit-xml")
            self.assertEqual(reports.validate_producer_report(collected), [])

    def test_empty_coverage_summary_is_not_reported_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
            report_dir.mkdir()
            empty = {
                "schemaVersion": 1,
                "label": ".NET",
                "reports": [],
                "totals": {"linesCovered": 0, "linesTotal": 0},
            }
            write_json(report_dir / "coverage-dotnet.json", empty)
            with chdir(root):
                report = reports.build_validate_report(
                    report_dir, validation_env(), auto_discover_nx=False
                )
            groups = {
                item["id"]: item for item in report["evidence"]["coverage"]["groups"]
            }
            self.assertEqual(groups["dotnet"]["status"], "unavailable")
            self.assertIn("no report entries", groups["dotnet"]["reason"])

            (report_dir / "coverage-verify.log").write_text(
                "No test:coverage projects in scope; no coverage reports required.\n"
            )
            verify_env = {**validation_env(), "VERIFY_COVERAGE_OUTCOME": "success"}
            with chdir(root):
                no_projects = reports.build_validate_report(
                    report_dir,
                    verify_env,
                    auto_discover_nx=False,
                )
            self.assertEqual(no_projects["evidence"]["coverage"]["status"], "not-applicable")
            no_project_groups = {
                item["id"]: item
                for item in no_projects["evidence"]["coverage"]["groups"]
            }
            self.assertEqual(no_project_groups["dotnet"]["status"], "not-applicable")
            self.assertEqual(reports.validate_producer_report(no_projects), [])

    def test_validate_report_handles_missing_and_failure_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
            report_dir.mkdir()
            env = {
                **BASE_ENV,
                "JOB_STATUS": "failure",
                "SCOPE_MODE": "full",
                "VALIDATION_MODE": "full",
                "NX_OUTCOME": "failure",
                "PRE_COMMIT_OUTCOME": "success",
                "FORMAT_NX_OUTCOME": "success",
                "FORMAT_GO_OUTCOME": "success",
                "SHELL_OUTCOME": "success",
                "CONFORMANCE_OUTCOME": "success",
                "DOCS_DUP_OUTCOME": "success",
                "VERIFY_COVERAGE_OUTCOME": "skipped",
            }
            report = reports.build_validate_report(
                report_dir, env, auto_discover_nx=False
            )
            self.assertEqual(reports.validate_producer_report(report), [])
            self.assertEqual(report["status"], "failure")
            nx = report["evidence"]["nx"]
            self.assertFalse(nx["invocations"][0]["available"])
            self.assertEqual(nx["cloud"]["state"], "unavailable")
            self.assertIn("nx-evidence-unavailable", [d["code"] for d in report["diagnostics"]])
            self.assertTrue(any(d["code"] == "nx-task-failure" for d in report["diagnostics"]))
            self.assertEqual(report["evidence"]["coverage"]["status"], "not-run")
            self.assertEqual(report["checks"][-1]["id"], "coverage-verification")

    def test_dual_phase_validation_report_combines_incremental_and_cumulative_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
            incremental_dir = report_dir / "incremental"
            cumulative_dir = report_dir / "cumulative"
            incremental_dir.mkdir(parents=True)
            cumulative_dir.mkdir(parents=True)
            write_json(
                incremental_dir / "nx-run.json",
                {
                    "run": {
                        "command": "nx affected -t lint build format:check",
                        "startTime": "2026-01-01T00:00:00Z",
                        "endTime": "2026-01-01T00:00:02Z",
                    },
                    "tasks": [
                        {
                            "taskId": "web:build",
                            "target": "build",
                            "projectName": "web",
                            "cacheStatus": "cache-miss",
                            "status": 0,
                        },
                        {
                            "taskId": "web:lint",
                            "target": "lint",
                            "projectName": "web",
                            "cacheStatus": "local-cache-hit",
                            "status": 0,
                        },
                    ],
                },
            )
            write_json(
                incremental_dir / "nx-profile.json",
                [
                    {
                        "name": "web:build",
                        "ph": "X",
                        "dur": 1_000_000,
                        "args": {
                            "target": {"project": "web", "target": "build"},
                            "status": "success",
                        },
                    }
                ],
            )
            write_json(
                cumulative_dir / "nx-run.json",
                {
                    "run": {
                        "command": "nx affected -t test:coverage",
                        "startTime": "2026-01-01T00:00:02Z",
                        "endTime": "2026-01-01T00:00:04Z",
                    },
                    "tasks": [
                        {
                            "taskId": "web:test:coverage",
                            "target": "test:coverage",
                            "projectName": "web",
                            "cacheStatus": "cache-miss",
                            "status": 0,
                        }
                    ],
                },
            )
            write_json(
                cumulative_dir / "nx-profile.json",
                [
                    {
                        "name": "web:test:coverage",
                        "ph": "X",
                        "dur": 2_000_000,
                        "args": {
                            "target": {"project": "web", "target": "test:coverage"},
                            "status": "success",
                        },
                    }
                ],
            )
            full_env = {
                **validation_env(),
                "HEAD": SHA,
                "INCREMENTAL_MODE": "affected",
                "INCREMENTAL_BASE": "3" * 40,
                "INCREMENTAL_REASON": "pr-incremental",
                "INCREMENTAL_STATUS": "planned",
                "CUMULATIVE_MODE": "affected",
                "CUMULATIVE_BASE": BASE,
                "CUMULATIVE_REASON": "pr-cumulative",
                "CUMULATIVE_STATUS": "planned",
                "NX_INCREMENTAL_OUTCOME": "success",
                "NX_CUMULATIVE_OUTCOME": "success",
            }
            full_env.pop("NX_OUTCOME", None)
            report = reports.build_validate_report(
                report_dir, full_env, auto_discover_nx=False
            )
            self.assertEqual(reports.validate_producer_report(report), [])
            nx = report["evidence"]["nx"]
            self.assertEqual(
                [item["id"] for item in nx["invocations"]],
                ["nx-incremental", "nx-cumulative"],
            )
            self.assertEqual(nx["aggregate"]["total"], 3)
            self.assertEqual(nx["aggregate"]["localCacheHits"], 1)
            self.assertEqual([item["name"] for item in nx["phases"]], ["incremental", "cumulative"])
            self.assertEqual(nx["phases"][0]["targets"], ["lint", "build", "format:check"])
            self.assertEqual(nx["phases"][1]["targets"], ["test:coverage"])
            self.assertEqual(nx["phases"][0]["base"], "3" * 40)
            self.assertEqual(nx["phases"][1]["base"], BASE)
            self.assertIn("affected -t lint build format:check --base=" + "3" * 40, nx["invocations"][0]["command"])
            self.assertIn("affected -t test:coverage --base=" + BASE, nx["invocations"][1]["command"])
            self.assertEqual(report["scope"]["incremental"]["base"], "3" * 40)
            self.assertEqual(report["scope"]["cumulative"]["base"], BASE)
            checks = {item["id"]: item for item in report["checks"]}
            self.assertEqual(checks["nx-validation"]["status"], "success")

            shutil.rmtree(cumulative_dir)
            failed_env = {
                **full_env,
                "JOB_STATUS": "failure",
                "NX_INCREMENTAL_OUTCOME": "failure",
                "NX_CUMULATIVE_OUTCOME": "skipped",
                "VERIFY_COVERAGE_OUTCOME": "skipped",
            }
            failed_report = reports.build_validate_report(
                report_dir, failed_env, auto_discover_nx=False
            )
            self.assertEqual(reports.validate_producer_report(failed_report), [])
            self.assertEqual(failed_report["status"], "failure")
            failed_checks = {item["id"]: item for item in failed_report["checks"]}
            self.assertEqual(failed_checks["nx-validation"]["status"], "failure")
            failed_nx = failed_report["evidence"]["nx"]
            self.assertEqual(failed_nx["aggregate"]["unavailableInvocations"], 1)
            self.assertEqual(failed_nx["aggregate"]["availableInvocations"], 1)

    def _write_visual_case(self, root: Path) -> tuple[dict[str, str], Path]:
        e2e = root / "dist/.playwright/apps/web-shell"
        e2e.mkdir(parents=True)
        (e2e / "junit.xml").write_text(
            '<testsuites tests="4" failures="0" errors="0" skipped="1" time="3.0">'
            '<testsuite tests="4" failures="0" errors="0" skipped="1" time="3.0"/>'
            "</testsuites>"
        )
        visual_dir = root / "visual"
        visual_dir.mkdir()
        metadata = write_json(
            visual_dir / "metadata.json",
            {
                "current": {
                    "runId": 1,
                    "runUrl": "https://github.com/o/r/actions/runs/1",
                    "commit": SHA,
                    "branch": "feat/x",
                    "capturedAt": "2026-01-01T00:00:00Z",
                    "status": "succeeded",
                    "scope": "affected",
                    "pullRequest": 349,
                },
                "baseline": {
                    "label": "nightly #2",
                    "run": {
                        "runId": 2,
                        "runUrl": "https://github.com/o/r/actions/runs/2",
                        "commit": BASE,
                        "branch": "main",
                        "capturedAt": "2025-12-31T00:00:00Z",
                        "status": "succeeded",
                        "scope": "full",
                    },
                },
                "capture": {"status": "succeeded", "scope": "affected"},
                "comparison": {"status": "compared", "complete": True},
            },
        )
        results = write_json(
            visual_dir / "results.json",
            {
                "summary": {
                    "changed": 2,
                    "new": 1,
                    "removed": 0,
                    "unchanged": 3,
                }
            },
        )
        env = {
            **BASE_ENV,
            "CAPTURE_OUTCOME": "success",
            "BASELINE_OUTCOME": "success",
            "BASELINE_STATUS": "available",
            "BASELINE_REASON": "",
            "BASELINE_LABEL": "nightly #2",
            "BASELINE_RUN_ID": "2",
            "BASELINE_RUN_URL": "https://github.com/o/r/actions/runs/2",
            "BASELINE_COMMIT": BASE,
            "BASELINE_BRANCH": "main",
            "COMPARISON_OUTCOME": "success",
            "PROVENANCE_OUTCOME": "success",
            "VISUAL_ARTIFACT_OUTCOME": "success",
            "TEST_PUBLISH_OUTCOME": "success",
            "TEST_REPORT_URL": "https://github.com/o/r/runs/1",
            "VISUAL_METADATA_PATH": str(metadata),
            "VISUAL_RESULTS_PATH": str(results),
            "VISUAL_APPLICABLE": "true",
            "VISUAL_SCOPE": "affected",
        }
        return env, metadata

    def test_e2e_visual_baseline_states_and_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, _metadata = self._write_visual_case(root)
            with chdir(root):
                report = reports.build_e2e_report("web-e2e", env)
            self.assertEqual(reports.validate_producer_report(report), [])
            self.assertEqual(report["status"], "success")
            test = report["evidence"]["tests"][0]
            self.assertEqual(test["status"], "passed")
            self.assertEqual(test["total"], 4)
            self.assertEqual(test["passed"], 3)
            self.assertEqual(test["skipped"], 1)
            visual = report["evidence"]["visual"]
            self.assertEqual(visual["baseline"]["status"], "valid")
            self.assertEqual(visual["baseline"]["provenance"]["runId"], 2)
            self.assertEqual(visual["comparison"]["comparable"], True)
            self.assertEqual(
                visual["counts"],
                {"changed": 2, "new": 1, "removed": 0, "unchanged": 3},
            )

    def test_e2e_visual_baseline_awaiting_and_invalid_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, metadata = self._write_visual_case(root)
            awaiting_env = {
                **env,
                "BASELINE_STATUS": "awaiting-baseline",
                "BASELINE_REASON": "no prior main artifact",
                "BASELINE_RUN_ID": "",
                "BASELINE_COMMIT": "",
            }
            metadata_payload = load_fixture(metadata)
            metadata_payload["baseline"] = {"label": "unavailable"}
            metadata_payload["comparison"] = {
                "status": "awaiting-baseline",
                "complete": False,
            }
            write_json(metadata, metadata_payload)
            with chdir(root):
                awaiting = reports.build_e2e_report("web-e2e", awaiting_env)
            self.assertEqual(reports.validate_producer_report(awaiting), [])
            awaiting_visual = awaiting["evidence"]["visual"]
            self.assertEqual(
                awaiting_visual["baseline"]["status"], "awaiting-baseline"
            )
            self.assertFalse(awaiting_visual["comparison"]["comparable"])
            self.assertIsNone(awaiting_visual["counts"])
            self.assertIsNone(awaiting_visual["comparison"]["counts"])

            invalid_env = {
                **env,
                "BASELINE_RUN_ID": "",
                "BASELINE_COMMIT": "",
                "BASELINE_OUTCOME": "success",
            }
            write_json(metadata, {**metadata_payload, "baseline": {"label": "bad"}})
            with chdir(root):
                invalid_prov = reports.build_e2e_report("web-e2e", invalid_env)
            self.assertEqual(
                invalid_prov["evidence"]["visual"]["baseline"]["status"], "invalid"
            )
            self.assertIsNone(invalid_prov["evidence"]["visual"]["counts"])

    def test_e2e_visual_non_pr_scope_is_not_applicable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, _metadata = self._write_visual_case(root)
            non_pr_env = {**env, "VISUAL_APPLICABLE": "false", "VISUAL_SCOPE": "full"}
            with chdir(root):
                non_pr = reports.build_e2e_report("web-e2e", non_pr_env)
            self.assertEqual(non_pr["evidence"]["visual"]["status"], "not-applicable")
            self.assertEqual(reports.validate_producer_report(non_pr), [])
            self.assertEqual(non_pr["diagnostics"], [])
            checks = {item["id"]: item for item in non_pr["checks"]}
            self.assertEqual(checks["visual-comparison"]["status"], "not-applicable")

    def test_e2e_no_tests_collected_is_distinct_from_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                **BASE_ENV,
                "E2E_OUTCOME": "success",
                "TEST_PUBLISH_OUTCOME": "success",
            }
            with chdir(root):
                report = reports.build_e2e_report("bff-e2e", env)
            self.assertEqual(report["status"], "success")
            test = report["evidence"]["tests"][0]
            self.assertEqual(test["status"], "not-collected")
            self.assertIsNone(test["total"])
            self.assertEqual(report["diagnostics"][0]["severity"], "warning")
            self.assertEqual(reports.validate_producer_report(report), [])

    def test_failed_or_invalid_e2e_tests_never_become_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            e2e = root / "dist/.playwright/backends/bff"
            e2e.mkdir(parents=True)
            (e2e / "junit.xml").write_text(
                '<testsuites tests="2" failures="1" errors="0" skipped="0" time="1.0">'
                '<testsuite name="bff" tests="2" failures="1" errors="0" skipped="0" time="1.0"/>'
                "</testsuites>"
            )
            env = {
                **BASE_ENV,
                "JOB_STATUS": "failure",
                "E2E_OUTCOME": "failure",
                "TEST_PUBLISH_OUTCOME": "failure",
            }
            with chdir(root):
                failed = reports.build_e2e_report("bff-e2e", env)
            self.assertEqual(failed["status"], "failure")
            self.assertEqual(failed["evidence"]["tests"][0]["status"], "failed")
            self.assertEqual(failed["evidence"]["tests"][0]["failed"], 1)
            checks = {item["id"]: item for item in failed["checks"]}
            self.assertEqual(checks["e2e-tests"]["status"], "failure")
            self.assertEqual(checks["test-publisher"]["status"], "failure")
            self.assertIn(
                "e2e-tests-not-passed",
                [item["code"] for item in failed["diagnostics"]],
            )
            self.assertEqual(reports.validate_producer_report(failed), [])

            (e2e / "junit.xml").write_text("<testsuite")
            with chdir(root):
                invalid = reports.build_e2e_report("bff-e2e", env)
            self.assertEqual(invalid["evidence"]["tests"][0]["status"], "invalid")
            self.assertIn(
                "e2e-tests-not-passed",
                [item["code"] for item in invalid["diagnostics"]],
            )
            self.assertEqual(reports.validate_producer_report(invalid), [])

    def _write_sonar_timing_report(self, root: Path) -> dict[str, str]:
        sonar_path = root / "sonar-verify.json"
        write_json(
            sonar_path,
            {
                "schemaVersion": 1,
                "status": "success",
                "projectKey": "proj",
                "ceTaskId": "T1",
                "analysisId": "A1",
                "gateStatus": "OK",
                "conditions": [],
                "error": None,
                "timings": {
                    "ceTaskWaitSeconds": 5.5,
                    "pollCount": 2,
                    "gateQuerySeconds": 0.4,
                    "totalSeconds": 6.1,
                },
            },
        )
        return {
            **BASE_ENV,
            "SONAR_REPORT_PATH": str(sonar_path),
            "SONAR_BEGIN_OUTCOME": "success",
            "SONAR_BUILD_OUTCOME": "success",
            "SONAR_END_OUTCOME": "success",
            "SONAR_VERIFY_OUTCOME": "success",
            "SONAR_PREPARE_MS": "24000",
            "SONAR_SCANNER_INSTALL_MS": "2500",
            "SONAR_BEGIN_MS": "7000",
            "SONAR_BUILD_MS": "33000",
            "SONAR_END_MS": "79000",
            "SONAR_VERIFY_MS": "1800",
            "SONAR_TOTAL_MS": "147300",
        }

    def test_sonar_phase_and_verifier_timings_are_bounded_and_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_env = self._write_sonar_timing_report(Path(tmp))
            report = reports.build_sonar_report(base_env)
            self.assertEqual(reports.validate_producer_report(report), [])
            sonar = report["evidence"]["sonar"]
            self.assertEqual(sonar["status"], "success")
            timings = sonar["phaseTimings"]
            self.assertEqual(timings["status"], "available")
            self.assertIsNone(timings["reason"])
            self.assertEqual(timings["totalSeconds"], 147.3)
            self.assertEqual(
                [item["id"] for item in timings["phases"]],
                ["prepare", "scanner-install", "begin", "build", "end", "verify"],
            )
            self.assertEqual(timings["phases"][0]["durationSeconds"], 24.0)
            self.assertEqual(sonar["verifierTimings"]["ceTaskWaitSeconds"], 5.5)
            self.assertEqual(sonar["verifierTimings"]["pollCount"], 2)
            self.assertEqual(sonar["verifierTimings"]["gateQuerySeconds"], 0.4)
            checks = {item["id"]: item for item in report["checks"]}
            self.assertEqual(checks["sonar-begin"]["durationSeconds"], 7.0)
            self.assertEqual(checks["sonar-build"]["durationSeconds"], 33.0)
            self.assertEqual(checks["sonar-end"]["durationSeconds"], 79.0)
            self.assertEqual(checks["sonar-gate"]["durationSeconds"], 1.8)

            legacy_env = {
                key: value
                for key, value in base_env.items()
                if not key.endswith("_MS")
            }
            legacy = reports.build_sonar_report(legacy_env)
            self.assertEqual(reports.validate_producer_report(legacy), [])
            legacy_timings = legacy["evidence"]["sonar"]["phaseTimings"]
            self.assertEqual(legacy_timings["status"], "not-collected")
            self.assertEqual(legacy_timings["phases"], [])
            self.assertIsNone(legacy_timings["totalSeconds"])

    def test_sonar_phase_timings_partial_and_invalid_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_env = self._write_sonar_timing_report(root)
            partial_env = {
                **base_env,
                "SONAR_PREPARE_MS": "abc",
                "SONAR_BEGIN_MS": "-5",
                "SONAR_BUILD_MS": "999999999999",
                "SONAR_END_MS": "NaN",
                "SONAR_TOTAL_MS": "1e3",
            }
            partial = reports.build_sonar_report(partial_env)
            self.assertEqual(reports.validate_producer_report(partial), [])
            partial_timings = partial["evidence"]["sonar"]["phaseTimings"]
            self.assertEqual(partial_timings["status"], "partial")
            self.assertIn("missing or invalid", partial_timings["reason"])
            self.assertEqual(
                [item["id"] for item in partial_timings["phases"]],
                ["scanner-install", "verify"],
            )
            self.assertIsNone(partial_timings["totalSeconds"])

            invalid_all = reports.build_sonar_report(
                {
                    **base_env,
                    "SONAR_PREPARE_MS": "not-a-number",
                    "SONAR_SCANNER_INSTALL_MS": "",
                    "SONAR_BEGIN_MS": "0x10",
                    "SONAR_BUILD_MS": "Infinity",
                    "SONAR_END_MS": "1e9",
                    "SONAR_VERIFY_MS": "-1",
                    "SONAR_TOTAL_MS": "bad",
                }
            )
            self.assertEqual(reports.validate_producer_report(invalid_all), [])
            self.assertEqual(
                invalid_all["evidence"]["sonar"]["phaseTimings"]["status"],
                "not-collected",
            )
            self.assertIn(
                "missing or invalid",
                invalid_all["evidence"]["sonar"]["phaseTimings"]["reason"],
            )

            invalid_payload_path = root / "invalid-timings.json"
            write_json(
                invalid_payload_path,
                {
                    "schemaVersion": 1,
                    "status": "success",
                    "projectKey": "proj",
                    "ceTaskId": "T1",
                    "analysisId": "A1",
                    "gateStatus": "OK",
                    "conditions": [],
                    "error": None,
                    "timings": {
                        "ceTaskWaitSeconds": -5,
                        "pollCount": 999999999,
                        "gateQuerySeconds": "bad",
                        "totalSeconds": 100000000,
                    },
                },
            )
            cleaned = reports.build_sonar_report(
                {**base_env, "SONAR_REPORT_PATH": str(invalid_payload_path)}
            )
            self.assertEqual(reports.validate_producer_report(cleaned), [])
            verifier = cleaned["evidence"]["sonar"]["verifierTimings"]
            self.assertIsNone(verifier["ceTaskWaitSeconds"])
            self.assertIsNone(verifier["pollCount"])
            self.assertIsNone(verifier["gateQuerySeconds"])
            self.assertIsNone(verifier["totalSeconds"])

    def test_sonar_phase_timings_validation_rejects_malformed_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_env = self._write_sonar_timing_report(Path(tmp))
            report = reports.build_sonar_report(base_env)
            broken = json.loads(json.dumps(report))
            broken["evidence"]["sonar"]["phaseTimings"]["status"] = "made-up"
            broken["evidence"]["sonar"]["phaseTimings"]["phases"][0]["durationSeconds"] = -1
            broken["evidence"]["sonar"]["phaseTimings"]["totalSeconds"] = "123"
            broken["evidence"]["sonar"]["verifierTimings"]["pollCount"] = -2
            errors = reports.validate_producer_report(broken)
            self.assertTrue(any("phaseTimings.status" in item for item in errors))
            self.assertTrue(any("durationSeconds" in item for item in errors))
            self.assertTrue(any("phaseTimings.totalSeconds" in item for item in errors))
            self.assertTrue(any("verifierTimings.pollCount" in item for item in errors))

            duplicate = json.loads(json.dumps(report))
            duplicate["evidence"]["sonar"]["phaseTimings"]["phases"].append(
                duplicate["evidence"]["sonar"]["phaseTimings"]["phases"][0]
            )
            self.assertTrue(
                any(
                    "phaseTimings.phases" in item
                    for item in reports.validate_producer_report(duplicate)
                )
            )

    def _scanner_env(self, root: Path) -> dict[str, str]:
        sonar_path = root / "sonar-verify.json"
        write_json(
            sonar_path,
            {
                "schemaVersion": 1,
                "status": "success",
                "projectKey": "proj",
                "ceTaskId": "T1",
                "analysisId": "A1",
                "gateStatus": "OK",
                "conditions": [
                    {
                        "metric": "new_bugs",
                        "actualValue": "0",
                        "comparator": "GT",
                        "errorThreshold": "0",
                        "status": "OK",
                    }
                ],
                "error": None,
            },
        )
        return {
            **BASE_ENV,
            "SONAR_REPORT_PATH": str(sonar_path),
            "SONAR_BEGIN_OUTCOME": "success",
            "SONAR_BUILD_OUTCOME": "success",
            "SONAR_END_OUTCOME": "success",
            "SONAR_VERIFY_OUTCOME": "success",
            "SONAR_SCANNER_MODE": "full-dotnet-scanner-build",
            "SONAR_SCANNER_CLASSIFICATION": "no-dotnet-impact",
            "SONAR_SCANNER_REASON": "no-dotnet-impact-verified",
            "SONAR_SCANNER_FALLBACK_REASON": "build-free-equivalent-not-proven",
            "SONAR_SCANNER_BUILD_REQUIRED": "true",
            "SONAR_SCANNER_BUILD_FREE_ELIGIBLE": "true",
            "SONAR_SCANNER_PROOF": json.dumps(
                {
                    "candidatePlan": {
                        "status": "planned",
                        "scopeMode": "affected",
                        "validationMode": "affected",
                        "validationStatus": "planned",
                        "validationConservative": False,
                        "hasDotnetTasks": False,
                        "affectedProjectsKnown": True,
                        "cumulativeBase": BASE,
                        "head": SHA,
                    },
                    "changedFiles": {
                        "status": "available",
                        "count": 1,
                        "matchedInputs": [],
                        "matchedInputsTruncated": False,
                        "categories": [],
                        "reason": None,
                    },
                    "vendorConstraints": {
                        "generalCliSupportsDotnet": False,
                        "dotnetScannerRequiresBuild": True,
                        "buildFreeEquivalentProven": False,
                        "supportedIncrementalCacheDefault": True,
                    },
                }
            ),
        }

    def test_sonar_scanner_evidence_is_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sonar_env = self._scanner_env(root)
            sonar = reports.build_sonar_report(sonar_env)
            self.assertEqual(reports.validate_producer_report(sonar), [])
            self.assertEqual(sonar["evidence"]["sonar"]["status"], "success")
            self.assertEqual(sonar["evidence"]["sonar"]["analysisId"], "A1")
            scanner = sonar["evidence"]["sonar"]["scanner"]
            self.assertEqual(scanner["mode"], "full-dotnet-scanner-build")
            self.assertEqual(scanner["classification"], "no-dotnet-impact")
            self.assertTrue(scanner["buildRequired"])
            self.assertTrue(scanner["buildFreeEligible"])
            self.assertEqual(
                scanner["proof"]["vendorConstraints"]["buildFreeEquivalentProven"],
                False,
            )
            self.assertIn("sonarcloud.io", sonar["links"][1]["url"])

            unknown_scanner = reports.build_sonar_report(
                {
                    key: value
                    for key, value in sonar_env.items()
                    if not key.startswith("SONAR_SCANNER_")
                }
            )
            self.assertTrue(unknown_scanner["evidence"]["sonar"]["scanner"]["buildRequired"])
            self.assertFalse(
                unknown_scanner["evidence"]["sonar"]["scanner"]["buildFreeEligible"]
            )
            self.assertEqual(
                unknown_scanner["evidence"]["sonar"]["scanner"]["mode"], "unknown"
            )
            self.assertEqual(reports.validate_producer_report(unknown_scanner), [])
            invalid_scanner = json.loads(json.dumps(sonar))
            invalid_scanner["evidence"]["sonar"]["scanner"]["mode"] = "general-cli"
            errors = reports.validate_producer_report(invalid_scanner)
            self.assertTrue(any("scanner.mode" in item for item in errors))

            failed_sonar = reports.build_sonar_report(
                {
                    **sonar_env,
                    "JOB_STATUS": "failure",
                    "SONAR_VERIFY_OUTCOME": "failure",
                    "SONAR_REPORT_PATH": str(root / "missing.json"),
                }
            )
            self.assertEqual(failed_sonar["status"], "failure")
            self.assertEqual(failed_sonar["evidence"]["sonar"]["status"], "unavailable")
            self.assertEqual(reports.validate_producer_report(failed_sonar), [])

    def test_sonar_image_and_required_builders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image_env = {
                **BASE_ENV,
                "IMAGE_MODE": "build",
                "IMAGE_REASON": "matched-inputs",
                "IMAGE_SCOPE_MODE": "affected",
                "IMAGE_SCOPE_BASE": BASE,
                "IMAGE_SCOPE_HEAD": SHA,
                "IMAGE_MATCHED": ".github/docker/workspace/Dockerfile,.github/workflows/ci.yml",
                "IMAGE_BUILD_OUTCOME": "success",
                "IMAGE_SMOKE_OUTCOME": "success",
                "IMAGE_ID": "sha256:abc",
                "IMAGE_CANDIDATE_REF": "memorywell-workspace:candidate-2116b7d",
            }
            image = reports.build_ci_image_report(image_env)
            self.assertEqual(reports.validate_producer_report(image), [])
            self.assertEqual(image["status"], "success")
            self.assertEqual(image["evidence"]["image"]["imageId"], "sha256:abc")
            self.assertEqual(len(image["evidence"]["image"]["matchedInputs"]), 2)

            skip_image = reports.build_ci_image_report(
                {
                    **BASE_ENV,
                    "IMAGE_MODE": "skip",
                    "IMAGE_REASON": "unrelated-changes",
                    "IMAGE_NOOP_OUTCOME": "success",
                }
            )
            self.assertEqual(skip_image["status"], "success")
            self.assertEqual(skip_image["checks"][0]["status"], "not-applicable")
            self.assertEqual(skip_image["evidence"]["image"]["status"], "not-applicable")
            self.assertEqual(reports.validate_producer_report(skip_image), [])

            required = reports.build_required_report(
                {
                    **BASE_ENV,
                    "PREFLIGHT_RESULT": "success",
                    "VALIDATE_RESULT": "success",
                    "WEB_E2E_RESULT": "success",
                    "BFF_E2E_RESULT": "success",
                    "SONAR_RESULT": "success",
                    "CI_IMAGE_RESULT": "success",
                    "FORK_PR": "false",
                }
            )
            self.assertEqual(reports.validate_producer_report(required), [])
            self.assertEqual(required["status"], "success")
            self.assertTrue(required["evidence"]["gate"]["authoritative"])

            fork_required = reports.build_required_report(
                {
                    **BASE_ENV,
                    "PREFLIGHT_RESULT": "success",
                    "VALIDATE_RESULT": "success",
                    "WEB_E2E_RESULT": "success",
                    "BFF_E2E_RESULT": "success",
                    "SONAR_RESULT": "skipped",
                    "CI_IMAGE_RESULT": "success",
                    "FORK_PR": "true",
                }
            )
            self.assertEqual(fork_required["status"], "failure")
            self.assertEqual(
                fork_required["evidence"]["gate"]["failedJobs"], ["sonar"]
            )
            sonar_check = [
                item for item in fork_required["checks"] if item["id"] == "gate-sonar"
            ][0]
            self.assertEqual(sonar_check["status"], "skipped")
            self.assertIn("fork pull requests", sonar_check["reason"])


class RequiredGateTests(unittest.TestCase):
    def _env(self, **overrides: str) -> dict[str, str]:
        env = {
            **BASE_ENV,
            "PREFLIGHT_RESULT": "success",
            "VALIDATE_RESULT": "success",
            "WEB_E2E_RESULT": "success",
            "BFF_E2E_RESULT": "success",
            "SONAR_RESULT": "success",
            "FORK_PR": "false",
        }
        env.update(overrides)
        return env

    def _cli_gate(self, **overrides: str) -> tuple[int, str]:
        args = ["required-gate"]
        for key, flag in [
            ("PREFLIGHT_RESULT", "--preflight-result"),
            ("VALIDATE_RESULT", "--validate-result"),
            ("WEB_E2E_RESULT", "--web-e2e-result"),
            ("BFF_E2E_RESULT", "--bff-e2e-result"),
            ("SONAR_RESULT", "--sonar-result"),
            ("FORK_PR", "--fork-pr"),
        ]:
            value = overrides.get(key, self._env()[key])
            args.extend([flag, value])
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = cli.main(args)
        return code, stdout.getvalue()

    def test_gate_success_failure_and_cli_exit(self):
        success = reports.evaluate_required_gate(self._env())
        self.assertEqual(success["status"], "success")
        self.assertEqual(success["failedJobs"], [])
        self.assertEqual(success["diagnostics"], [])
        code, output = self._cli_gate()
        self.assertEqual(code, 0)
        self.assertIn("Required CI gate passed.", output)
        self.assertNotIn("::error::", output)

        failed = reports.evaluate_required_gate(
            self._env(VALIDATE_RESULT="failure")
        )
        self.assertEqual(failed["status"], "failure")
        self.assertEqual(failed["failedJobs"], ["validate"])
        self.assertEqual(failed["diagnostics"][0]["severity"], "error")
        self.assertEqual(failed["diagnostics"][0]["code"], "required-job-not-succeeded")
        code, output = self._cli_gate(VALIDATE_RESULT="failure")
        self.assertEqual(code, 1)
        self.assertIn("::error::", output)
        self.assertIn("Required job 'validate' did not succeed (result: failure).", output)

    def test_all_cancelled_is_cancelled_not_failure_and_fails_closed_in_gate_cli(self):
        env = self._env(
            PREFLIGHT_RESULT="cancelled",
            VALIDATE_RESULT="cancelled",
            WEB_E2E_RESULT="cancelled",
            BFF_E2E_RESULT="cancelled",
            SONAR_RESULT="cancelled",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "cancelled")
        self.assertEqual(
            decision["failedJobs"],
            ["preflight", "validate", "web-e2e", "bff-e2e", "sonar"],
        )
        self.assertTrue(
            all(item["severity"] == "warning" for item in decision["diagnostics"])
        )
        self.assertTrue(
            all(item["code"] == "required-job-cancelled" for item in decision["diagnostics"])
        )
        builder_env = {
            **env,
            "JOB_STATUS": "cancelled",
        }
        report = reports.build_required_report(builder_env)
        self.assertEqual(report["status"], "cancelled")
        self.assertEqual(reports.validate_producer_report(report), [])
        self.assertEqual(report["evidence"]["gate"]["status"], "cancelled")
        gate_check = [item for item in report["checks"] if item["id"] == "required-gate"][0]
        self.assertEqual(gate_check["status"], "cancelled")
        self.assertIn("did not validate", gate_check["reason"])
        self.assertTrue(
            all(item["severity"] == "warning" for item in report["diagnostics"])
        )
        code, output = self._cli_gate(
            PREFLIGHT_RESULT="cancelled",
            VALIDATE_RESULT="cancelled",
            WEB_E2E_RESULT="cancelled",
            BFF_E2E_RESULT="cancelled",
            SONAR_RESULT="cancelled",
        )
        self.assertEqual(code, 1)
        self.assertIn("::warning::", output)
        self.assertNotIn("::error::", output)
        self.assertIn("failing closed", output)

    def test_mixed_failure_and_cancellation_stays_failure(self):
        env = self._env(
            VALIDATE_RESULT="failure",
            WEB_E2E_RESULT="cancelled",
            BFF_E2E_RESULT="cancelled",
            SONAR_RESULT="cancelled",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "failure")
        codes = [item["code"] for item in decision["diagnostics"]]
        self.assertEqual(codes.count("required-job-not-succeeded"), 1)
        self.assertEqual(codes.count("required-job-cancelled"), 3)
        severity = {
            item["checkId"]: item["severity"] for item in decision["diagnostics"]
        }
        self.assertEqual(severity["gate-validate"], "error")
        self.assertEqual(severity["gate-web-e2e"], "warning")
        report = reports.build_required_report({**env, "JOB_STATUS": "failure"})
        self.assertEqual(report["status"], "failure")
        self.assertEqual(reports.validate_producer_report(report), [])
        code, output = self._cli_gate(
            VALIDATE_RESULT="failure",
            WEB_E2E_RESULT="cancelled",
            BFF_E2E_RESULT="cancelled",
            SONAR_RESULT="cancelled",
        )
        self.assertEqual(code, 1)
        self.assertIn("::error::Required job 'validate'", output)
        self.assertIn("::warning::Required job 'web-e2e' was cancelled", output)

    def test_cancellation_without_failure_is_cancelled_but_non_passing(self):
        decision = reports.evaluate_required_gate(
            self._env(WEB_E2E_RESULT="cancelled", SONAR_RESULT="cancelled")
        )
        self.assertEqual(decision["status"], "cancelled")
        self.assertEqual(decision["failedJobs"], ["web-e2e", "sonar"])
        self.assertTrue(
            all(item["severity"] == "warning" for item in decision["diagnostics"])
        )

    def test_skipped_missing_and_fork_cases_fail_closed(self):
        cases = [
            {"SONAR_RESULT": "skipped", "FORK_PR": "true"},
            {"WEB_E2E_RESULT": "skipped"},
            {"BFF_E2E_RESULT": "skipped"},
            {"VALIDATE_RESULT": "missing"},
            {"SONAR_RESULT": "unknown"},
            {"SONAR_RESULT": "skipped", "FORK_PR": "true"},
        ]
        for overrides in cases:
            decision = reports.evaluate_required_gate(self._env(**overrides))
            self.assertEqual(decision["status"], "failure", overrides)
            self.assertTrue(decision["failedJobs"], overrides)
            self.assertTrue(
                all(item["severity"] == "error" for item in decision["diagnostics"]),
                overrides,
            )
        fork = reports.evaluate_required_gate(
            self._env(SONAR_RESULT="skipped", FORK_PR="true")
        )
        self.assertEqual(fork["failedJobs"], ["sonar"])
        sonar_check = [item for item in fork["checks"] if item["id"] == "gate-sonar"][0]
        self.assertEqual(sonar_check["status"], "skipped")
        self.assertIn("fork pull requests", sonar_check["reason"])
        code, output = self._cli_gate(SONAR_RESULT="skipped", FORK_PR="true")
        self.assertEqual(code, 1)
        self.assertIn("fork pull requests", output)

    def test_aggregate_and_dashboard_preserve_cancelled_gate_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = self._env(
                PREFLIGHT_RESULT="cancelled",
                VALIDATE_RESULT="cancelled",
                WEB_E2E_RESULT="cancelled",
                BFF_E2E_RESULT="cancelled",
                SONAR_RESULT="cancelled",
                JOB_STATUS="cancelled",
            )
            cancelled_required = reports.build_required_report(env)
            required_path = write_json(root / "required.json", cancelled_required)
            aggregate = reports.aggregate_reports(
                [
                    ("validate", REFERENCE / "validate.json"),
                    ("web-e2e", REFERENCE / "web-e2e.json"),
                    ("bff-e2e", REFERENCE / "bff-e2e.json"),
                    ("sonar", REFERENCE / "sonar.json"),
                    ("required", required_path),
                ],
                expected_repository="peterjokumsen/memorywell",
                expected_run_id=51279026798,
                expected_run_attempt=1,
                expected_candidate_sha=SHA,
            )
            self.assertEqual(reports.validate_workflow_report(aggregate), [])
            self.assertEqual(aggregate["status"], "cancelled")
            self.assertEqual(aggregate["evidence"]["gate"]["status"], "cancelled")
            rendered = dashboard.render_workflow_report(aggregate)
            self.assertIn("**CANCELLED**", rendered)
            self.assertIn("Required gate was cancelled", rendered)
            self.assertIn("**Required gate cancelled**", rendered)
            self.assertNotIn("**Required gate failed**", rendered)


class ContractValidationTests(unittest.TestCase):
    def test_reference_fixtures_are_valid(self):
        for path in sorted(REFERENCE.glob("*.json")):
            report = load_fixture(path)
            self.assertEqual(
                reports.validate_producer_report(report), [], path.name
            )
        workflow = load_fixture(WORKFLOW_REFERENCE)
        self.assertEqual(reports.validate_workflow_report(workflow), [])
        self.assertEqual(workflow["status"], "success")
        self.assertEqual(workflow["reportingStatus"], "complete")

    def test_invalid_contracts_are_rejected(self):
        base = load_fixture(REFERENCE / "validate.json")
        mutations = [
            ("schemaVersion", lambda r: r.update({"schemaVersion": 2})),
            ("status", lambda r: r.update({"status": "ok"})),
            ("producer", lambda r: r.update({"producer": "unknown"})),
            ("candidate sha", lambda r: r["run"]["candidate"].update({"sha": "abc"})),
            ("run id", lambda r: r["run"].update({"runId": 0})),
            ("url", lambda r: r.update({"links": [{"label": "x", "url": "javascript:alert(1)", "kind": "run"}]})),
            (
                "evidence owner",
                lambda r: r["evidence"].update(
                    {"sonar": {"status": "success", "conditions": []}}
                ),
            ),
            (
                "resource units",
                lambda r: r["evidence"]["nx"]["resourceUsage"].update(
                    {"status": "available", "samples": 0}
                ),
            ),
        ]
        for name, mutate in mutations:
            payload = json.loads(json.dumps(base))
            mutate(payload)
            errors = reports.validate_producer_report(payload)
            self.assertTrue(errors, name)

        missing_scope = json.loads(json.dumps(base))
        missing_scope["scope"] = None
        self.assertTrue(reports.validate_producer_report(missing_scope))

        visual = load_fixture(REFERENCE / "web-e2e.json")
        visual["evidence"]["visual"]["comparison"]["comparable"] = False
        self.assertTrue(reports.validate_producer_report(visual))
        visual = load_fixture(REFERENCE / "web-e2e.json")
        visual["evidence"]["visual"]["counts"]["changed"] = -1
        self.assertTrue(reports.validate_producer_report(visual))

        workflow = load_fixture(WORKFLOW_REFERENCE)
        for mutate in (
            lambda r: r.update({"kind": "wrong"}),
            lambda r: r.update({"reportingStatus": "done"}),
            lambda r: r.update({"diagnostics": [{"severity": "fatal", "code": "x", "message": "y"}]}),
        ):
            payload = json.loads(json.dumps(workflow))
            mutate(payload)
            self.assertTrue(reports.validate_workflow_report(payload))


class AggregationTests(unittest.TestCase):
    def reference_sources(self) -> list[tuple[str, Path]]:
        return [(path.stem, path) for path in sorted(REFERENCE.glob("*.json"))]

    def test_reference_aggregate_values_and_links(self):
        timing = {
            "status": "available",
            "reason": None,
            "source": "github-actions-api",
            "scope": "elapsed through report generation (not final workflow wall time)",
            "now": "2026-12-23T07:53:16Z",
            "jobs": [
                {
                    "id": 1,
                    "name": "Validate workspace",
                    "status": "completed",
                    "conclusion": "success",
                    "startedAt": "2026-12-23T07:45:01Z",
                    "completedAt": "2026-12-23T07:50:02Z",
                    "durationSeconds": 301.0,
                    "url": "https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/1",
                }
            ],
            "elapsedSeconds": 496.0,
            "completedJobSeconds": 301.0,
        }
        aggregate = reports.aggregate_reports(
            self.reference_sources(),
            expected_repository="peterjokumsen/memorywell",
            expected_run_id=51279026798,
            expected_run_attempt=1,
            expected_candidate_sha=SHA,
            fetch_run_timings=True,
            timing_fetcher=lambda r, i, a: timing,
        )
        self.assertEqual(reports.validate_workflow_report(aggregate), [])
        self.assertEqual(aggregate["status"], "success")
        self.assertEqual(aggregate["reportingStatus"], "complete")
        self.assertEqual(aggregate["noAffected"], False)
        self.assertEqual(
            [item["producer"] for item in aggregate["producers"]],
            ["validate", "web-e2e", "bff-e2e", "sonar", "ci-image", "required"],
        )
        nx = aggregate["evidence"]["nx"]
        self.assertEqual(nx["aggregate"]["total"], 69)
        self.assertEqual(nx["aggregate"]["remoteCacheHits"], 7)
        self.assertEqual(nx["aggregate"]["cacheHitRatePercent"], round(7 / 67 * 100, 2))
        self.assertEqual(nx["resourceUsage"]["status"], "unavailable")
        self.assertEqual(nx["cloud"]["runUrl"], "https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1")
        tests = {item["id"]: item for item in aggregate["evidence"]["tests"]}
        self.assertEqual(tests["web-e2e"]["passed"], 199)
        self.assertEqual(tests["bff-e2e"]["passed"], 6)
        self.assertEqual(tests["workspace-tests"]["status"], "not-collected")
        self.assertIsNone(tests["workspace-tests"]["total"])
        visual = aggregate["evidence"]["visual"]
        self.assertEqual(visual["baseline"]["status"], "valid")
        self.assertEqual(visual["counts"]["changed"], 38)
        self.assertEqual(visual["counts"]["new"], 54)
        self.assertEqual(visual["counts"]["removed"], 0)
        self.assertEqual(visual["counts"]["unchanged"], 42)
        self.assertEqual(aggregate["evidence"]["sonar"]["gateStatus"], "OK")
        self.assertEqual(aggregate["evidence"]["image"]["mode"], "build")
        self.assertEqual(aggregate["timings"]["status"], "available")
        self.assertEqual(aggregate["timings"]["elapsedSeconds"], 496.0)
        urls = {link["url"] for link in aggregate["links"]}
        self.assertIn(
            "https://github.com/peterjokumsen/memorywell/actions/runs/51279026798",
            urls,
        )
        self.assertIn("https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1", urls)
        self.assertIn("https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/1", urls)
        rendered_fixture = load_fixture(WORKFLOW_REFERENCE)
        self.assertEqual(rendered_fixture["evidence"]["nx"]["aggregate"]["total"], 69)

    def test_failure_image_with_green_sonar_remains_failure(self):
        sources = [(path.stem, path) for path in sorted(FAILURE_IMAGE.glob("*.json"))]
        aggregate = reports.aggregate_reports(
            sources,
            expected_repository="peterjokumsen/memorywell",
            expected_run_id=51279026798,
            expected_run_attempt=1,
            expected_candidate_sha=SHA,
        )
        self.assertEqual(reports.validate_workflow_report(aggregate), [])
        self.assertEqual(aggregate["status"], "failure")
        self.assertEqual(aggregate["evidence"]["gate"]["status"], "failure")
        self.assertEqual(aggregate["evidence"]["gate"]["failedJobs"], ["ci-image"])
        self.assertEqual(aggregate["evidence"]["sonar"]["status"], "success")
        self.assertEqual(aggregate["evidence"]["image"]["status"], "failure")
        codes = [item["code"] for item in aggregate["diagnostics"]]
        self.assertIn("gate-failed", codes)
        self.assertIn("image-validation-not-passed", codes)

    def test_stale_mismatched_duplicate_and_missing_reports_are_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in REFERENCE.glob("*.json"):
                write_json(root / path.name, load_fixture(path))
            stale = load_fixture(REFERENCE / "web-e2e.json")
            stale["run"]["candidate"]["sha"] = "f" * 40
            write_json(root / "web-e2e.json", stale)
            stale_attempt = load_fixture(REFERENCE / "bff-e2e.json")
            stale_attempt["run"]["runAttempt"] = 2
            write_json(root / "bff-e2e.json", stale_attempt)
            # Duplicate the validate report under another file name.
            write_json(root / "zz-validate.json", load_fixture(REFERENCE / "validate.json"))
            # Remove the sonar report entirely.
            (root / "sonar.json").unlink()
            # Malformed JSON report for ci-image.
            (root / "ci-image.json").write_text("{not json")
            sources = [(path.stem, path) for path in sorted(root.glob("*.json"))]
            aggregate = reports.aggregate_reports(
                sources,
                expected_repository="peterjokumsen/memorywell",
                expected_run_id=51279026798,
                expected_run_attempt=1,
                expected_candidate_sha=SHA,
            )
            self.assertEqual(reports.validate_workflow_report(aggregate), [])
            self.assertEqual(aggregate["reportingStatus"], "partial")
            invalid = {item["producer"] for item in aggregate["invalidProducers"]}
            self.assertIn("web-e2e", invalid)
            self.assertIn("bff-e2e", invalid)
            self.assertIn("validate", invalid)
            self.assertIn("ci-image", invalid)
            self.assertIn("sonar", aggregate["missingProducers"])
            self.assertIn("web-e2e", aggregate["missingProducers"])
            self.assertNotIn("web-e2e", [item["producer"] for item in aggregate["producers"]])
            codes = [item["code"] for item in aggregate["diagnostics"]]
            self.assertIn("stale-or-mismatched-report", codes)
            self.assertIn("duplicate-report", codes)
            self.assertIn("invalid-report", codes)
            self.assertIn("missing-report", codes)
            # Gate report is still valid and authoritative, even though reports are partial.
            self.assertEqual(aggregate["status"], "success")
            self.assertEqual(aggregate["evidence"]["gate"]["status"], "success")
            self.assertNotIn("visual", aggregate["evidence"])
            self.assertIn("nx", aggregate["evidence"])

    def test_no_reports_and_timing_failure_do_not_invent_success(self):
        aggregate = reports.aggregate_reports(
            [],
            expected_repository="peterjokumsen/memorywell",
            expected_run_id=51279026798,
            expected_run_attempt=1,
            expected_candidate_sha=SHA,
            fetch_run_timings=True,
            timing_fetcher=lambda r, i, a: {
                "status": "unavailable",
                "reason": "api error",
                "source": "github-actions-api",
            },
            fallback_run={
                **reports._run_context(BASE_ENV),
            },
        )
        self.assertEqual(reports.validate_workflow_report(aggregate), [])
        self.assertEqual(aggregate["status"], "unknown")
        self.assertEqual(aggregate["reportingStatus"], "invalid")
        self.assertEqual(aggregate["evidence"]["gate"]["status"], "unknown")
        self.assertEqual(aggregate["timings"]["status"], "unavailable")
        self.assertEqual(
            aggregate["missingProducers"],
            ["validate", "web-e2e", "bff-e2e", "sonar", "required"],
        )

    def _aggregate_nx_case(
        self,
        root: Path,
        name: str,
        run_text: str | None = None,
        profile_text: str | None = None,
    ) -> dict:
        report_dir = root / name
        report_dir.mkdir()
        if run_text is not None:
            (report_dir / "nx-run.json").write_text(run_text)
        if profile_text is not None:
            (report_dir / "nx-profile.json").write_text(profile_text)
        validate = reports.build_validate_report(
            report_dir, validation_env(), auto_discover_nx=False
        )
        self.assertEqual(reports.validate_producer_report(validate), [])
        path = write_json(root / f"{name}-validate.json", validate)
        return aggregate_with_required(path)

    def test_missing_or_malformed_nx_metadata_is_not_no_affected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, run_text, profile_text in (
                ("missing", None, None),
                ("malformed", "{bad", "{bad"),
            ):
                with self.subTest(case=name):
                    aggregate = self._aggregate_nx_case(
                        root, name, run_text, profile_text
                    )
                    nx_aggregate = aggregate["evidence"]["nx"]["aggregate"]
                    self.assertEqual(aggregate["status"], "success")
                    self.assertIsNone(aggregate["noAffected"])
                    self.assertIsNone(nx_aggregate["total"])
                    self.assertEqual(nx_aggregate["availableInvocations"], 0)
                    self.assertEqual(nx_aggregate["unavailableInvocations"], 1)
                    self.assertFalse(nx_aggregate["tasksAvailable"])
                    self.assertTrue(nx_aggregate["incompatibleData"])

    def test_incomplete_nx_task_metadata_is_unknown_not_no_affected(self):
        with tempfile.TemporaryDirectory() as tmp:
            aggregate = self._aggregate_nx_case(Path(tmp), "partial", None, "[]")
        nx_aggregate = aggregate["evidence"]["nx"]["aggregate"]
        self.assertEqual(aggregate["status"], "success")
        self.assertIsNone(aggregate["noAffected"])
        self.assertEqual(nx_aggregate["total"], 0)
        self.assertEqual(nx_aggregate["availableInvocations"], 1)
        self.assertEqual(nx_aggregate["incompleteInvocations"], 1)
        self.assertTrue(nx_aggregate["tasksAvailable"])
        self.assertTrue(nx_aggregate["incompatibleData"])

    def test_verified_empty_task_graph_is_no_affected(self):
        with tempfile.TemporaryDirectory() as tmp:
            aggregate = self._aggregate_nx_case(
                Path(tmp),
                "empty",
                json.dumps(
                    {
                        "run": {
                            "command": "nx affected -t lint build format:check test:coverage",
                            "startTime": "2026-01-01T00:00:00Z",
                            "endTime": "2026-01-01T00:00:01Z",
                        },
                        "tasks": [],
                    }
                ),
                "[]",
            )
        nx_aggregate = aggregate["evidence"]["nx"]["aggregate"]
        self.assertEqual(aggregate["status"], "success")
        self.assertEqual(aggregate["noAffected"], True)
        self.assertEqual(nx_aggregate["total"], 0)
        self.assertEqual(nx_aggregate["availableInvocations"], 1)
        self.assertEqual(nx_aggregate["unavailableInvocations"], 0)
        self.assertEqual(nx_aggregate["incompleteInvocations"], 0)
        self.assertTrue(nx_aggregate["tasksAvailable"])
        self.assertFalse(nx_aggregate["incompatibleData"])

    def test_mixed_invocations_cache_metrics_no_double_counting(self):
        invocation_one = {
            "id": "one",
            "available": True,
            "summary": {"tasksTruncated": False},
            "tasks": [
                {"id": "a:build", "project": "a", "target": "build", "status": "success", "cache": "remote-hit", "durationSeconds": 2.0},
                {"id": "a:lint", "project": "a", "target": "lint", "status": "success", "cache": "miss", "durationSeconds": 1.0},
                {"id": "a:ensure", "project": "a", "target": "ensure-coverage-dir", "status": "success", "cache": "non-cacheable", "durationSeconds": 0.1},
                {"id": "a:unknown", "project": "a", "target": "other", "status": "success", "cache": "unknown", "durationSeconds": 0.2},
            ],
        }
        invocation_two = {
            "id": "two",
            "available": True,
            "summary": {"tasksTruncated": False},
            "tasks": [
                {"id": "b:test", "project": "b", "target": "test:coverage", "status": "failure", "cache": "local-hit", "durationSeconds": 4.0},
                {"id": "b:build", "project": "b", "target": "build", "status": "success", "cache": "miss", "durationSeconds": 3.0},
            ],
        }
        duplicate_same = json.loads(json.dumps(invocation_one))
        duplicate_diff = json.loads(json.dumps(invocation_one))
        duplicate_diff["tasks"][0]["cache"] = "miss"
        aggregate = reports.aggregate_nx_invocations(
            [invocation_one, invocation_two, duplicate_same, duplicate_diff]
        )
        self.assertEqual(aggregate["invocations"], 2)
        self.assertEqual(aggregate["total"], 6)
        self.assertEqual(aggregate["failed"], 1)
        self.assertEqual(aggregate["remoteCacheHits"], 1)
        self.assertEqual(aggregate["localCacheHits"], 1)
        self.assertEqual(aggregate["cacheMisses"], 2)
        self.assertEqual(aggregate["nonCacheable"], 1)
        self.assertEqual(aggregate["unknownCache"], 1)
        self.assertEqual(aggregate["cacheableObserved"], 4)
        self.assertEqual(aggregate["cacheHitRatePercent"], 50.0)
        self.assertEqual(aggregate["invalidTaskEntries"], 1)
        self.assertEqual(aggregate["failedTasks"][0]["id"], "b:test")
        self.assertEqual(aggregate["slowestTasks"][0]["id"], "b:test")

        unavailable = {
            "id": "three",
            "available": False,
            "summary": {},
            "tasks": [],
        }
        aggregate_unavailable = reports.aggregate_nx_invocations([unavailable])
        self.assertTrue(aggregate_unavailable["incompatibleData"])
        self.assertIsNone(aggregate_unavailable["cacheHitRatePercent"])
        self.assertIsNone(aggregate_unavailable["cacheableObserved"])
        self.assertIsNone(aggregate_unavailable["total"])
        self.assertEqual(aggregate_unavailable["availableInvocations"], 0)
        self.assertEqual(aggregate_unavailable["unavailableInvocations"], 1)
        self.assertFalse(aggregate_unavailable["tasksAvailable"])

        mixed = reports.aggregate_nx_invocations([invocation_one, unavailable])
        self.assertTrue(mixed["incompatibleData"])
        self.assertEqual(mixed["availableInvocations"], 1)
        self.assertEqual(mixed["unavailableInvocations"], 1)
        self.assertEqual(mixed["total"], 4)
        self.assertTrue(mixed["tasksAvailable"])

    def test_cloud_state_and_credits_unavailable_not_zero(self):
        self.assertEqual(
            reports._nx_cloud_state({"NX_NO_CLOUD": "true"}, "")["state"], "disabled"
        )
        self.assertEqual(
            reports._nx_cloud_state({"FRESH_VALIDATION": "true"}, "")["state"],
            "bypassed",
        )
        self.assertEqual(reports._nx_cloud_state({}, "")["state"], "unavailable")
        self.assertEqual(
            reports._nx_cloud_state(
                {"NX_CLOUD_ACCESS_TOKEN": "x"}, "Nx Cloud: HTTP 401 unauthorized"
            )["state"],
            "auth-failed",
        )
        self.assertEqual(
            reports._nx_cloud_state(
                {"NX_CLOUD_ACCESS_TOKEN": "x"}, "Nx Cloud: no credits left"
            )["state"],
            "quota-exhausted",
        )
        self.assertEqual(
            reports._nx_cloud_state(
                {"NX_CLOUD_ACCESS_TOKEN": "x"}, "Nx Cloud: 503 unavailable"
            )["state"],
            "cloud-outage",
        )
        self.assertEqual(
            reports._nx_cloud_state(
                {"NX_CLOUD_ACCESS_TOKEN": "x"}, "task log: credit quota 403 network error"
            )["state"],
            "enabled",
        )
        enabled = reports._nx_cloud_state(
            {"NX_CLOUD_ACCESS_TOKEN": "x"},
            "See more details at: https://cloud.nx.app/cipes/abc123",
        )
        self.assertEqual(enabled["state"], "enabled")
        self.assertEqual(enabled["runUrl"], "https://cloud.nx.app/cipes/abc123")
        credits = reports._credits_evidence("disabled", "no-cloud", "unavailable")
        self.assertEqual(credits["status"], "unavailable")
        self.assertIsNone(credits["measured"])
        self.assertIsNone(credits["estimate"])
        distributed = reports._credits_evidence("enabled", "distributed", "unavailable")
        self.assertEqual(distributed["status"], "unavailable")
        self.assertIsNone(distributed["estimate"])


class ReportingCliTests(unittest.TestCase):
    def test_cli_validate_and_aggregate(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(
                ["report", "validate", "--report", str(REFERENCE / "validate.json")]
            )
        self.assertEqual(code, 0)
        self.assertIn("valid ci-producer-report v1", output.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            write_json(bad, {"schemaVersion": 1, "kind": "wrong"})
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = cli.main(["report", "validate", "--report", str(bad)])
            self.assertEqual(code, 1)
            self.assertIn("::error::", output.getvalue())

            out = Path(tmp) / "workflow.json"
            env = {
                "GITHUB_REPOSITORY": "peterjokumsen/memorywell",
                "GITHUB_RUN_ID": "51279026798",
                "GITHUB_RUN_ATTEMPT": "1",
                "CANDIDATE_SHA": SHA,
                "GITHUB_SERVER_URL": "https://github.com",
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_REF_NAME": "feat/349",
            }
            old = os.environ.copy()
            try:
                os.environ.update(env)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = cli.main(
                        [
                            "report",
                            "aggregate",
                            "--input-dir",
                            str(REFERENCE),
                            "--output",
                            str(out),
                            "--repository",
                            env["GITHUB_REPOSITORY"],
                            "--run-id",
                            env["GITHUB_RUN_ID"],
                            "--run-attempt",
                            env["GITHUB_RUN_ATTEMPT"],
                            "--candidate-sha",
                            SHA,
                        ]
                    )
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(code, 0, output.getvalue())
            aggregate = load_fixture(out)
            self.assertEqual(aggregate["status"], "success")
            self.assertEqual(aggregate["reportingStatus"], "complete")
            self.assertEqual(aggregate["timings"]["status"], "unavailable")



class PreflightReportTests(unittest.TestCase):
    def _plan(self, **overrides: object) -> dict:
        return dual_plan_payload(**overrides)  # type: ignore[arg-type]

    def _env(self, plan_path: Path, **overrides: str) -> dict[str, str]:
        env = {
            **BASE_ENV,
            "CONTRACTS_OUTCOME": "success",
            "SCOPE_OUTCOME": "success",
            "PLAN_OUTCOME": "success",
            "PLAN_FILE": str(plan_path),
            "JOB_STATUS": "success",
        }
        env.update(overrides)
        return env

    def test_preflight_report_collects_contract_scope_and_plan_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = write_json(root / "ci-plan.json", self._plan())
            report = reports.build_preflight_report(root, self._env(plan_path))
        self.assertEqual(reports.validate_producer_report(report), [])
        self.assertEqual(report["status"], "success")
        self.assertEqual([check["status"] for check in report["checks"]], ["success", "success", "success"])
        plan = report["evidence"]["plan"]
        self.assertEqual(plan["schemaVersion"], 2)
        self.assertEqual(plan["status"], "planned")
        self.assertEqual(plan["incremental"]["affectedProjects"], ["web-dashboard"])
        self.assertEqual(plan["cumulative"]["affectedProjects"], ["web-dashboard"])
        self.assertTrue(plan["incremental"]["affectedProjectsKnown"])
        self.assertTrue(plan["cumulative"]["hasDotnetTasks"])
        self.assertEqual(plan["policy"], "default")
        self.assertEqual(
            plan["incremental"]["e2e"]["web"]["status"], "not-applicable-no-tasks"
        )
        self.assertFalse(plan["incremental"]["e2e"]["web"]["applicable"])
        self.assertEqual(plan["incremental"]["e2e"]["bff"]["status"], "applicable")
        self.assertEqual(plan["scope"]["incremental"]["base"], BASE)
        self.assertEqual(plan["scope"]["cumulative"]["base"], BASE)
        self.assertEqual(report["diagnostics"], [])

    def test_contract_failure_reports_single_root_cause_not_missing_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = self._env(
                root / "missing-plan.json",
                CONTRACTS_OUTCOME="failure",
                SCOPE_OUTCOME="skipped",
                PLAN_OUTCOME="skipped",
                PLAN_FILE="",
                JOB_STATUS="failure",
            )
            report = reports.build_preflight_report(root, env)
        self.assertEqual(reports.validate_producer_report(report), [])
        self.assertEqual(report["status"], "failure")
        self.assertEqual(
            [check["status"] for check in report["checks"]],
            ["failure", "skipped", "skipped"],
        )
        self.assertEqual(len([item for item in report["diagnostics"] if item["severity"] == "error"]), 1)
        self.assertEqual(report["diagnostics"][0]["code"], "preflight-contracts-failed")
        self.assertEqual(report["evidence"]["plan"]["status"], "unavailable")
        self.assertFalse(
            report["evidence"]["plan"]["incremental"]["affectedProjectsKnown"]
        )
        self.assertFalse(
            report["evidence"]["plan"]["cumulative"]["affectedProjectsKnown"]
        )

    def test_conservative_plan_is_warning_not_silent_success_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self._plan(
                planStatus="conservative",
                incrementalStatus="conservative",
                cumulativeStatus="conservative",
                web={
                    "applicable": True,
                    "status": "conservative-applicable",
                    "reason": "plan-failed",
                    "conservative": True,
                    "taskCount": 0,
                },
                bff={
                    "applicable": True,
                    "status": "conservative-applicable",
                    "reason": "plan-failed",
                    "conservative": True,
                    "taskCount": 0,
                },
            )
            plan_path = write_json(root / "ci-plan.json", plan)
            report = reports.build_preflight_report(root, self._env(plan_path))
        self.assertEqual(reports.validate_producer_report(report), [])
        self.assertEqual(report["status"], "success")
        codes = [item["code"] for item in report["diagnostics"]]
        self.assertIn("candidate-plan-conservative", codes)
        self.assertTrue(all(item["severity"] == "warning" for item in report["diagnostics"]))
        self.assertTrue(
            report["evidence"]["plan"]["incremental"]["e2e"]["web"]["applicable"]
        )

    def test_unavailable_plan_artifact_is_explicit_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "ci-plan.json"
            bad.write_text("{not-json", encoding="utf-8")
            report = reports.build_preflight_report(root, self._env(bad))
        self.assertEqual(reports.validate_producer_report(report), [])
        self.assertEqual(report["evidence"]["plan"]["status"], "unavailable")
        self.assertIn(
            "plan-artifact-unavailable",
            [item["code"] for item in report["diagnostics"]],
        )


class VerifiedE2ESkipTests(unittest.TestCase):
    def _env(self, **overrides: str) -> dict[str, str]:
        env = {
            **BASE_ENV,
            "PREFLIGHT_RESULT": "success",
            "PREFLIGHT_PLAN_STATUS": "planned",
            "PREFLIGHT_HEAD": SHA,
            "PREFLIGHT_INCREMENTAL_AFFECTED_PROJECTS_KNOWN": "true",
            "PREFLIGHT_INCREMENTAL_STATUS": "planned",
            "PREFLIGHT_INCREMENTAL_VALIDATION_CONSERVATIVE": "false",
            "PREFLIGHT_HAS_WEB_E2E": "false",
            "PREFLIGHT_WEB_E2E_STATUS": "not-applicable-no-tasks",
            "PREFLIGHT_WEB_E2E_REASON": "no-tasks",
            "PREFLIGHT_HAS_BFF_E2E": "true",
            "PREFLIGHT_BFF_E2E_STATUS": "applicable",
            "PREFLIGHT_BFF_E2E_REASON": "planned",
            "PREFLIGHT_E2E_POLICY": "default",
            "PREFLIGHT_EVENT_NAME": "pull_request",
            "PREFLIGHT_EVENT_REF": "refs/pull/392/merge",
            "VALIDATE_RESULT": "success",
            "WEB_E2E_RESULT": "skipped",
            "BFF_E2E_RESULT": "success",
            "SONAR_RESULT": "success",
            "FORK_PR": "false",
        }
        env.update(overrides)
        return env

    def test_verified_no_task_e2e_skip_is_accepted(self):
        decision = reports.evaluate_required_gate(self._env())
        self.assertEqual(decision["status"], "success")
        self.assertEqual(decision["failedJobs"], [])
        web = next(item for item in decision["results"] if item["job"] == "web-e2e")
        self.assertEqual(web["result"], "skipped")
        self.assertEqual(web["status"], "not-applicable")
        self.assertEqual(web["applicability"], "verified-not-applicable")
        web_check = next(item for item in decision["checks"] if item["id"] == "gate-web-e2e")
        self.assertEqual(web_check["status"], "not-applicable")
        self.assertEqual(decision["diagnostics"], [])

    def test_verified_main_policy_e2e_skip_is_accepted(self):
        env = self._env(
            VALIDATE_RESULT="success",
            WEB_E2E_RESULT="success",
            BFF_E2E_RESULT="skipped",
            PREFLIGHT_PLAN_STATUS="full",
            PREFLIGHT_HAS_BFF_E2E="false",
            PREFLIGHT_BFF_E2E_STATUS="not-applicable-main-policy",
            PREFLIGHT_BFF_E2E_REASON="main-ci-e2e-excluded",
            PREFLIGHT_E2E_POLICY="main-ci-e2e-excluded",
            PREFLIGHT_EVENT_NAME="push",
            PREFLIGHT_EVENT_REF="refs/heads/main",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "success")
        bff = next(item for item in decision["results"] if item["job"] == "bff-e2e")
        self.assertEqual(bff["status"], "not-applicable")
        self.assertIn("main CI E2E policy", bff["reason"])
        env["PREFLIGHT_PLAN_STATUS"] = "conservative"
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "success")

    def test_verified_main_external_sonar_skip_is_accepted(self):
        env = self._env(
            VALIDATE_RESULT="success",
            WEB_E2E_RESULT="skipped",
            BFF_E2E_RESULT="skipped",
            SONAR_RESULT="skipped",
            PREFLIGHT_PLAN_STATUS="full",
            PREFLIGHT_HAS_WEB_E2E="false",
            PREFLIGHT_WEB_E2E_STATUS="not-applicable-main-policy",
            PREFLIGHT_WEB_E2E_REASON="main-ci-e2e-excluded",
            PREFLIGHT_HAS_BFF_E2E="false",
            PREFLIGHT_BFF_E2E_STATUS="not-applicable-main-policy",
            PREFLIGHT_BFF_E2E_REASON="main-ci-e2e-excluded",
            PREFLIGHT_E2E_POLICY="main-ci-e2e-excluded",
            PREFLIGHT_EVENT_NAME="push",
            PREFLIGHT_EVENT_REF="refs/heads/main",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "success")
        self.assertEqual(decision["failedJobs"], [])
        sonar = next(item for item in decision["results"] if item["job"] == "sonar")
        self.assertEqual(sonar["result"], "skipped")
        self.assertEqual(sonar["status"], "not-applicable")
        self.assertEqual(sonar["applicability"], "verified-not-applicable")
        self.assertEqual(sonar["policy"], "main-external-sonar")
        self.assertIn("standalone main sonar workflow", sonar["reason"])
        sonar_check = next(item for item in decision["checks"] if item["id"] == "gate-sonar")
        self.assertEqual(sonar_check["status"], "not-applicable")
        self.assertEqual(decision["diagnostics"], [])

    def test_unverified_pr_merge_or_non_main_sonar_skip_fails_closed(self):
        base = self._env(
            WEB_E2E_RESULT="skipped",
            BFF_E2E_RESULT="skipped",
            SONAR_RESULT="skipped",
            PREFLIGHT_PLAN_STATUS="full",
            PREFLIGHT_HAS_WEB_E2E="false",
            PREFLIGHT_WEB_E2E_STATUS="not-applicable-main-policy",
            PREFLIGHT_WEB_E2E_REASON="main-ci-e2e-excluded",
            PREFLIGHT_HAS_BFF_E2E="false",
            PREFLIGHT_BFF_E2E_STATUS="not-applicable-main-policy",
            PREFLIGHT_BFF_E2E_REASON="main-ci-e2e-excluded",
            PREFLIGHT_E2E_POLICY="main-ci-e2e-excluded",
            PREFLIGHT_EVENT_NAME="push",
            PREFLIGHT_EVENT_REF="refs/heads/main",
        )
        for overrides in (
            {"PREFLIGHT_EVENT_NAME": "pull_request", "PREFLIGHT_EVENT_REF": "refs/pull/1/merge"},
            {"PREFLIGHT_EVENT_NAME": "merge_group", "PREFLIGHT_EVENT_REF": "refs/heads/gh-readonly-queue/main/pr-1"},
            {"PREFLIGHT_EVENT_REF": "refs/heads/feature"},
            {"PREFLIGHT_E2E_POLICY": "default"},
            {"SONAR_RESULT": "failure"},
            {"SONAR_RESULT": "missing"},
            {"FORK_PR": "true", "PREFLIGHT_EVENT_NAME": "pull_request", "PREFLIGHT_EVENT_REF": "refs/pull/1/merge"},
        ):
            with self.subTest(overrides=overrides):
                decision = reports.evaluate_required_gate({**base, **overrides})
                self.assertEqual(decision["status"], "failure")
                self.assertIn("sonar", decision["failedJobs"])
                self.assertTrue(
                    any(item["severity"] == "error" for item in decision["diagnostics"])
                )
        fork = reports.evaluate_required_gate(
            {
                **base,
                **{
                    "FORK_PR": "true",
                    "PREFLIGHT_EVENT_NAME": "pull_request",
                    "PREFLIGHT_EVENT_REF": "refs/pull/1/merge",
                },
            }
        )
        sonar_check = next(item for item in fork["checks"] if item["id"] == "gate-sonar")
        self.assertIn("fork pull requests", sonar_check["reason"])

    def test_unverified_or_mismatched_skips_fail_closed(self):
        cases = [
            {
                "PREFLIGHT_HAS_WEB_E2E": "true",
                "PREFLIGHT_WEB_E2E_STATUS": "applicable",
                "PREFLIGHT_WEB_E2E_REASON": "planned",
            },
            {
                "PREFLIGHT_PLAN_STATUS": "conservative",
                "PREFLIGHT_WEB_E2E_STATUS": "not-applicable-no-tasks",
            },
            {"PREFLIGHT_HEAD": "b" * 40},
            {"PREFLIGHT_INCREMENTAL_AFFECTED_PROJECTS_KNOWN": "false"},
            {"PREFLIGHT_INCREMENTAL_AFFECTED_PROJECTS_KNOWN": ""},
            {"PREFLIGHT_INCREMENTAL_STATUS": "conservative"},
            {"PREFLIGHT_INCREMENTAL_VALIDATION_CONSERVATIVE": "true"},
            {"PREFLIGHT_WEB_E2E_REASON": "different"},
            {"PREFLIGHT_WEB_E2E_STATUS": "unknown"},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                decision = reports.evaluate_required_gate(self._env(**overrides))
                self.assertEqual(decision["status"], "failure")
                self.assertEqual(decision["failedJobs"], ["web-e2e"])
                web = next(item for item in decision["results"] if item["job"] == "web-e2e")
                self.assertEqual(web["status"], "skipped")
                self.assertIn("without verified", web["reason"])
                self.assertTrue(any(item["severity"] == "error" for item in decision["diagnostics"]))

        env = self._env(
            WEB_E2E_RESULT="success",
            BFF_E2E_RESULT="skipped",
            PREFLIGHT_PLAN_STATUS="full",
            PREFLIGHT_HAS_BFF_E2E="false",
            PREFLIGHT_BFF_E2E_STATUS="not-applicable-main-policy",
            PREFLIGHT_BFF_E2E_REASON="main-ci-e2e-excluded",
            PREFLIGHT_E2E_POLICY="main-ci-e2e-excluded",
            PREFLIGHT_EVENT_NAME="pull_request",
            PREFLIGHT_EVENT_REF="refs/heads/feat/stack",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "failure")
        self.assertEqual(decision["failedJobs"], ["bff-e2e"])

    def test_preflight_failure_reports_root_only_and_blocks_downstream(self):
        env = self._env(
            PREFLIGHT_RESULT="failure",
            VALIDATE_RESULT="skipped",
            WEB_E2E_RESULT="skipped",
            BFF_E2E_RESULT="skipped",
            SONAR_RESULT="skipped",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "failure")
        self.assertEqual(decision["failedJobs"], ["preflight"])
        errors = [item for item in decision["diagnostics"] if item["severity"] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["checkId"], "gate-preflight")
        for job in ("validate", "web-e2e", "bff-e2e", "sonar"):
            result = next(item for item in decision["results"] if item["job"] == job)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["blockedBy"], "preflight")

    def test_preflight_cancellation_keeps_required_cancelled(self):
        env = self._env(
            PREFLIGHT_RESULT="cancelled",
            VALIDATE_RESULT="skipped",
            WEB_E2E_RESULT="skipped",
            BFF_E2E_RESULT="skipped",
            SONAR_RESULT="skipped",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "cancelled")
        self.assertEqual(
            decision["failedJobs"],
            ["preflight", "validate", "web-e2e", "bff-e2e", "sonar"],
        )
        self.assertTrue(all(item["severity"] == "warning" for item in decision["diagnostics"]))


class PreflightAggregationTests(unittest.TestCase):
    def _plan(self, **overrides: object) -> dict:
        return dual_plan_payload(**overrides)  # type: ignore[arg-type]

    def _preflight_env(self, plan_path: Path, **overrides: str) -> dict[str, str]:
        env = {
            **BASE_ENV,
            "CONTRACTS_OUTCOME": "success",
            "SCOPE_OUTCOME": "success",
            "PLAN_OUTCOME": "success",
            "PLAN_FILE": str(plan_path),
            "JOB_STATUS": "success",
        }
        env.update(overrides)
        return env

    def _required_env(self, **overrides: str) -> dict[str, str]:
        env = {
            **BASE_ENV,
            "PREFLIGHT_RESULT": "success",
            "PREFLIGHT_PLAN_STATUS": "planned",
            "PREFLIGHT_HEAD": SHA,
            "PREFLIGHT_INCREMENTAL_AFFECTED_PROJECTS_KNOWN": "true",
            "PREFLIGHT_INCREMENTAL_STATUS": "planned",
            "PREFLIGHT_INCREMENTAL_VALIDATION_CONSERVATIVE": "false",
            "PREFLIGHT_HAS_WEB_E2E": "false",
            "PREFLIGHT_WEB_E2E_STATUS": "not-applicable-no-tasks",
            "PREFLIGHT_WEB_E2E_REASON": "no-tasks",
            "PREFLIGHT_HAS_BFF_E2E": "true",
            "PREFLIGHT_BFF_E2E_STATUS": "applicable",
            "PREFLIGHT_BFF_E2E_REASON": "planned",
            "PREFLIGHT_E2E_POLICY": "default",
            "PREFLIGHT_EVENT_NAME": "pull_request",
            "PREFLIGHT_EVENT_REF": "refs/pull/392/merge",
            "VALIDATE_RESULT": "success",
            "WEB_E2E_RESULT": "skipped",
            "BFF_E2E_RESULT": "success",
            "SONAR_RESULT": "success",
            "FORK_PR": "false",
        }
        env.update(overrides)
        return env

    def _aggregate(self, reports_root: Path, preflight_path: Path, required_path: Path, include_bff: bool = True) -> dict:
        paths = [
            ("preflight", preflight_path),
            ("validate", REFERENCE / "validate.json"),
            ("sonar", REFERENCE / "sonar.json"),
            ("required", required_path),
        ]
        if include_bff:
            paths.insert(2, ("bff-e2e", REFERENCE / "bff-e2e.json"))
        return reports.aggregate_reports(
            paths,
            expected_repository="peterjokumsen/memorywell",
            expected_run_id=51279026798,
            expected_run_attempt=1,
            expected_candidate_sha=SHA,
        )

    def test_verified_not_applicable_e2e_is_synthesized_without_skipped_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = write_json(root / "ci-plan.json", self._plan())
            preflight = reports.build_preflight_report(
                root, self._preflight_env(plan_path)
            )
            preflight_path = write_json(root / "preflight.json", preflight)
            required = reports.build_required_report(self._required_env())
            required_path = write_json(root / "required.json", required)
            aggregate = self._aggregate(root, preflight_path, required_path)
        self.assertEqual(reports.validate_workflow_report(aggregate), [])
        self.assertEqual(aggregate["status"], "success")
        self.assertEqual(aggregate["reportingStatus"], "complete")
        self.assertEqual(aggregate["missingProducers"], [])
        tests = [item for item in aggregate["evidence"]["tests"] if item.get("producer") == "web-e2e"]
        self.assertEqual(len(tests), 1)
        self.assertEqual(tests[0]["status"], "not-run")
        self.assertEqual(tests[0]["source"], "preflight-applicability")
        self.assertEqual(aggregate["evidence"]["visual"]["status"], "not-applicable")
        web_gate = next(
            item
            for item in aggregate["gate"]["results"]
            if item.get("job") == "web-e2e"
        )
        self.assertEqual(web_gate["status"], "not-applicable")
        self.assertIn("web-e2e", [item["producer"] for item in aggregate["producers"]])
        rendered = dashboard.render_workflow_report(aggregate)
        self.assertIn("not-applicable", rendered)
        self.assertNotIn("Required gate failed for: web-e2e", rendered)
        self.assertIn("Candidate plan", rendered)

    def test_verified_main_external_sonar_skip_is_synthesized_not_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            policy_entry = {
                "applicable": False,
                "status": "not-applicable-main-policy",
                "reason": "main-ci-e2e-excluded",
                "conservative": False,
                "taskCount": 0,
            }
            plan_path = write_json(
                root / "ci-plan.json",
                self._plan(
                    policy=True,
                    eventName="push",
                    eventRef="refs/heads/main",
                    web=policy_entry,
                    bff=policy_entry,
                ),
            )
            preflight = reports.build_preflight_report(
                root, self._preflight_env(plan_path)
            )
            preflight_path = write_json(root / "preflight.json", preflight)
            required = reports.build_required_report(
                self._required_env(
                    PREFLIGHT_PLAN_STATUS="full",
                    PREFLIGHT_HAS_WEB_E2E="false",
                    PREFLIGHT_WEB_E2E_STATUS="not-applicable-main-policy",
                    PREFLIGHT_WEB_E2E_REASON="main-ci-e2e-excluded",
                    PREFLIGHT_HAS_BFF_E2E="false",
                    PREFLIGHT_BFF_E2E_STATUS="not-applicable-main-policy",
                    PREFLIGHT_BFF_E2E_REASON="main-ci-e2e-excluded",
                    PREFLIGHT_E2E_POLICY="main-ci-e2e-excluded",
                    PREFLIGHT_EVENT_NAME="push",
                    PREFLIGHT_EVENT_REF="refs/heads/main",
                    WEB_E2E_RESULT="skipped",
                    BFF_E2E_RESULT="skipped",
                    SONAR_RESULT="skipped",
                )
            )
            required_path = write_json(root / "required.json", required)
            aggregate = reports.aggregate_reports(
                [
                    ("preflight", preflight_path),
                    ("validate", REFERENCE / "validate.json"),
                    ("required", required_path),
                ],
                expected_repository="peterjokumsen/memorywell",
                expected_run_id=51279026798,
                expected_run_attempt=1,
                expected_candidate_sha=SHA,
            )
        self.assertEqual(reports.validate_workflow_report(aggregate), [])
        self.assertEqual(aggregate["status"], "success")
        self.assertEqual(aggregate["missingProducers"], [])
        self.assertEqual(aggregate["reportingStatus"], "complete")
        sonar_producer = next(
            item for item in aggregate["producers"] if item.get("producer") == "sonar"
        )
        self.assertEqual(sonar_producer["status"], "not-applicable")
        self.assertEqual(aggregate["evidence"]["sonar"]["status"], "not-applicable")
        sonar_gate = next(
            item for item in aggregate["gate"]["results"] if item.get("job") == "sonar"
        )
        self.assertEqual(sonar_gate["status"], "not-applicable")
        self.assertEqual(sonar_gate["policy"], "main-external-sonar")
        rendered = dashboard.render_workflow_report(aggregate)
        self.assertIn("SonarCloud", rendered)
        self.assertIn("not-applicable", rendered)
        self.assertNotIn("Required gate failed for: sonar", rendered)

    def test_unverified_skip_is_not_synthesized_and_reports_missing_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = write_json(root / "ci-plan.json", self._plan())
            preflight = reports.build_preflight_report(
                root,
                self._preflight_env(
                    plan_path,
                    CONTRACTS_OUTCOME="success",
                    SCOPE_OUTCOME="success",
                    PLAN_OUTCOME="success",
                ),
            )
            preflight_path = write_json(root / "preflight.json", preflight)
            required = reports.build_required_report(
                self._required_env(
                    PREFLIGHT_HAS_WEB_E2E="true",
                    PREFLIGHT_WEB_E2E_STATUS="applicable",
                    PREFLIGHT_WEB_E2E_REASON="planned",
                )
            )
            required_path = write_json(root / "required.json", required)
            aggregate = self._aggregate(root, preflight_path, required_path)
        self.assertEqual(aggregate["status"], "failure")
        self.assertIn("web-e2e", aggregate["missingProducers"])
        self.assertNotIn(
            "web-e2e", [item["producer"] for item in aggregate["producers"]]
        )
        self.assertIn("web-e2e", aggregate["gate"]["failedJobs"])
        self.assertNotEqual(aggregate["reportingStatus"], "complete")

    def test_preflight_failure_aggregates_root_failure_without_missing_artifact_wall(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            preflight = reports.build_preflight_report(
                root,
                self._preflight_env(
                    root / "missing-plan.json",
                    CONTRACTS_OUTCOME="failure",
                    SCOPE_OUTCOME="skipped",
                    PLAN_OUTCOME="skipped",
                    PLAN_FILE="",
                    JOB_STATUS="failure",
                ),
            )
            preflight_path = write_json(root / "preflight.json", preflight)
            required = reports.build_required_report(
                self._required_env(
                    PREFLIGHT_RESULT="failure",
                    VALIDATE_RESULT="skipped",
                    WEB_E2E_RESULT="skipped",
                    BFF_E2E_RESULT="skipped",
                    SONAR_RESULT="skipped",
                    JOB_STATUS="failure",
                )
            )
            required_path = write_json(root / "required.json", required)
            aggregate = reports.aggregate_reports(
                [
                    ("preflight", preflight_path),
                    ("required", required_path),
                ],
                expected_repository="peterjokumsen/memorywell",
                expected_run_id=51279026798,
                expected_run_attempt=1,
                expected_candidate_sha=SHA,
            )
        self.assertEqual(reports.validate_workflow_report(aggregate), [])
        self.assertEqual(aggregate["status"], "failure")
        self.assertEqual(aggregate["reportingStatus"], "complete")
        self.assertEqual(aggregate["missingProducers"], [])
        self.assertEqual(aggregate["gate"]["failedJobs"], ["preflight"])
        diagnostics = aggregate["diagnostics"]
        self.assertIn("preflight-contracts-failed", [item["code"] for item in diagnostics])
        self.assertNotIn("missing-report", [item["code"] for item in diagnostics])
        rendered = dashboard.render_workflow_report(aggregate)
        self.assertIn("**Required gate failed** for: preflight", rendered)
        for blocked in ("validate", "web-e2e", "bff-e2e", "sonar"):
            self.assertNotIn(f"Required gate failed for: {blocked}", rendered)


    def test_incremental_empty_cumulative_coverage_plan_renders_both_scopes(self):
        incremental_base = "3" * 40
        plan = dual_plan_payload(
            incrementalProjects=[],
            cumulativeProjects=["backends-bff-tests"],
            incrementalBase=incremental_base,
            cumulativeBase=BASE,
            incrementalStatus="empty",
            cumulativeStatus="planned",
            web={
                "applicable": False,
                "status": "not-applicable-no-tasks",
                "reason": "no-tasks",
                "conservative": False,
                "taskCount": 0,
            },
            bff={
                "applicable": False,
                "status": "not-applicable-no-tasks",
                "reason": "no-tasks",
                "conservative": False,
                "taskCount": 0,
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = write_json(root / "ci-plan.json", plan)
            preflight = reports.build_preflight_report(
                root,
                self._preflight_env(
                    plan_path,
                    HEAD=SHA,
                    INCREMENTAL_MODE="affected",
                    INCREMENTAL_BASE=incremental_base,
                    INCREMENTAL_REASON="pr-incremental",
                    INCREMENTAL_STATUS="empty",
                    CUMULATIVE_MODE="affected",
                    CUMULATIVE_BASE=BASE,
                    CUMULATIVE_REASON="pr-cumulative",
                    CUMULATIVE_STATUS="planned",
                ),
            )
            preflight_path = write_json(root / "preflight.json", preflight)
            required = reports.build_required_report(
                self._required_env(
                    PREFLIGHT_INCREMENTAL_STATUS="empty",
                    PREFLIGHT_HAS_BFF_E2E="false",
                    PREFLIGHT_BFF_E2E_STATUS="not-applicable-no-tasks",
                    PREFLIGHT_BFF_E2E_REASON="no-tasks",
                    BFF_E2E_RESULT="skipped",
                )
            )
            required_path = write_json(root / "required.json", required)
            aggregate = self._aggregate(
                root, preflight_path, required_path, include_bff=False
            )
        self.assertEqual(reports.validate_workflow_report(aggregate, ), [])
        self.assertEqual(aggregate["status"], "success")
        self.assertEqual(aggregate["reportingStatus"], "complete")
        evidence_plan = aggregate["evidence"]["plan"]
        self.assertEqual(evidence_plan["incremental"]["affectedProjectCount"], 0)
        self.assertEqual(evidence_plan["cumulative"]["affectedProjectCount"], 1)
        self.assertEqual(
            evidence_plan["cumulative"]["affectedProjects"], ["backends-bff-tests"]
        )
        self.assertTrue(evidence_plan["cumulative"]["hasDotnetTasks"])
        self.assertEqual(evidence_plan["scope"]["incremental"]["base"], incremental_base)
        self.assertEqual(evidence_plan["scope"]["cumulative"]["base"], BASE)
        self.assertEqual(aggregate["scope"]["incremental"]["base"], incremental_base)
        rendered = dashboard.render_workflow_report(aggregate)
        self.assertIn("**Incremental scope:**", rendered)
        self.assertIn("**Cumulative scope:**", rendered)
        self.assertIn(f"base `{incremental_base}`", rendered)
        self.assertIn("targets lint, build, format:check", rendered)
        self.assertIn("targets test:coverage", rendered)
        self.assertIn("cumulative-only 1", rendered)
        self.assertIn("not-applicable", rendered)
        for producer in ("web-e2e", "bff-e2e"):
            result = next(
                item for item in aggregate["gate"]["results"] if item.get("job") == producer
            )
            self.assertEqual(result["status"], "not-applicable")


class E2eProjectBreakdownTests(unittest.TestCase):
    def test_per_project_junit_breakdown_is_deterministic_and_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "dist/.playwright/apps/web-dashboard/junit.xml"
            second = root / "dist/.playwright/apps/web-shell/junit.xml"
            first.parent.mkdir(parents=True)
            second.parent.mkdir(parents=True)
            first.write_text(
                '<testsuites tests="3" failures="0" errors="0" skipped="1" time="1.5">'
                '<testsuite name="dashboard" tests="3" failures="0" errors="0" skipped="1" time="1.5"/>'
                "</testsuites>",
                encoding="utf-8",
            )
            second.write_text(
                '<testsuites tests="2" failures="1" errors="0" skipped="0" time="2.0">'
                '<testsuite name="shell" tests="2" failures="1" errors="0" skipped="0" time="2.0"/>'
                "</testsuites>",
                encoding="utf-8",
            )
            with chdir(root):
                records = reports._e2e_project_breakdown("web-e2e")
            self.assertEqual(
                [item["project"] for item in records], ["web-dashboard", "web-shell"]
            )
            self.assertEqual(records[0]["status"], "passed")
            self.assertEqual(records[0]["total"], 3)
            self.assertEqual(records[0]["passed"], 2)
            self.assertEqual(records[0]["skipped"], 1)
            self.assertEqual(records[1]["status"], "failed")
            self.assertEqual(records[1]["failed"], 1)

    def test_public_projection_preserves_bounded_project_breakdown(self):
        from memwell_ci import public_report

        projected = public_report._project_test(
            {
                "id": "web-e2e",
                "label": "Web E2E tests",
                "platform": "angular",
                "producer": "web-e2e",
                "status": "passed",
                "total": 2,
                "passed": 2,
                "failed": 0,
                "skipped": 0,
                "reason": None,
                "projects": [
                    {
                        "project": "web-dashboard",
                        "status": "passed",
                        "total": 2,
                        "passed": 2,
                        "failed": 0,
                        "skipped": 0,
                        "rawLog": "not-public",
                    }
                ],
            }
        )
        self.assertEqual(
            projected["projects"],
            [
                {
                    "project": "web-dashboard",
                    "status": "passed",
                    "total": 2,
                    "passed": 2,
                    "failed": 0,
                    "skipped": 0,
                }
            ],
        )
        self.assertIsNone(public_report._project_test(None))
        self.assertIsNone(public_report._project_test_project(None))
        bounded = public_report._project_test(
            {
                "id": "web-e2e",
                "label": "Web E2E tests",
                "platform": "angular",
                "producer": "web-e2e",
                "status": "passed",
                "total": 0,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "reason": None,
                "projects": [None, {"project": "web-shell", "status": "passed"}],
            }
        )
        self.assertEqual(len(bounded["projects"]), 1)
        self.assertEqual(bounded["projects"][0]["total"], None)


if __name__ == "__main__":
    unittest.main()
