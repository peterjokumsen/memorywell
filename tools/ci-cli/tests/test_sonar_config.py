from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from memwell_ci import sonar_config

ROOT = Path(__file__).resolve().parents[3]


class SonarConfigTests(unittest.TestCase):
    def test_repository_scanner_pin_matches_official_distribution(self):
        pin = sonar_config.load_scanner_pin(
            ROOT, cache_root=Path("/tmp/sonar-cache")
        )
        self.assertEqual(pin.version, "8.5.0.16571")
        self.assertRegex(pin.sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(
            pin.url,
            "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli/"
            f"sonar-scanner-cli-{pin.version}.zip",
        )
        self.assertEqual(pin.cache_root, Path("/tmp/sonar-cache"))

    def test_scanner_pin_rejects_invalid_or_missing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github" / "toolchains").mkdir(parents=True)
            with self.assertRaises(sonar_config.SonarConfigError):
                sonar_config.load_scanner_pin(root)
            for version, sha in (
                ("bad", "a" * 64),
                ("8.5.0.16571", "not-a-sha"),
            ):
                (root / ".github" / "toolchains" / "sonarscanner-version").write_text(
                    version + "\n", encoding="utf-8"
                )
                (root / ".github" / "toolchains" / "sonarscanner-sha256").write_text(
                    sha + "\n", encoding="utf-8"
                )
                with self.subTest(version=version, sha=sha):
                    with self.assertRaises(sonar_config.SonarConfigError):
                        sonar_config.load_scanner_pin(root)


if __name__ == "__main__":
    unittest.main()
