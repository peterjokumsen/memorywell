from __future__ import annotations

import contextlib
import io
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

    def test_success_and_pending_poll(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = self.metadata(root)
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
            )
            self.assertIn("passed", message)
            self.assertEqual(calls["task"], 2)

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

    def test_verifier_records_bounded_timings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = self.metadata(root)
            report = root / "sonar-verify.json"
            clock = {"now": 100.0}
            calls = {"task": 0}

            def http_get(url: str, token: str):
                if "/api/ce/task" in url:
                    calls["task"] += 1
                    if calls["task"] == 1:
                        return {"task": {"status": "PENDING"}}
                    return {"task": {"status": "SUCCESS", "analysisId": "A9"}}
                clock["now"] += 1.5
                return {"projectStatus": {"status": "OK", "conditions": []}}

            def sleep(seconds: float):
                clock["now"] += seconds

            sonar.verify_sonar_gate(
                metadata,
                "tok",
                timeout_seconds=30,
                poll_seconds=5,
                http_get=http_get,
                sleep=sleep,
                clock=lambda: clock["now"],
                report_path=report,
            )
            payload = json.loads(report.read_text(encoding="utf-8"))
            timings = payload["timings"]
            self.assertEqual(timings["ceTaskWaitSeconds"], 5.0)
            self.assertEqual(timings["pollCount"], 2)
            self.assertEqual(timings["gateQuerySeconds"], 1.5)
            self.assertEqual(timings["totalSeconds"], 6.5)

            # Timeout still records attempted polls and wait elapsed in a bounded report.
            def pending_http_get(url: str, token: str):
                return {"task": {"status": "IN_PROGRESS"}}

            clock["now"] = 50.0

            def endless_sleep(seconds: float):
                clock["now"] += seconds

            with self.assertRaisesRegex(sonar.SonarGateError, "Timed out"):
                sonar.verify_sonar_gate(
                    metadata,
                    "tok",
                    timeout_seconds=5,
                    poll_seconds=5,
                    http_get=pending_http_get,
                    sleep=endless_sleep,
                    clock=lambda: clock["now"],
                    report_path=report,
                )
            failed = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(failed["status"], "failure")
            self.assertGreaterEqual(failed["timings"]["pollCount"], 1)
            self.assertEqual(failed["timings"]["ceTaskWaitSeconds"], 5.0)
            self.assertGreaterEqual(failed["timings"]["totalSeconds"], 5.0)

    def test_cli(self):
        class Args:
            metadata = "missing"
            timeout = 1
            poll = 1
            report = ""

        self.assertEqual(sonar._cmd_verify(Args()), 1)

    def test_structured_report_success_failure_and_missing_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = self.metadata(root)
            report = root / "sonar-verify.json"

            def http_get(url: str, token: str):
                if "/api/ce/task" in url:
                    return {"task": {"status": "SUCCESS", "analysisId": "A1"}}
                return {
                    "projectStatus": {
                        "status": "OK",
                        "conditions": [
                            {
                                "metric": "new_bugs",
                                "actualValue": "0",
                                "comparator": "GT",
                                "errorThreshold": "0",
                                "status": "OK",
                            }
                        ],
                    }
                }

            sonar.verify_sonar_gate(
                metadata, "tok", http_get=http_get, report_path=report
            )
            payload = json.loads(report.read_text())
            self.assertEqual(payload["schemaVersion"], 1)
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["projectKey"], "proj")
            self.assertEqual(payload["analysisId"], "A1")
            self.assertEqual(payload["gateStatus"], "OK")
            self.assertEqual(len(payload["conditions"]), 1)

            def failed_gate(url: str, token: str):
                if "/api/ce/task" in url:
                    return {"task": {"status": "SUCCESS", "analysisId": "A2"}}
                return {"projectStatus": {"status": "ERROR", "conditions": []}}

            with self.assertRaisesRegex(sonar.SonarGateError, "did not pass"):
                sonar.verify_sonar_gate(
                    metadata, "tok", http_get=failed_gate, report_path=report
                )
            failed = json.loads(report.read_text())
            self.assertEqual(failed["status"], "failure")
            self.assertEqual(failed["gateStatus"], "ERROR")
            self.assertIn("did not pass", failed["error"])

            with self.assertRaisesRegex(sonar.SonarGateError, "not found"):
                sonar.verify_sonar_gate(
                    root / "missing-metadata.txt",
                    "tok",
                    http_get=http_get,
                    report_path=report,
                )
            missing = json.loads(report.read_text())
            self.assertEqual(missing["status"], "failure")
            self.assertIn("not found", missing["error"])

    def test_cli_writes_report_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = self.metadata(root)
            report = root / "report.json"
            step_summary = root / "step-summary.md"
            args = type(
                "Args",
                (),
                {
                    "metadata": str(metadata),
                    "timeout": 1,
                    "poll": 1,
                    "report": str(report),
                },
            )()
            original_verify = sonar.verify_sonar_gate

            def fake_verify(metadata_path, token, timeout, poll, **kwargs):
                payload = {
                    "schemaVersion": 1,
                    "status": "success",
                    "projectKey": "proj",
                    "ceTaskId": "T1",
                    "analysisId": "A1",
                    "gateStatus": "OK",
                    "conditions": [],
                    "error": None,
                }
                kwargs["report_path"].write_text(json.dumps(payload))
                return "ok"

            try:
                sonar.verify_sonar_gate = fake_verify
                original_env = sonar.os.environ.get("SONAR_TOKEN")
                original_summary = sonar.os.environ.get("GITHUB_STEP_SUMMARY")
                sonar.os.environ["SONAR_TOKEN"] = "tok"
                sonar.os.environ["GITHUB_STEP_SUMMARY"] = str(step_summary)
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(sonar._cmd_verify(args), 0)
                self.assertTrue(report.is_file())
                self.assertFalse(step_summary.exists())
            finally:
                sonar.verify_sonar_gate = original_verify
                if original_env is None:
                    sonar.os.environ.pop("SONAR_TOKEN", None)
                else:
                    sonar.os.environ["SONAR_TOKEN"] = original_env
                if original_summary is None:
                    sonar.os.environ.pop("GITHUB_STEP_SUMMARY", None)
                else:
                    sonar.os.environ["GITHUB_STEP_SUMMARY"] = original_summary


if __name__ == "__main__":
    unittest.main()
