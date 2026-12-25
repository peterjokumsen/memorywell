from __future__ import annotations

import unittest

from memwell_ci import sonar_scanner


class SonarScannerEvidenceTests(unittest.TestCase):
    def test_full_generic_scanner_evidence_is_normalized(self):
        evidence = sonar_scanner.scanner_evidence(
            {
                "SONAR_SCANNER_TOOL": "sonarscanner-cli",
                "SONAR_SCANNER_VERSION": "8.5.0.16571",
                "SONAR_SCANNER_MODE": "full-sonarscanner-cli",
                "SONAR_SCANNER_CLASSIFICATION": "full-scope",
                "SONAR_SCANNER_REASON": "pinned-sonarscanner-cli-full-scope",
                "SONAR_SCANNER_METADATA_PATH": ".sonarqube/report-task.txt",
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_REF": "refs/pull/12/merge",
                "CANDIDATE_SHA": "a" * 40,
                "BASE_SHA": "b" * 40,
                "PR_NUMBER": "12",
            }
        )
        self.assertEqual(evidence["mode"], sonar_scanner.MODE_FULL)
        self.assertEqual(evidence["classification"], sonar_scanner.CLASSIFICATION_FULL)
        self.assertEqual(evidence["scannerTool"], "sonarscanner-cli")
        self.assertEqual(evidence["scannerVersion"], "8.5.0.16571")
        self.assertEqual(evidence["metadataPath"], ".sonarqube/report-task.txt")
        self.assertEqual(evidence["reason"], "pinned-sonarscanner-cli-full-scope")
        self.assertEqual(evidence["proof"]["candidateSha"], "a" * 40)
        self.assertEqual(evidence["proof"]["baseSha"], "b" * 40)
        self.assertEqual(evidence["proof"]["pullRequest"], "12")

    def test_missing_or_malformed_values_fail_closed_to_unknown(self):
        evidence = sonar_scanner.scanner_evidence({})
        self.assertEqual(evidence["mode"], sonar_scanner.MODE_UNKNOWN)
        self.assertEqual(evidence["classification"], sonar_scanner.CLASSIFICATION_UNKNOWN)
        self.assertEqual(evidence["scannerTool"], sonar_scanner.MODE_UNKNOWN)
        self.assertEqual(evidence["reason"], "scanner-evidence-unavailable")
        self.assertEqual(evidence["metadataPath"], ".sonarqube/report-task.txt")

        malformed = sonar_scanner.scanner_evidence(
            {
                "SONAR_SCANNER_TOOL": "other-scanner",
                "SONAR_SCANNER_MODE": "full-other-scanner",
                "SONAR_SCANNER_CLASSIFICATION": "other-impact",
                "SONAR_SCANNER_REASON": "x" * 500,
            }
        )
        self.assertEqual(malformed["mode"], sonar_scanner.MODE_UNKNOWN)
        self.assertEqual(malformed["classification"], sonar_scanner.CLASSIFICATION_UNKNOWN)
        self.assertEqual(malformed["scannerTool"], sonar_scanner.MODE_UNKNOWN)
        self.assertLessEqual(len(malformed["reason"]), sonar_scanner.MAX_REASON_CHARS)


if __name__ == "__main__":
    unittest.main()
