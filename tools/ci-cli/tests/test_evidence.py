from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import evidence


class EvidenceTests(unittest.TestCase):
    def test_nx_profile_and_run_metrics_distinguish_cache_and_non_cacheable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "nx.json").write_text(
                json.dumps(
                    {
                        "targetDefaults": {
                            "build": {"cache": True},
                            "lint": {"cache": True},
                            "test:coverage": {"cache": True},
                        }
                    }
                )
            )
            project = root / "apps" / "web"
            project.mkdir(parents=True)
            (project / "project.json").write_text(
                json.dumps(
                    {
                        "name": "web",
                        "targets": {
                            "ensure-coverage-dir": {"cache": False},
                        },
                    }
                )
            )
            cacheability = evidence.load_cacheability(root)
            self.assertTrue(evidence.cacheable_for(cacheability, "web", "build"))
            self.assertFalse(
                evidence.cacheable_for(cacheability, "web", "ensure-coverage-dir")
            )
            self.assertIsNone(evidence.cacheable_for(cacheability, "web", "other"))

            profile = [
                {"name": "thread_name", "ph": "M"},
                {
                    "name": "web:build",
                    "ph": "X",
                    "dur": 1_500_000,
                    "args": {
                        "target": {"project": "web", "target": "build"},
                        "status": "remote-cache",
                    },
                },
                {
                    "name": "web:lint",
                    "ph": "X",
                    "dur": 250_000,
                    "args": {
                        "target": {"project": "web", "target": "lint"},
                        "status": "local-cache-kept-existing",
                    },
                },
            ]
            (root / "nx-profile.json").write_text(json.dumps(profile))
            run = {
                "run": {
                    "command": "nx run-many -t build lint",
                    "startTime": "2026-01-01T00:00:00.000Z",
                    "endTime": "2026-01-01T00:00:10.000Z",
                },
                "tasks": [
                    {
                        "taskId": "web:build",
                        "target": "build",
                        "projectName": "web",
                        "hash": "h1",
                        "startTime": "2026-01-01T00:00:01.000Z",
                        "endTime": "2026-01-01T00:00:02.000Z",
                        "cacheStatus": "remote-cache-hit",
                        "status": 0,
                    },
                    {
                        "taskId": "web:lint",
                        "target": "lint",
                        "projectName": "web",
                        "hash": "h2",
                        "startTime": "2026-01-01T00:00:02.000Z",
                        "endTime": "2026-01-01T00:00:03.000Z",
                        "cacheStatus": "local-cache-hit",
                        "status": 0,
                    },
                    {
                        "taskId": "web:ensure-coverage-dir",
                        "target": "ensure-coverage-dir",
                        "projectName": "web",
                        "hash": "h3",
                        "startTime": "2026-01-01T00:00:03.000Z",
                        "endTime": "2026-01-01T00:00:04.000Z",
                        "cacheStatus": "cache-miss",
                        "status": 0,
                    },
                    {
                        "taskId": "web:test:coverage",
                        "target": "test:coverage",
                        "projectName": "web",
                        "hash": "h4",
                        "startTime": "2026-01-01T00:00:04.000Z",
                        "endTime": "2026-01-01T00:00:05.000Z",
                        "cacheStatus": "cache-miss",
                        "status": 1,
                        "profile": True,
                    },
                ],
            }
            (root / "nx-run.json").write_text(json.dumps(run))
            invocation = evidence.collect_nx_invocation(
                root,
                cacheability,
                command="nx run-many -t build lint",
                exit_code=1,
                auto_discover=False,
            )
            self.assertTrue(invocation["available"])
            self.assertEqual(invocation["durationSeconds"], 10.0)
            summary = invocation["summary"]
            self.assertEqual(summary["total"], 4)
            self.assertEqual(summary["remoteCacheHits"], 1)
            self.assertEqual(summary["localCacheHits"], 1)
            self.assertEqual(summary["cacheMisses"], 1)
            self.assertEqual(summary["nonCacheable"], 1)
            self.assertEqual(summary["cacheableObserved"], 3)
            self.assertEqual(summary["cacheHitRatePercent"], round(2 / 3 * 100, 2))
            self.assertEqual(summary["failed"], 1)
            task_by_id = {item["id"]: item for item in invocation["tasks"]}
            self.assertEqual(task_by_id["web:ensure-coverage-dir"]["cache"], "non-cacheable")
            self.assertEqual(task_by_id["web:test:coverage"]["status"], "failure")

            # Profile-only fallback preserves status/cache without run.json.
            (root / "nx-run.json").unlink()
            fallback = evidence.collect_nx_invocation(
                root, cacheability, auto_discover=False
            )
            self.assertTrue(fallback["available"])
            self.assertEqual(fallback["summary"]["remoteCacheHits"], 1)
            self.assertEqual(fallback["summary"]["localCacheHits"], 1)
            statuses = {item["id"]: item["status"] for item in fallback["tasks"]}
            self.assertEqual(statuses["web:build"], "success")

    def test_missing_or_malformed_nx_metadata_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = evidence.collect_nx_invocation(
                root, {"targetDefaults": {}, "projects": {}}, auto_discover=False
            )
            self.assertFalse(missing["available"])
            self.assertEqual(missing["tasks"], [])
            self.assertIn("unavailableReason", missing)
            (root / "nx-profile.json").write_text("{bad")
            (root / "nx-run.json").write_text("{}")
            invalid = evidence.collect_nx_invocation(
                root, {"targetDefaults": {}, "projects": {}}, auto_discover=False
            )
            self.assertFalse(invalid["available"])
            self.assertIn("invalid Nx metadata", invalid["unavailableReason"])

    def test_task_timeline_cli_summary_and_graph_critical_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "nx.json").write_text(
                json.dumps({"targetDefaults": {"build": {"cache": True}, "lint": {"cache": True}, "test:coverage": {"cache": True}}})
            )
            run = {
                "run": {
                    "command": "nx affected -t lint build test:coverage",
                    "startTime": "2026-01-01T00:00:00.000Z",
                    "endTime": "2026-01-01T00:00:10.000Z",
                },
                "tasks": [
                    {
                        "taskId": "a:build",
                        "target": "build",
                        "projectName": "a",
                        "hash": "h1",
                        "startTime": "2026-01-01T00:00:00.000Z",
                        "endTime": "2026-01-01T00:00:02.000Z",
                        "cacheStatus": "remote-cache-hit",
                        "status": 0,
                    },
                    {
                        "taskId": "b:test:coverage",
                        "target": "test:coverage",
                        "projectName": "b",
                        "hash": "h2",
                        "startTime": "2026-01-01T00:00:01.000Z",
                        "endTime": "2026-01-01T00:00:04.000Z",
                        "cacheStatus": "cache-miss",
                        "status": 0,
                    },
                    {
                        "taskId": "c:lint",
                        "target": "lint",
                        "projectName": "c",
                        "hash": "h3",
                        "startTime": "2026-01-01T00:00:04.000Z",
                        "endTime": "2026-01-01T00:00:05.000Z",
                        "cacheStatus": "cache-miss",
                        "status": 1,
                    },
                ],
            }
            (root / "nx-run.json").write_text(json.dumps(run))
            (root / "nx-output.log").write_text(
                "\x1b[32m  Run duration:      10.5s\x1b[0m\n"
                "  Critical path:     4.5s (2 tasks)\n"
                "  token=ghp_supersecrettokenvalue1234567890\n"
            )
            (root / "nx-task-graph.json").write_text(
                json.dumps(
                    {
                        "tasks": {
                            "tasks": {},
                            "dependencies": {
                                "a:build": [],
                                "b:test:coverage": ["a:build"],
                                "c:lint": [],
                            },
                        }
                    }
                )
            )
            cacheability = evidence.load_cacheability(root)
            invocation = evidence.collect_nx_invocation(
                root,
                cacheability,
                command="nx affected",
                exit_code=1,
                log_path=root / "nx-output.log",
                auto_discover=False,
            )
            self.assertTrue(invocation["available"])
            task = invocation["tasks"][0]
            self.assertEqual(task["startedAt"], "2026-01-01T00:00:00.000Z")
            self.assertEqual(task["finishedAt"], "2026-01-01T00:00:02.000Z")
            timeline = invocation["timeline"]
            self.assertEqual(timeline["status"], "available")
            self.assertEqual(timeline["spanSeconds"], 5.0)
            self.assertEqual(timeline["peakConcurrency"], 2)
            self.assertEqual(timeline["summedTaskSeconds"], 6.0)
            self.assertEqual(timeline["unaccountedWallSeconds"], 5.0)
            critical = invocation["criticalPath"]
            self.assertEqual(critical["status"], "available")
            self.assertEqual(critical["basis"], "nx-task-graph")
            self.assertEqual(critical["durationSeconds"], 5.0)
            self.assertEqual(critical["taskCount"], 2)
            self.assertEqual(critical["path"], ["a:build", "b:test:coverage"])
            self.assertEqual(invocation["cliSummary"]["criticalPathSeconds"], 4.5)
            self.assertEqual(invocation["cliSummary"]["runDurationSeconds"], 10.5)
            self.assertNotIn("ghp_supersecrettokenvalue1234567890", json.dumps(invocation))

            (root / "nx-task-graph.json").unlink()
            cli_only = evidence.collect_nx_invocation(
                root,
                cacheability,
                log_path=root / "nx-output.log",
                auto_discover=False,
            )
            self.assertEqual(cli_only["criticalPath"]["basis"], "nx-cli-summary")
            self.assertEqual(cli_only["criticalPath"]["durationSeconds"], 4.5)
            self.assertEqual(cli_only["criticalPath"]["taskCount"], 2)

            (root / "nx-output.log").unlink()
            no_summary = evidence.collect_nx_invocation(
                root,
                cacheability,
                log_path=root / "nx-output.log",
                auto_discover=False,
            )
            self.assertEqual(no_summary["criticalPath"]["status"], "unavailable")
            self.assertEqual(no_summary["cliSummary"]["status"], "unavailable")
            self.assertEqual(no_summary["timeline"]["status"], "available")

    def test_no_tasks_has_null_hit_rate_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "nx-profile.json").write_text("[]")
            invocation = evidence.collect_nx_invocation(
                root, {"targetDefaults": {}, "projects": {}}, auto_discover=False
            )
            self.assertTrue(invocation["available"])
            self.assertEqual(invocation["summary"]["total"], 0)
            self.assertIsNone(invocation["summary"]["cacheHitRatePercent"])
            self.assertEqual(invocation["summary"]["cacheableObserved"], 0)

    def test_resource_metrics_units_mapping_and_unavailable_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metrics_dir = root / "metrics"
            metrics_dir.mkdir()
            records = [
                {
                    "timestamp": 1760000000000,
                    "processes": [
                        {"pid": 10, "cpu": 150, "memory": 256 * 1024 * 1024},
                        {"pid": 11, "cpu": 50, "memory": 64 * 1024 * 1024},
                        {"pid": 99, "cpu": 25, "memory": 16 * 1024 * 1024},
                        {"pid": 12, "cpu": 100, "memory": 32 * 1024 * 1024},
                    ],
                    "metadata": {
                        "groups": {
                            "demo:build": {
                                "groupType": "Task",
                                "displayName": "demo:build",
                                "id": "demo:build",
                            },
                            "batch-group": {
                                "groupType": "Batch",
                                "displayName": "batch",
                                "id": "batch-group",
                                "taskIds": ["a:test", "b:test"],
                            },
                            "MainCLI": {
                                "groupType": "MainCLI",
                                "displayName": "Main CLI",
                                "id": "MainCLI",
                            },
                        },
                        "processes": {
                            "10": {
                                "groupId": "demo:build",
                                "command": "secret command --token abc",
                            },
                            "11": {"groupId": "MainCLI"},
                            "12": {"groupId": "batch-group"},
                        },
                    },
                },
                {
                    "timestamp": 1760000001000,
                    "processes": [
                        {"pid": 10, "cpu": 100, "memory": 300 * 1024 * 1024},
                    ],
                    "metadata": {"groups": {}, "processes": {}},
                },
            ]
            (metrics_dir / "run-metrics-uuid").write_text(
                "\n".join(json.dumps(item) for item in records) + "\n"
            )
            (metrics_dir / "run-metrics-uuid.complete").write_text("")
            parsed = evidence.parse_resource_metrics(metrics_dir)
            self.assertEqual(parsed["status"], "available")
            self.assertEqual(parsed["samples"], 2)
            self.assertEqual(parsed["durationSeconds"], 1.0)
            self.assertEqual(parsed["averageCpuCores"], 2.125)
            self.assertEqual(parsed["peakCpuCores"], 3.25)
            self.assertEqual(parsed["peakMemoryMiB"], 368.0)
            groups = {item["id"]: item for item in parsed["groups"]}
            self.assertIn("demo:build", groups)
            self.assertEqual(groups["demo:build"]["groupType"], "Task")
            self.assertEqual(groups["demo:build"]["peakCpuCores"], 1.5)
            self.assertEqual(groups["MainCLI"]["groupType"], "MainCLI")
            self.assertEqual(groups["batch-group"]["groupType"], "Batch")
            self.assertEqual(groups["batch-group"]["taskIds"], ["a:test", "b:test"])
            self.assertIn("__unattributed__", groups)
            self.assertNotIn("secret command", json.dumps(parsed))
            self.assertNotIn("token", json.dumps(parsed))

            empty = evidence.parse_resource_metrics(root / "missing")
            self.assertEqual(empty["status"], "unavailable")
            self.assertIn("reason", empty)

            bad_dir = root / "bad"
            bad_dir.mkdir()
            (bad_dir / "run-metrics-x").write_text("not json\n")
            invalid = evidence.parse_resource_metrics(bad_dir)
            self.assertEqual(invalid["status"], "invalid")
            self.assertIn("malformed", invalid["reason"])

            empty_samples = root / "empty-samples"
            empty_samples.mkdir()
            (empty_samples / "run-metrics-y").write_text(
                json.dumps({"timestamp": 1, "processes": []}) + "\n"
            )
            self.assertEqual(
                evidence.parse_resource_metrics(empty_samples)["status"], "unavailable"
            )

    def test_junit_parsing_valid_empty_invalid_and_multiple(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.xml").write_text(
                '<testsuites tests="3" failures="1" errors="0" skipped="0" time="2.5">'
                '<testsuite tests="2" failures="1" errors="0" skipped="0" time="1.5"/>'
                '<testsuite tests="1" failures="0" errors="0" skipped="0" time="1.0"/>'
                "</testsuites>"
            )
            parsed = evidence.parse_junit([root / "a.xml"])
            self.assertEqual(parsed["status"], "failed")
            self.assertEqual(parsed["tests"], 3)
            self.assertEqual(parsed["passed"], 2)
            self.assertEqual(parsed["failed"], 1)
            self.assertEqual(parsed["durationSeconds"], 2.5)
            (root / "empty.xml").write_text('<testsuite tests="0" time="0"/>')
            empty = evidence.parse_junit([root / "empty.xml"])
            self.assertEqual(empty["status"], "empty")
            self.assertEqual(empty["tests"], 0)
            (root / "bad.xml").write_text("<testsuite")
            invalid = evidence.parse_junit([root / "bad.xml"])
            self.assertEqual(invalid["status"], "invalid")
            missing = evidence.parse_junit([root / "missing.xml"])
            self.assertEqual(missing["status"], "unavailable")

    def test_cloud_error_classification_and_nx_error_excerpts(self):
        self.assertEqual(
            evidence.classify_cloud_error("Nx Cloud: no credits left"), "quota-exhausted"
        )
        self.assertEqual(
            evidence.classify_cloud_error("Nx Cloud: HTTP 401 unauthorized"), "auth-failed"
        )
        self.assertEqual(
            evidence.classify_cloud_error("Nx Cloud encountered problems: connect ECONNREFUSED"),
            "cloud-outage",
        )
        self.assertEqual(
            evidence.classify_cloud_error("no credits left", trusted_source=True),
            "quota-exhausted",
        )
        self.assertIsNone(evidence.classify_cloud_error("2 tests failed"))
        self.assertIsNone(
            evidence.classify_cloud_error(
                "task log: credit quota 403 network error\nRunning targets failed"
            )
        )
        lines = evidence.extract_nx_errors(
            "token=supersecret\nERROR task failed\nall good\nFailed task: x"
        )
        joined = "\n".join(lines)
        self.assertIn("task failed", joined)
        self.assertNotIn("supersecret", joined)

    def test_coverage_group_loading(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "coverage.json"
            path.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "label": "Web",
                        "reports": [{"name": "app", "linesCovered": 8, "linesTotal": 10}],
                        "totals": {"linesCovered": 8, "linesTotal": 10, "linePercent": 80.0},
                    }
                )
            )
            group = evidence.load_coverage_group(path, "web", "Web")
            self.assertEqual(group["status"], "available")
            self.assertEqual(group["totals"]["linePercent"], 80.0)
            missing = evidence.load_coverage_group(
                root / "missing.json", "web", "Web"
            )
            self.assertEqual(missing["status"], "unavailable")
            path.write_text('{"schemaVersion": 2}')
            invalid = evidence.load_coverage_group(path, "web", "Web")
            self.assertEqual(invalid["status"], "invalid")
            path.write_text("not json")
            self.assertEqual(
                evidence.load_coverage_group(path, "web", "Web")["status"], "invalid"
            )
            path.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "label": "Web",
                        "reports": [],
                        "totals": {"linesCovered": 0, "linesTotal": 0},
                    }
                )
            )
            empty = evidence.load_coverage_group(path, "web", "Web")
            self.assertEqual(empty["status"], "unavailable")
            self.assertIn("no report entries", empty["reason"])


if __name__ == "__main__":
    unittest.main()
