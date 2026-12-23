from __future__ import annotations

import unittest

from memwell_ci import reports

SHA = "a" * 40
BASE = "b" * 40


def env(**overrides: str) -> dict[str, str]:
    payload = {
        "RUN_REPOSITORY": "peterjokumsen/memorywell",
        "RUN_ID": "1",
        "RUN_ATTEMPT": "1",
        "RUN_EVENT": "pull_request",
        "RUN_URL": "https://github.com/peterjokumsen/memorywell/actions/runs/1",
        "CANDIDATE_SHA": SHA,
        "CANDIDATE_REF": "feat/379-noop",
        "BASE_SHA": BASE,
        "BASE_REF": "main",
        "PR_NUMBER": "42",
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
    payload.update(overrides)
    return payload


class E2eNoOpReportTests(unittest.TestCase):
    REASON = "No affected platform:angular e2e tasks in the verified Nx graph (plan no-tasks, task count 0)."

    def test_web_and_bff_noop_are_explicit_not_applicable_successes(self):
        for producer, outcome_key, extra in [
            (
                "web-e2e",
                "CAPTURE_OUTCOME",
                {
                    "VISUAL_APPLICABLE": "false",
                    "BASELINE_OUTCOME": "skipped",
                    "COMPARISON_OUTCOME": "skipped",
                    "PROVENANCE_OUTCOME": "skipped",
                    "VISUAL_ARTIFACT_OUTCOME": "skipped",
                },
            ),
            ("bff-e2e", "E2E_OUTCOME", {}),
        ]:
            report = reports.build_e2e_report(
                producer,
                env(
                    **{
                        outcome_key: "skipped",
                        "E2E_NOT_APPLICABLE_REASON": self.REASON,
                        "TEST_PUBLISH_OUTCOME": "skipped",
                        **extra,
                    }
                ),
            )
            self.assertEqual(report["status"], "success")
            capture = next(c for c in report["checks"] if c["id"] == "e2e-tests")
            self.assertEqual(capture["status"], "not-applicable")
            self.assertEqual(capture["reason"], self.REASON)
            test = report["evidence"]["tests"][0]
            self.assertEqual(test["status"], "not-run")
            self.assertEqual(test["reason"], self.REASON)
            self.assertIsNone(test["total"])
            if producer == "web-e2e":
                visual = report["evidence"]["visual"]
                self.assertEqual(visual["status"], "not-applicable")
                self.assertEqual(visual["comparison"]["status"], "not-run")
                self.assertEqual(visual["comparison"]["reason"], self.REASON)
                visual_checks = [
                    c for c in report["checks"] if c["id"].startswith("visual-")
                ]
                self.assertTrue(visual_checks)
                self.assertTrue(
                    all(c["status"] == "not-applicable" for c in visual_checks)
                )
                self.assertTrue(
                    all(c["reason"] == self.REASON for c in visual_checks)
                )
            self.assertEqual(reports.validate_producer_report(report), [])


if __name__ == "__main__":
    unittest.main()
