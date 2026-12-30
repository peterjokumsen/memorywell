from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from memwell_ci import cli, sonar_scanner
from memwell_ci.sonar_config import ScannerPin

VERSION = "8.5.0.16571"


def _archive(path: Path, entries: dict[str, bytes]) -> str:
    with zipfile.ZipFile(path, "w") as bundle:
        for name, content in entries.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o755 << 16
            bundle.writestr(info, content)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ScannerToolchainTests(unittest.TestCase):
    def test_build_scanner_args_matches_ci_shape_and_rejects_credentials(self):
        args = sonar_scanner.build_scanner_args(
            project_key="peterjokumsen_memorywell",
            organization="peterjokumsen",
            host_url="https://sonarcloud.io",
            metadata_path="/workspace/.sonarqube/report-task.txt",
            nodejs_executable="/usr/bin/node",
            scm_revision="a" * 40,
            branch_name="local-aaaaaaaaaaaa-0123456789abcdef",
            branch_target="main",
            quality_gate_wait=False,
        )
        self.assertIn("-Dsonar.host.url=https://sonarcloud.io", args)
        self.assertIn("-Dsonar.projectKey=peterjokumsen_memorywell", args)
        self.assertIn(
            "-Dsonar.scanner.metadataFilePath=/workspace/.sonarqube/report-task.txt",
            args,
        )
        self.assertIn("-Dsonar.nodejs.executable=/usr/bin/node", args)
        self.assertIn("-Dsonar.scm.revision=" + "a" * 40, args)
        self.assertIn("-Dsonar.branch.name=local-aaaaaaaaaaaa-0123456789abcdef", args)
        self.assertIn("-Dsonar.branch.target=main", args)
        self.assertFalse(any("qualitygate" in arg for arg in args))
        self.assertFalse(any("sonar.token" in arg.lower() for arg in args))
        pr_args = sonar_scanner.build_scanner_args(
            project_key="key",
            organization="org",
            host_url="https://sonarcloud.io",
            metadata_path="report-task.txt",
            pull_request={
                "key": "12",
                "branch": "feat/x",
                "base": "main",
                "repository": "owner/repo",
            },
        )
        self.assertIn("-Dsonar.pullrequest.key=12", pr_args)
        self.assertIn("-Dsonar.qualitygate.wait=true", pr_args)
        self.assertIn("-Dsonar.qualitygate.timeout=300", pr_args)
        for bad in (
            {"scm_revision": "short"},
            {"pull_request": {"key": "1", "branch": "b", "base": "main"}},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(sonar_scanner.ScannerToolError):
                    sonar_scanner.build_scanner_args(
                        project_key="key",
                        organization="org",
                        host_url="https://sonarcloud.io",
                        metadata_path="report-task.txt",
                        **bad,
                    )
        with self.assertRaises(sonar_scanner.ScannerToolError):
            sonar_scanner._reject_unsafe_args(["-Dsonar.token=secret"])

    def test_node_compatibility_and_detection(self):
        self.assertTrue(sonar_scanner.is_compatible_nodejs_version("v24.1.0"))
        self.assertTrue(sonar_scanner.is_compatible_nodejs_version("22.12.0"))
        self.assertFalse(sonar_scanner.is_compatible_nodejs_version("22.11.9"))
        self.assertFalse(sonar_scanner.is_compatible_nodejs_version("bad"))
        self.assertEqual(
            sonar_scanner.detect_nodejs_executable(
                which=lambda name: "/usr/bin/node",
                run=lambda *args, **kwargs: type(
                    "Completed", (), {"returncode": 0, "stdout": "v24.2.0\n"}
                )(),
            ),
            "/usr/bin/node",
        )
        self.assertIsNone(
            sonar_scanner.detect_nodejs_executable(
                which=lambda name: "/usr/bin/node",
                run=lambda *args, **kwargs: type(
                    "Completed", (), {"returncode": 0, "stdout": "v20.0.0\n"}
                )(),
            )
        )

    def test_ensure_scanner_tool_downloads_verifies_caches_and_reuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive_fixture = root / "fixture.zip"
            digest = _archive(
                archive_fixture,
                {f"sonar-scanner-{VERSION}/bin/sonar-scanner": b"#!/bin/sh\nexit 0\n"},
            )
            pin = ScannerPin(
                version=VERSION,
                sha256=digest,
                url="https://example.test/scanner.zip",
                cache_root=root / "cache",
            )
            calls = {"download": 0}

            def downloader(url: str, destination: Path) -> None:
                calls["download"] += 1
                destination.write_bytes(archive_fixture.read_bytes())

            first = sonar_scanner.ensure_scanner_tool(
                root, pin=pin, downloader=downloader
            )
            self.assertFalse(first.cached)
            self.assertEqual(calls["download"], 1)
            self.assertTrue(first.path.is_file())
            self.assertEqual(
                (root / "cache" / VERSION / ".distribution-sha256").read_text().strip(),
                digest,
            )
            second = sonar_scanner.ensure_scanner_tool(
                root, pin=pin, downloader=downloader
            )
            self.assertTrue(second.cached)
            self.assertEqual(calls["download"], 1)
            self.assertEqual(second.path, first.path)

            (root / "cache" / VERSION / ".distribution-sha256").write_text("wrong\n")
            third = sonar_scanner.ensure_scanner_tool(
                root, pin=pin, downloader=downloader
            )
            self.assertFalse(third.cached)
            self.assertEqual(calls["download"], 2)

    def test_ensure_scanner_tool_fails_checksum_unsafe_archive_and_missing_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = root / "fixture.zip"
            digest = _archive(
                fixture,
                {f"sonar-scanner-{VERSION}/bin/sonar-scanner": b"#!/bin/sh\n"},
            )
            mismatch = ScannerPin(
                VERSION,
                "0" * 64,
                "https://example.test/scanner.zip",
                root / "cache",
            )
            with self.assertRaisesRegex(sonar_scanner.ScannerToolError, "mismatch"):
                sonar_scanner.ensure_scanner_tool(
                    root,
                    pin=mismatch,
                    downloader=lambda url, dest: dest.write_bytes(fixture.read_bytes()),
                )
            unsafe = root / "unsafe.zip"
            unsafe_digest = _archive(
                unsafe,
                {f"sonar-scanner-{VERSION}/../../evil": b"x"},
            )
            with self.assertRaisesRegex(sonar_scanner.ScannerToolError, "unsafe"):
                sonar_scanner.ensure_scanner_tool(
                    root,
                    pin=ScannerPin(
                        VERSION,
                        unsafe_digest,
                        "https://example.test/scanner.zip",
                        root / "cache-unsafe",
                    ),
                    downloader=lambda url, dest: dest.write_bytes(unsafe.read_bytes()),
                )
            missing_binary = root / "missing.zip"
            missing_digest = _archive(
                missing_binary, {f"sonar-scanner-{VERSION}/bin/other": b"x"}
            )
            with self.assertRaisesRegex(sonar_scanner.ScannerToolError, "bin/sonar-scanner"):
                sonar_scanner.ensure_scanner_tool(
                    root,
                    pin=ScannerPin(
                        VERSION,
                        missing_digest,
                        "https://example.test/scanner.zip",
                        root / "cache-missing",
                    ),
                    downloader=lambda url, dest: dest.write_bytes(
                        missing_binary.read_bytes()
                    ),
                )

    def test_cli_sonar_tool_install_subcommand_writes_runner_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            executable = root / "sonar-scanner"
            executable.write_text("#!/bin/sh\necho 'SonarScanner CLI 8.5.0.16571'\n", encoding="utf-8")
            executable.chmod(0o755)
            output = root / "github-output"
            env_file = root / "github-env"
            path_file = root / "github-path"
            tool = sonar_scanner.ScannerTool(
                executable, VERSION, root, True, "a" * 64
            )
            stdout = io.StringIO()
            with mock.patch.object(
                sonar_scanner, "ensure_scanner_tool", return_value=tool
            ), mock.patch.object(Path, "home", return_value=root):
                with contextlib.redirect_stdout(stdout):
                    code = cli.main(
                        [
                            "sonar-tool",
                            "install",
                            "--root",
                            str(root),
                            "--github-output",
                            str(output),
                            "--github-env",
                            str(env_file),
                            "--github-path",
                            str(path_file),
                        ]
                    )
            self.assertEqual(code, 0, stdout.getvalue())
            self.assertIn(f"version={VERSION}", output.read_text())
            self.assertIn(f"SONAR_SCANNER_VERSION={VERSION}", env_file.read_text())
            self.assertIn(str(root / ".local" / "bin"), path_file.read_text())
            self.assertTrue((root / ".local" / "bin" / "sonar-scanner").is_symlink())

    def test_unsafe_zip_symlink_entry_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "symlink.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                info = zipfile.ZipInfo(f"sonar-scanner-{VERSION}/link")
                info.external_attr = (0o120777 << 16)
                bundle.writestr(info, b"target")
                info = zipfile.ZipInfo(f"sonar-scanner-{VERSION}/bin/sonar-scanner")
                info.external_attr = 0o755 << 16
                bundle.writestr(info, b"#!/bin/sh\n")
            with self.assertRaisesRegex(sonar_scanner.ScannerToolError, "unsafe"):
                sonar_scanner._extract_zip_safely(archive, root / "out")


if __name__ == "__main__":
    unittest.main()
