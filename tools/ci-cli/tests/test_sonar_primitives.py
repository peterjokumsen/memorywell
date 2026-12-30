from __future__ import annotations

import unittest

from memwell_ci import sonar


class SonarGatePrimitiveTests(unittest.TestCase):
    def test_poll_task_waits_for_success_and_returns_task(self):
        responses = [
            {"task": {"id": "T1", "status": "QUEUED"}},
            {"task": {"id": "T1", "status": "IN_PROGRESS"}},
            {"task": {"id": "T1", "status": "SUCCESS", "analysisId": "A1"}},
        ]
        now = {"time": 0.0}
        timings = {"pollCount": 0}
        task = sonar.poll_task(
            "https://sonar.example",
            "T1",
            "tok",
            timeout_seconds=10,
            poll_seconds=2,
            http_get=lambda url, token: responses.pop(0),
            sleep=lambda seconds: now.__setitem__("time", now["time"] + seconds),
            clock=lambda: now["time"],
            timings=timings,
        )
        self.assertEqual(task["analysisId"], "A1")
        self.assertEqual(timings["pollCount"], 3)

    def test_poll_task_fails_closed_on_failure_unknown_and_timeout(self):
        for response, pattern in (
            ({"task": {"status": "FAILED", "errorMessage": "boom"}}, "FAILED"),
            ({"task": {"status": "WEIRD"}}, "valid status"),
        ):
            with self.subTest(response=response):
                with self.assertRaisesRegex(sonar.SonarGateError, pattern):
                    sonar.poll_task(
                        "https://sonar.example",
                        "T1",
                        "tok",
                        http_get=lambda url, token, response=response: response,
                        sleep=lambda seconds: None,
                        clock=lambda: 0.0,
                    )
        now = {"time": 0.0}
        with self.assertRaisesRegex(sonar.SonarGateError, "Timed out"):
            sonar.poll_task(
                "https://sonar.example",
                "T1",
                "tok",
                timeout_seconds=2,
                poll_seconds=2,
                http_get=lambda url, token: {"task": {"status": "IN_PROGRESS"}},
                sleep=lambda seconds: now.__setitem__("time", now["time"] + seconds),
                clock=lambda: now["time"],
            )

    def test_gate_status_and_condition_normalization(self):
        self.assertEqual(sonar.normalize_gate_status("OK"), "passed")
        self.assertEqual(sonar.normalize_gate_status("error"), "failed")
        self.assertEqual(sonar.normalize_gate_status("Warn"), "warning")
        self.assertEqual(sonar.normalize_gate_status("NONE"), "unknown")
        normalized = sonar.normalize_gate_conditions(
            [
                {
                    "metric": "new_bugs",
                    "status": "OK",
                    "actualValue": "0",
                    "errorThreshold": "0",
                    "comparator": "GT",
                },
                {"metricKey": "new_coverage", "status": "ERROR", "actualValue": "50"},
                "ignored",
            ]
        )
        self.assertEqual(
            normalized,
            [
                {
                    "metricKey": "new_bugs",
                    "status": "OK",
                    "actualValue": "0",
                    "errorThreshold": "0",
                    "comparator": "GT",
                },
                {
                    "metricKey": "new_coverage",
                    "status": "ERROR",
                    "actualValue": "50",
                    "errorThreshold": "",
                    "comparator": "",
                },
            ],
        )
        status, conditions = sonar.fetch_quality_gate(
            "https://sonar.example",
            "A1",
            "tok",
            http_get=lambda url, token: {
                "projectStatus": {
                    "status": "ERROR",
                    "conditions": [{"metric": "new_bugs", "status": "ERROR"}],
                }
            },
        )
        self.assertEqual(status, "ERROR")
        self.assertEqual(len(conditions), 1)


if __name__ == "__main__":
    unittest.main()
