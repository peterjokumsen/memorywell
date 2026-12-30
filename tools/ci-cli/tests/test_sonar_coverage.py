from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from memwell_ci import sonar_coverage
from memwell_ci.sonar_config import CoverageReportSpec

VALID_GO = b"mode: atomic\nexample.com/pkg/file.go:1.1,2.2 1 1\n"
VALID_LCOV = b"SF:src/app.ts\nDA:1,1\nend_of_record\n"
VALID_COBERTURA = (
    b'<?xml version="1.0"?><coverage line-rate="1"><packages><package>'
    b'<classes><class filename="a.py"><lines><line number="1" hits="1"/>'
    b"</lines></class></classes></package></packages></coverage>\n"
)


class SonarCoverageTests(unittest.TestCase):
    def test_parsers_accept_valid_reports_and_reject_malformed_or_unsafe(self):
        sonar_coverage.validate_coverage_data("go", VALID_GO)
        sonar_coverage.validate_coverage_data("javascript", VALID_LCOV)
        sonar_coverage.validate_coverage_data("python", VALID_COBERTURA)
        invalid = {
            "go": [
                b"",
                b"mode: atomic\n",
                b"mode: bad\nexample.com/a.go:1.1,2.2 1 1\n",
                b"mode: atomic\nnot a record\n",
            ],
            "javascript": [
                b"",
                b"SF:src/app.ts\nend_of_record\n",
                b"SF:\nDA:1,1\nend_of_record\n",
                b"SF:src/app.ts\nDA:1,1\nend_of_record\nSF:src/other.ts\n",
            ],
            "python": [
                b"",
                b"not xml",
                b'<!DOCTYPE x [<!ENTITY y "z">]><coverage/>',
                b"<other/>",
                b"<coverage><packages/></coverage>",
            ],
        }
        for language, payloads in invalid.items():
            for payload in payloads:
                with self.subTest(language=language, payload=payload[:20]):
                    with self.assertRaises(sonar_coverage.CoverageReportError):
                        sonar_coverage.validate_coverage_data(language, payload)

    def test_collect_configured_reports_tracks_missing_invalid_stale_and_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            go = root / "coverage/go/coverage.out"
            js = root / "coverage/apps/web/lcov.info"
            py = root / "coverage/backends/core/coverage.xml"
            for path, payload in (
                (go, VALID_GO),
                (js, VALID_LCOV),
                (py, VALID_COBERTURA),
            ):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
            specs = (
                CoverageReportSpec("go", "coverage/go/coverage.out", "sonar.go.coverage.reportPaths"),
                CoverageReportSpec("javascript", "coverage/**/lcov.info", "sonar.javascript.lcov.reportPaths"),
                CoverageReportSpec("python", "coverage/backends/core/coverage.xml", "sonar.python.coverage.reportPaths"),
            )
            reports = sonar_coverage.collect_configured_reports(root, specs)
            self.assertEqual(
                sonar_coverage.coverage_scope_status(reports, {"go", "javascript", "python"}),
                "full",
            )
            self.assertTrue(all(item.status == "available" for item in reports))
            self.assertTrue(all(len(item.sha256) == 64 for item in reports))

            old_mtime = 1_000_000_000
            os.utime(go, (old_mtime, old_mtime))
            stale = sonar_coverage.collect_configured_reports(
                root, specs, started_ns=time.time_ns() - 5_000_000_000
            )
            self.assertEqual(
                next(item for item in stale if item.language == "go").status, "stale"
            )
            self.assertEqual(
                sonar_coverage.coverage_scope_status(stale, {"go", "javascript", "python"}),
                "partial",
            )

            go.unlink()
            js.write_bytes(b"invalid")
            missing = sonar_coverage.collect_configured_reports(root, specs)
            self.assertEqual(
                next(item for item in missing if item.language == "go").status, "missing"
            )
            self.assertEqual(
                next(item for item in missing if item.language == "javascript").status,
                "invalid",
            )
            self.assertEqual(
                sonar_coverage.coverage_scope_status(missing, {"go", "javascript", "python"}),
                "partial",
            )

    def test_scope_status_never_promotes_partial_to_full(self):
        available = sonar_coverage.CoverageReportEvidence(
            "go", "coverage/go.out", "available", 10, "a" * 64
        )
        missing = sonar_coverage.CoverageReportEvidence(
            "python", "coverage/py.xml", "missing", 0, ""
        )
        self.assertEqual(
            sonar_coverage.coverage_scope_status(
                [available, missing], {"go", "python"}
            ),
            "partial",
        )
        self.assertEqual(
            sonar_coverage.coverage_scope_status([available], {"go", "python"}),
            "partial",
        )
        self.assertEqual(
            sonar_coverage.coverage_scope_status([], {"go"}), "unavailable"
        )


if __name__ == "__main__":
    unittest.main()
