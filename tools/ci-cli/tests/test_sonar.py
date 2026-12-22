from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from memwell_ci import sonar


class SonarTests(unittest.TestCase):
    def metadata(self, root: Path, text: str | None = None) -> Path:
        path = root / "report-task.txt"
        path.write_text(
            text
            if text is not None
            else "projectKey=proj\nserverUrl=https://sonar.example/\nceTaskId=TASK1\n"
        )
        return path

    def test_success_and_pending_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = self.metadata(root)
            summary = root / "summary.md"
            calls = {"task": 0}
            now = {"time": 0.0}

            def http_get(url: str, token: str):
                self.assertEqual(token, "tok")
                if "/api/ce/task" in url:
                    calls["task"] += 1
                    status = "PENDING" if calls["task"] == 1 else "SUCCESS"
                    return {"task": {"status": status, "analysisId": "A1"}}
                return {
                    "projectStatus": {
                        "status": "OK",
                        "conditions": [
                            {"metric": "new_bugs", "actualValue": "0", "comparator": "GT", "errorThreshold": "0", "status": "OK"}
                        ],
                    }
                }

            def sleep(seconds: float):
                now["time"] += seconds

            message = sonar.verify_sonar_gate(
                metadata,
                "tok",
                http_get=http_get,
                sleep=sleep,
                clock=lambda: now["time"],
                summary_path=str(summary),
            )
            self.assertIn("passed", message)
            self.assertEqual(calls["task"], 2)
            self.assertIn("SonarCloud quality gate", summary.read_text())
            self.assertIn("new_bugs", summary.read_text())

    def test_failure_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = self.metadata(root)
            with self.assertRaisesRegex(sonar.SonarGateError, "SONAR_TOKEN"):
                sonar.verify_sonar_gate(metadata, "", http_get=lambda u, t: {})
            with self.assertRaisesRegex(sonar.SonarGateError, "not found"):
                sonar.verify_sonar_gate(root / "missing", "tok", http_get=lambda u, t: {})
            bad = self.metadata(root, "projectKey=x\n")
            with self.assertRaisesRegex(sonar.SonarGateError, "Incomplete"):
                sonar.verify_sonar_gate(bad, "tok", http_get=lambda u, t: {})
            metadata = self.metadata(root)

            def task_response(payload):
                return lambda url, token: payload

            with self.assertRaisesRegex(sonar.SonarGateError, "FAILED"):
                sonar.verify_sonar_gate(
                    metadata,
                    "tok",
                    http_get=task_response({"task": {"status": "FAILED", "errorMessage": "boom"}}),
                )
            with self.assertRaisesRegex(sonar.SonarGateError, "valid status"):
                sonar.verify_sonar_gate(
                    metadata, "tok", http_get=task_response({"task": {}})
                )
            now = {"time": 0.0}

            def advance(seconds: float):
                now["time"] += seconds

            with self.assertRaisesRegex(sonar.SonarGateError, "Timed out"):
                sonar.verify_sonar_gate(
                    metadata,
                    "tok",
                    timeout_seconds=5,
                    poll_seconds=5,
                    http_get=task_response({"task": {"status": "IN_PROGRESS"}}),
                    sleep=advance,
                    clock=lambda: now["time"],
                )
            with self.assertRaisesRegex(sonar.SonarGateError, "analysisId"):
                sonar.verify_sonar_gate(
                    metadata,
                    "tok",
                    http_get=task_response({"task": {"status": "SUCCESS"}}),
                )

            def gate_failed(url, token):
                if "/api/ce/task" in url:
                    return {"task": {"status": "SUCCESS", "analysisId": "A2"}}
                return {
                    "projectStatus": {
                        "status": "ERROR",
                        "conditions": [
                            {"metric": "new_coverage", "actualValue": "50", "comparator": "LT", "errorThreshold": "80", "status": "ERROR"}
                        ],
                    }
                }

            with self.assertRaisesRegex(sonar.SonarGateError, "did not pass"):
                sonar.verify_sonar_gate(metadata, "tok", http_get=gate_failed)

    def test_http_get_json(self):
        class Response:
            def __init__(self, payload):
                self.payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return self.payload

        original = sonar.urllib.request.urlopen
        try:
            sonar.urllib.request.urlopen = lambda request, timeout=None: Response(b'{"ok":true}')
            self.assertEqual(sonar._http_get_json("https://example.test", "tok"), {"ok": True})
            sonar.urllib.request.urlopen = lambda request, timeout=None: Response(b"not json")
            with self.assertRaisesRegex(sonar.SonarGateError, "request failed"):
                sonar._http_get_json("https://example.test", "tok")
            error = urllib.error.HTTPError("https://example.test", 401, "unauthorized", {}, None)
            sonar.urllib.request.urlopen = lambda request, timeout=None: (_ for _ in ()).throw(error)
            with self.assertRaisesRegex(sonar.SonarGateError, "HTTP 401"):
                sonar._http_get_json("https://example.test", "tok")
        finally:
            sonar.urllib.request.urlopen = original

    def test_cli(self):
        class Args:
            metadata = "missing"
            timeout = 1
            poll = 1

        self.assertEqual(sonar._cmd_verify(Args()), 1)


if __name__ == "__main__":
    unittest.main()
