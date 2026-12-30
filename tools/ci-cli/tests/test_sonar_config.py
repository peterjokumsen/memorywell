from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from memwell_ci import sonar_config

ROOT = Path(__file__).resolve().parents[3]


class SonarConfigTests(unittest.TestCase):
    def test_repository_pins_and_project_configuration(self):
        pin = sonar_config.load_scanner_pin(
            ROOT, cache_root=Path("/tmp/sonar-cache")
        )
        self.assertRegex(pin.version, r"^\d+\.\d+\.\d+\.\d+$")
        self.assertRegex(pin.sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(
            pin.url,
            "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli/"
            f"sonar-scanner-cli-{pin.version}.zip",
        )
        self.assertEqual(pin.cache_root, Path("/tmp/sonar-cache"))

        project = sonar_config.load_sonar_project(ROOT)
        self.assertEqual(project.project_key, "peterjokumsen_memorywell")
        self.assertEqual(project.organization, "peterjokumsen")
        self.assertEqual(project.host_url, "https://sonarcloud.io")
        languages = {spec.language for spec in project.coverage_specs}
        self.assertEqual(languages, {"python", "javascript", "go"})
        self.assertIn(
            "coverage/tools/memwell-cli/coverage.out",
            [spec.pattern for spec in project.coverage_specs],
        )
        self.assertNotIn(
            "coverage/backends/workers/coverage.xml",
            [spec.pattern for spec in project.coverage_specs],
        )

    def test_properties_parser_is_strict_and_ignores_comments(self):
        parsed = sonar_config.parse_properties(
            "# comment\n! other\nsonar.projectKey=key\nsonar.organization=org\n"
        )
        self.assertEqual(parsed["sonar.projectKey"], "key")
        for invalid in (
            "sonar.projectKey=key\nwithout-separator\n",
            "=value\n",
            "sonar.projectKey=a\nsonar.projectKey=b\n",
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(sonar_config.SonarConfigError):
                    sonar_config.parse_properties(invalid)

    def test_coverage_specs_reject_unsafe_or_unknown_properties(self):
        specs = sonar_config.coverage_specs_from_properties(
            {
                "sonar.python.coverage.reportPaths": "coverage/a.xml,coverage/b.xml",
                "sonar.go.coverage.reportPaths": "coverage/go.out",
                "sonar.javascript.lcov.reportPaths": "coverage/**/lcov.info",
            }
        )
        self.assertEqual(
            [(spec.language, spec.pattern) for spec in specs],
            [
                ("python", "coverage/a.xml"),
                ("python", "coverage/b.xml"),
                ("go", "coverage/go.out"),
                ("javascript", "coverage/**/lcov.info"),
            ],
        )
        for properties in (
            {"sonar.python.coverage.reportPaths": "../outside.xml"},
            {"sonar.python.coverage.reportPaths": "/absolute.xml"},
            {"sonar.unknown.coverage.reportPaths": "coverage/a.xml"},
            {"sonar.python.coverage.reportPaths": "coverage/a.xml,coverage/a.xml"},
        ):
            with self.subTest(properties=properties):
                if list(properties.values()) == ["coverage/a.xml,coverage/a.xml"]:
                    self.assertEqual(
                        len(sonar_config.coverage_specs_from_properties(properties)), 1
                    )
                    continue
                with self.assertRaises(sonar_config.SonarConfigError):
                    sonar_config.coverage_specs_from_properties(properties)

    def test_project_config_fails_closed_on_missing_or_wrong_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sonar-project.properties").write_text(
                "sonar.projectKey=key\nsonar.organization=org\n"
                "sonar.go.coverage.reportPaths=coverage/go.out\n",
                encoding="utf-8",
            )
            project = sonar_config.load_sonar_project(root)
            self.assertEqual(project.project_key, "key")
            (root / "sonar-project.properties").write_text(
                "sonar.projectKey=bad key\nsonar.organization=org\n"
                "sonar.go.coverage.reportPaths=coverage/go.out\n",
                encoding="utf-8",
            )
            with self.assertRaises(sonar_config.SonarConfigError):
                sonar_config.load_sonar_project(root)
            (root / "sonar-project.properties").write_text(
                "sonar.projectKey=key\nsonar.organization=org\n"
                "sonar.host.url=https://other.example\n"
                "sonar.go.coverage.reportPaths=coverage/go.out\n",
                encoding="utf-8",
            )
            with self.assertRaises(sonar_config.SonarConfigError):
                sonar_config.load_sonar_project(root)


if __name__ == "__main__":
    unittest.main()
