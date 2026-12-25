from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import cli, e2e_benchmark
from memwell_ci.validation import ValidationError

REPOSITORY = "peterjokumsen/memorywell"


def job(
    name: str,
    started: str,
    completed: str,
    *,
    conclusion: str = "success",
    job_id: int = 1,
) -> dict:
    return {
        "id": job_id,
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "started_at": started,
        "completed_at": completed,
        "runner_name": "GitHub Actions 1",
    }


def jobs_payload(jobs: list[dict], total: int | None = None) -> dict:
    return {"total_count": len(jobs) if total is None else total, "jobs": jobs}


def run_payload(
    run_id: int,
    *,
    created: str = "2026-12-25T00:00:00Z",
    started: str = "2026-12-25T00:00:05Z",
    updated: str = "2026-12-25T00:01:05Z",
    conclusion: str = "success",
) -> dict:
    return {
        "id": run_id,
        "run_attempt": 1,
        "name": "nightly-e2e",
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": conclusion,
        "head_sha": "a" * 40,
        "created_at": created,
        "run_started_at": started,
        "updated_at": updated,
    }


def report_payload(producer: str, totals: dict) -> dict:
    return {
        "kind": "ci-workflow-report",
        "evidence": {
            "tests": [
                {
                    "id": producer,
                    "producer": producer,
                    "label": "Web E2E tests" if producer == "web-e2e" else "BFF E2E tests",
                    **totals,
                    "projects": [
                        {
                            "project": "web-dashboard",
                            "status": "passed",
                            "total": 2,
                            "passed": 2,
                            "failed": 0,
                            "skipped": 0,
                        }
                    ],
                }
            ]
        },
    }


SERIAL_JOBS = jobs_payload(
    [
        job("web-screenshots", "2026-12-25T00:00:05Z", "2026-12-25T00:01:06Z", job_id=1),
        job("bff-e2e", "2026-12-25T00:00:10Z", "2026-12-25T00:00:40Z", job_id=2),
    ]
)
PARALLEL_JOBS = jobs_payload(
    [
        job("E2E (web, web-dashboard)", "2026-12-25T00:00:05Z", "2026-12-25T00:00:46Z", job_id=3),
        job("E2E (web, web-shell)", "2026-12-25T00:00:05Z", "2026-12-25T00:00:56Z", job_id=4),
        job("Finalize E2E (web, parallel)", "2026-12-25T00:01:00Z", "2026-12-25T00:01:20Z", job_id=5),
    ]
)


class E2eBenchmarkTests(unittest.TestCase):
    def test_summarize_run_records_wall_sum_billed_and_queue(self):
        summary = e2e_benchmark.summarize_run(
            SERIAL_JOBS,
            run_payload(100),
            repository=REPOSITORY,
            run_id="100",
        )
        self.assertEqual(summary["jobCount"], 2)
        self.assertEqual(summary["summedJobSeconds"], 91.0)
        self.assertEqual(summary["billedMinutesEstimate"], 3)
        self.assertEqual(summary["jobsWallSeconds"], 61.0)
        self.assertEqual(summary["queueSeconds"], 5.0)
        self.assertEqual(summary["dispatchQueueSeconds"], 5.0)
        self.assertEqual(summary["runWallSeconds"], 60.0)
        self.assertTrue(summary["allJobsComplete"])
        self.assertEqual(
            summary["run"]["runUrl"],
            f"https://github.com/{REPOSITORY}/actions/runs/100",
        )

    def test_skipped_jobs_with_inverted_timestamps_are_excluded(self):
        payload = jobs_payload(
            [
                job("Web E2E and screenshots", "2026-12-25T00:00:05Z", "2026-12-25T00:01:11Z"),
                {
                    **job(
                        "Web E2E and screenshots (parallel)",
                        "2026-12-25T00:00:09Z",
                        "2026-12-25T00:00:08Z",
                    ),
                    "status": "completed",
                    "conclusion": "skipped",
                },
                {
                    "id": 3,
                    "name": "Web E2E tests",
                    "status": "completed",
                    "conclusion": "success",
                    "created_at": "2026-12-25T00:05:00Z",
                    "started_at": "2026-12-25T00:05:00Z",
                    "completed_at": "2026-12-25T00:05:01Z",
                    "runner_name": None,
                    "steps": [],
                },
            ]
        )
        summary = e2e_benchmark.summarize_run(
            payload, repository=REPOSITORY, run_id="100"
        )
        self.assertTrue(summary["allJobsComplete"])
        self.assertEqual(summary["jobCount"], 3)
        self.assertEqual(summary["activeJobCount"], 1)
        self.assertEqual(summary["skippedJobCount"], 1)
        self.assertEqual(summary["externalCheckJobCount"], 1)
        self.assertEqual(summary["summedJobSeconds"], 66.0)
        self.assertEqual(summary["billedMinutesEstimate"], 2)
        self.assertIsNone(summary["jobs"][1]["durationSeconds"])
        self.assertIsNone(summary["jobs"][1]["billedMinutesEstimate"])
        self.assertTrue(summary["jobs"][2]["externalCheck"])

    def test_incomplete_or_failed_jobs_are_not_a_clean_comparison(self):
        incomplete = jobs_payload(
            [
                job("web-screenshots", "2026-12-25T00:00:05Z", "2026-12-25T00:01:06Z"),
                {
                    "id": 2,
                    "name": "bff-e2e",
                    "status": "in_progress",
                    "conclusion": None,
                    "started_at": "2026-12-25T00:00:10Z",
                    "completed_at": None,
                },
            ]
        )
        failed = jobs_payload(
            [
                job(
                    "web-screenshots",
                    "2026-12-25T00:00:05Z",
                    "2026-12-25T00:01:06Z",
                    conclusion="failure",
                )
            ]
        )
        serial = e2e_benchmark.summarize_run(incomplete, repository=REPOSITORY, run_id="1")
        parallel = e2e_benchmark.summarize_run(failed, repository=REPOSITORY, run_id="2")
        result = e2e_benchmark.compare_runs(serial, parallel)
        self.assertFalse(serial["allJobsComplete"])
        self.assertIsNone(serial["summedJobSeconds"])
        self.assertEqual(parallel["failedJobs"], ["web-screenshots"])
        self.assertFalse(result["comparison"]["comparable"])
        self.assertIn("incomplete", result["comparison"]["reason"])

    def test_compare_runs_distinguishes_summed_duration_and_cost_estimate(self):
        serial = e2e_benchmark.summarize_run(
            SERIAL_JOBS, run_payload(100, updated="2026-12-25T00:01:05Z"),
            repository=REPOSITORY, run_id="100",
        )
        parallel = e2e_benchmark.summarize_run(
            PARALLEL_JOBS,
            run_payload(
                200,
                created="2026-12-25T00:00:00Z",
                started="2026-12-25T00:00:05Z",
                updated="2026-12-25T00:01:25Z",
            ),
            repository=REPOSITORY,
            run_id="200",
        )
        unavailable = e2e_benchmark.compare_runs(serial, parallel)
        self.assertTrue(unavailable["comparison"]["comparable"])
        self.assertEqual(unavailable["comparison"]["deltaWallSeconds"], 14.0)
        self.assertEqual(unavailable["comparison"]["deltaWallPercent"], 22.95)
        self.assertEqual(unavailable["comparison"]["deltaRunWallSeconds"], 20.0)
        self.assertEqual(unavailable["comparison"]["deltaSummedJobSeconds"], 21.0)
        self.assertEqual(unavailable["comparison"]["deltaBilledMinutesEstimate"], 0)
        self.assertEqual(unavailable["comparison"]["cost"]["status"], "unavailable")
        self.assertIsNone(unavailable["comparison"]["cost"]["deltaEstimateUsd"])
        priced = e2e_benchmark.compare_runs(serial, parallel, price_per_minute=0.05)
        self.assertEqual(priced["comparison"]["cost"]["status"], "estimate")
        self.assertEqual(priced["comparison"]["cost"]["serialEstimateUsd"], 0.15)
        self.assertEqual(priced["comparison"]["cost"]["parallelEstimateUsd"], 0.15)
        self.assertEqual(priced["comparison"]["cost"]["deltaEstimateUsd"], 0.0)
        with self.assertRaises(ValidationError):
            e2e_benchmark.compare_runs(serial, parallel, price_per_minute=-1)

    def test_test_report_parity_matches_or_reports_differences(self):
        first = report_payload(
            "web-e2e",
            {"status": "passed", "total": 2, "passed": 2, "failed": 0, "skipped": 0},
        )
        same = report_payload(
            "web-e2e",
            {"status": "passed", "total": 2, "passed": 2, "failed": 0, "skipped": 0},
        )
        changed = report_payload(
            "web-e2e",
            {"status": "passed", "total": 3, "passed": 3, "failed": 0, "skipped": 0},
        )
        parity = e2e_benchmark.compare_test_reports(first, same)
        self.assertTrue(parity["matches"])
        self.assertEqual(parity["differences"], [])
        mismatch = e2e_benchmark.compare_test_reports(first, changed)
        self.assertFalse(mismatch["matches"])
        self.assertIn("web-e2e", mismatch["differences"][0])
        missing = e2e_benchmark.compare_test_reports(
            first, {"kind": "ci-workflow-report", "evidence": {"tests": []}}
        )
        self.assertFalse(missing["matches"])
        with self.assertRaises(ValidationError):
            e2e_benchmark.compare_test_reports(first, {"evidence": "invalid"})

    def test_malformed_and_truncated_jobs_fail_closed(self):
        with self.assertRaises(ValidationError):
            e2e_benchmark.summarize_run({"jobs": "bad"})
        with self.assertRaises(ValidationError):
            e2e_benchmark.summarize_run(jobs_payload([], total=5))
        with self.assertRaises(ValidationError):
            e2e_benchmark.summarize_run(
                jobs_payload(
                    [
                        job("x", "2026-12-25T00:00:05Z", "2026-12-25T00:00:00Z")
                    ]
                )
            )
        with self.assertRaises(ValidationError):
            e2e_benchmark.summarize_run(
                jobs_payload(
                    [{"id": 1, "started_at": "2026-12-25T00:00:00Z"}]
                )
            )

    def test_cli_writes_json_markdown_and_fails_on_live_fetch_without_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serial_path = root / "serial-jobs.json"
            parallel_path = root / "parallel-jobs.json"
            serial_path.write_text(json.dumps(SERIAL_JOBS), encoding="utf-8")
            parallel_path.write_text(json.dumps(PARALLEL_JOBS), encoding="utf-8")
            output = root / "out" / "benchmark.json"
            markdown = root / "out" / "benchmark.md"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(
                    [
                        "e2e-benchmark",
                        "--serial-jobs-json",
                        str(serial_path),
                        "--parallel-jobs-json",
                        str(parallel_path),
                        "--repository",
                        REPOSITORY,
                        "--serial-run",
                        "100",
                        "--parallel-run",
                        "200",
                        "--output",
                        str(output),
                        "--markdown",
                        str(markdown),
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["schemaVersion"], 1)
            self.assertEqual(payload["serial"]["run"]["runId"], "100")
            self.assertIn("## E2E serial vs project-parallel benchmark evidence", stdout.getvalue())
            self.assertIn("not an invoice", markdown.read_text(encoding="utf-8"))

            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                bad = cli.main(
                    [
                        "e2e-benchmark",
                        "--serial-run",
                        "10",
                        "--parallel-run",
                        "11",
                        "--repository",
                        "",
                    ]
                )
            self.assertEqual(bad, 1)
            self.assertIn("Live benchmark fetch requires --repository", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
