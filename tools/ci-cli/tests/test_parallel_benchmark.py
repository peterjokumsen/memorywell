from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import parallel_benchmark
from memwell_ci.validation import ValidationError


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


class ParallelBenchmarkConfigTests(unittest.TestCase):
    def test_parse_parallels_and_temperatures(self):
        self.assertEqual(parallel_benchmark.parse_parallels("3,4,6"), [3, 4, 6])
        self.assertEqual(parallel_benchmark.parse_parallels("4 3"), [4, 3])
        self.assertEqual(
            parallel_benchmark.parse_temperatures("cold,warm"), ["cold", "warm"]
        )
        for invalid in ("", "0", "abc", "3,3", "33"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValidationError):
                    parallel_benchmark.parse_parallels(invalid)
        for invalid in ("", "hot", "cold,cold"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValidationError):
                    parallel_benchmark.parse_temperatures(invalid)

    def test_parse_cpu_set(self):
        self.assertIsNone(parallel_benchmark.parse_cpu_set(""))
        self.assertEqual(parallel_benchmark.parse_cpu_set("0-3"), {0, 1, 2, 3})
        self.assertEqual(parallel_benchmark.parse_cpu_set("0,2-3"), {0, 2, 3})
        for invalid in ("a-b", "3-1", "-1", ","):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValidationError):
                    parallel_benchmark.parse_cpu_set(invalid)


class ParallelBenchmarkSummaryTests(unittest.TestCase):
    def test_summarize_report_dir_exposes_counts_timeline_and_critical_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(
                root / "nx.json",
                {"targetDefaults": {"build": {"cache": True}, "lint": {"cache": True}}},
            )
            report_dir = root / "case"
            report_dir.mkdir()
            write_json(
                report_dir / "nx-run.json",
                {
                    "run": {
                        "command": "nx affected -t lint build",
                        "startTime": "2026-01-01T00:00:00Z",
                        "endTime": "2026-01-01T00:00:05Z",
                    },
                    "tasks": [
                        {
                            "taskId": "a:build",
                            "target": "build",
                            "projectName": "a",
                            "startTime": "2026-01-01T00:00:00Z",
                            "endTime": "2026-01-01T00:00:02Z",
                            "cacheStatus": "local-cache-hit",
                            "status": 0,
                        },
                        {
                            "taskId": "b:lint",
                            "target": "lint",
                            "projectName": "b",
                            "startTime": "2026-01-01T00:00:02Z",
                            "endTime": "2026-01-01T00:00:04Z",
                            "cacheStatus": "cache-miss",
                            "status": 0,
                        },
                    ],
                },
            )
            (report_dir / "nx-output.log").write_text(
                "  Run duration:      5.0s\n"
                "  Critical path:     4.0s (2 tasks)\n"
            )
            summary = parallel_benchmark.summarize_report_dir(
                report_dir, {"targetDefaults": {"build": True, "lint": True}, "projects": {}}
            )
            self.assertTrue(summary["taskMetadataAvailable"])
            counts = summary["counts"]
            self.assertEqual(counts["total"], 2)
            self.assertEqual(counts["localCacheHits"], 1)
            self.assertEqual(counts["cacheMisses"], 1)
            self.assertEqual(counts["cacheHitRatePercent"], 50.0)
            self.assertEqual(summary["nxDurationSeconds"], 5.0)
            self.assertEqual(summary["timeline"]["spanSeconds"], 4.0)
            self.assertEqual(summary["criticalPath"]["basis"], "nx-cli-summary")
            self.assertEqual(summary["criticalPath"]["durationSeconds"], 4.0)

    def test_missing_metadata_is_explicit_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = parallel_benchmark.summarize_report_dir(
                Path(tmp), {"targetDefaults": {}, "projects": {}}
            )
        self.assertFalse(summary["taskMetadataAvailable"])
        self.assertIsNone(summary["counts"]["total"])
        self.assertIsNone(summary["counts"]["cacheHitRatePercent"])
        self.assertEqual(summary["criticalPath"]["status"], "unavailable")

    def test_render_results_marks_unavailable_values(self):
        results = [
            {
                "parallel": 3,
                "temperature": "cold",
                "measured": True,
                "wallSeconds": 12.5,
                "nxDurationSeconds": 10.0,
                "exitCode": 0,
                "counts": {"total": 4, "localCacheHits": 1, "remoteCacheHits": 0, "cacheMisses": 3, "nonCacheable": 0, "cacheHitRatePercent": 25.0},
                "criticalPath": {"status": "available", "basis": "nx-cli-summary", "durationSeconds": 8.0},
                "timeline": {"status": "available", "peakConcurrency": 3},
            },
            {
                "parallel": 4,
                "temperature": "warm",
                "measured": True,
                "wallSeconds": 11.0,
                "nxDurationSeconds": 9.0,
                "exitCode": 1,
                "counts": {"total": None, "cacheHitRatePercent": None},
                "criticalPath": {"status": "unavailable"},
                "timeline": {"status": "unavailable"},
            },
        ]
        rendered = parallel_benchmark.render_results(results)
        self.assertIn("| 3 | cold | 12.500s | 10.000s | 4 | 1 hit / 3 miss / 0 n/a | 25.0% | 8.000s (nx-cli-summary) | 3 | 0 |", rendered)
        self.assertIn("| 4 | warm | 11.000s | 9.000s | unavailable | unavailable | unavailable | unavailable | unavailable | failed (1) |", rendered)

    def test_run_matrix_records_parallelism_temperature_and_warmup(self):
        calls: list[dict] = []

        def fake_validate(**kwargs):
            calls.append(kwargs)
            report_dir = Path(kwargs["report_dir"])
            cache_dir = Path(kwargs["env"]["NX_CACHE_DIRECTORY"])
            write_json(
                cache_dir / "run.json",
                {
                    "run": {
                        "command": "nx run-many -t lint",
                        "startTime": "2026-01-01T00:00:00Z",
                        "endTime": "2026-01-01T00:00:02Z",
                    },
                    "tasks": [
                        {
                            "taskId": "a:lint",
                            "target": "lint",
                            "projectName": "a",
                            "startTime": "2026-01-01T00:00:00Z",
                            "endTime": "2026-01-01T00:00:02Z",
                            "cacheStatus": "local-cache-hit" if not kwargs["fresh"] else "cache-miss",
                            "status": 0,
                        }
                    ],
                },
            )
            write_json(
                report_dir / "nx-exec.json",
                {"executionMode": "no-cloud", "cloudState": "disabled", "exitCode": 0},
            )
            return {"exitCode": 0, "executionMode": "no-cloud", "cloudState": "disabled"}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(
                root / "nx.json",
                {"targetDefaults": {"lint": {"cache": True}}},
            )
            results = parallel_benchmark.run_matrix(
                parallels=[3, 4],
                temperatures=["cold", "warm"],
                mode="full",
                base="",
                head="",
                targets=["lint"],
                report_root=root / "bench",
                cache_dir=root / "bench" / "nx-cache",
                cpus=None,
                root=root,
                validate=fake_validate,
            )
        self.assertEqual(len(calls), 5)
        self.assertEqual(
            [(call["parallel"], call["fresh"]) for call in calls],
            [(3, False), (3, True), (4, True), (3, False), (4, False)],
        )
        self.assertTrue(all(call["env"]["NX_NO_CLOUD"] == "true" for call in calls))
        self.assertEqual(len(results), 4)
        self.assertEqual(
            [(item["parallel"], item["temperature"], item["exitCode"]) for item in results],
            [(3, "cold", 0), (4, "cold", 0), (3, "warm", 0), (4, "warm", 0)],
        )
        self.assertEqual(results[0]["counts"]["total"], 1)
        self.assertEqual(results[0]["counts"]["cacheMisses"], 1)
        self.assertEqual(results[2]["counts"]["localCacheHits"], 1)
        self.assertEqual(results[0]["system"]["pinnedCpus"], None)


if __name__ == "__main__":
    unittest.main()
