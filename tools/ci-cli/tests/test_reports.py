from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from memwell_ci import cli, dashboard, reports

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
        "FORMAT_DOTNET_OUTCOME": "success",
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


def aggregate_with_required(validate_path: Path) -> dict:
    return reports.aggregate_reports(
        [("validate", validate_path), ("required", REFERENCE / "required.json")],
        expected_repository="peterjokumsen/memorywell",
        expected_run_id=51279026798,
        expected_run_attempt=1,
        expected_candidate_sha=SHA,
    )


class ProducerBuilderTests(unittest.TestCase):
    def test_validate_report_collects_structured_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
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
            env = {
                **BASE_ENV,
                "NX_CLOUD_ACCESS_TOKEN": "read-token-not-reported",
                "NX_OUTCOME": "success",
                "PRE_COMMIT_OUTCOME": "success",
                "FORMAT_NX_OUTCOME": "success",
                "FORMAT_DOTNET_OUTCOME": "success",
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
            report = reports.build_validate_report(
                report_dir, env, auto_discover_nx=False
            )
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
            self.assertNotIn("bicep-build", checks)
            self.assertNotIn("bicep-format", checks)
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
            self.assertEqual(
                tests["workspace-tests"]["source"], "workspace-test-reports"
            )
            serialized = json.dumps(report)
            self.assertNotIn("ghp_supersecrettokenvalue1234567890", serialized)
            self.assertNotIn("read-token-not-reported", serialized)

            # No-cloud/outage/fresh states remain explicit and never fabricate metrics.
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
            self.assertEqual(
                outage["evidence"]["nx"]["cloud"]["state"], "cloud-outage"
            )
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
                startup["evidence"]["nx"]["cloud"]["state"],
                "worker-startup-failed",
            )
            self.assertEqual(reports.validate_producer_report(startup), [])
            self.assertEqual(
                startup["evidence"]["nx"]["resourceUsage"]["status"], "unavailable"
            )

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
                "FORMAT_DOTNET_OUTCOME": "success",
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

    def test_e2e_visual_baseline_states_and_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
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
            self.assertEqual(visual["counts"], {"changed": 2, "new": 1, "removed": 0, "unchanged": 3})

            # Awaiting baseline must not expose comparison counts as meaningful.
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
            self.assertEqual(awaiting_visual["baseline"]["status"], "awaiting-baseline")
            self.assertFalse(awaiting_visual["comparison"]["comparable"])
            self.assertIsNone(awaiting_visual["counts"])
            self.assertIsNone(awaiting_visual["comparison"]["counts"])

            # Available baseline with missing provenance is invalid, not valid.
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

            # Non-PR runs explicitly mark visual evidence not applicable.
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

    def test_sonar_image_and_required_builders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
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
            sonar_env = {
                **BASE_ENV,
                "SONAR_REPORT_PATH": str(sonar_path),
                "SONAR_BEGIN_OUTCOME": "success",
                "SONAR_BUILD_OUTCOME": "success",
                "SONAR_END_OUTCOME": "success",
                "SONAR_VERIFY_OUTCOME": "success",
            }
            sonar = reports.build_sonar_report(sonar_env)
            self.assertEqual(reports.validate_producer_report(sonar), [])
            self.assertEqual(sonar["evidence"]["sonar"]["status"], "success")
            self.assertEqual(sonar["evidence"]["sonar"]["analysisId"], "A1")
            self.assertIn("sonarcloud.io", sonar["links"][1]["url"])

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
                    "VALIDATE_RESULT": "success",
                    "WEB_E2E_RESULT": "success",
                    "BFF_E2E_RESULT": "success",
                    "SONAR_RESULT": "skipped",
                    "CI_IMAGE_RESULT": "success",
                    "FORK_PR": "true",
                }
            )
            self.assertEqual(fork_required["status"], "failure")
            self.assertEqual(fork_required["evidence"]["gate"]["failedJobs"], ["sonar"])
            sonar_check = [
                item for item in fork_required["checks"] if item["id"] == "gate-sonar"
            ][0]
            self.assertEqual(sonar_check["status"], "skipped")
            self.assertIn("fork pull requests", sonar_check["reason"])


class RequiredGateTests(unittest.TestCase):
    def _env(self, **overrides: str) -> dict[str, str]:
        env = {
            **BASE_ENV,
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
            VALIDATE_RESULT="cancelled",
            WEB_E2E_RESULT="cancelled",
            BFF_E2E_RESULT="cancelled",
            SONAR_RESULT="cancelled",
        )
        decision = reports.evaluate_required_gate(env)
        self.assertEqual(decision["status"], "cancelled")
        self.assertEqual(
            decision["failedJobs"], ["validate", "web-e2e", "bff-e2e", "sonar"]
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


if __name__ == "__main__":
    unittest.main()
