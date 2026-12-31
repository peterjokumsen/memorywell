from __future__ import annotations

import contextlib
import hashlib
import io
import ssl
import tempfile
import unittest
import urllib.request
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


class _FakeResponse:
    def __init__(self, chunks: list[bytes], final_url: str) -> None:
        self.chunks = list(chunks)
        self.final_url = final_url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def geturl(self) -> str:
        return self.final_url

    def read(self, size: int) -> bytes:
        return self.chunks.pop(0) if self.chunks else b""


class _FakeOpener:
    def __init__(self, response) -> None:
        self.response = response
        self.calls = []

    def open(self, request, timeout=None):
        self.calls.append((request, timeout))
        return self.response


class ScannerToolchainTests(unittest.TestCase):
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
            _archive(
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

    def test_downloader_enforces_https_initial_final_urls_and_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "scanner.zip"
            for bad in (
                "http://example.test/scanner.zip",
                "file:///tmp/scanner.zip",
            ):
                with self.subTest(url=bad):
                    with self.assertRaisesRegex(
                        sonar_scanner.ScannerToolError, "non-HTTPS"
                    ):
                        sonar_scanner._download_once(bad, destination)
            with self.assertRaisesRegex(
                sonar_scanner.ScannerToolError, "embedded credentials"
            ):
                sonar_scanner._download_once(
                    "https://user:pass@example.test/scanner.zip", destination
                )
            opener = _FakeOpener(
                _FakeResponse([b"abc", b"def"], "https://example.test/a.zip")
            )
            with mock.patch.object(
                sonar_scanner, "_download_opener", return_value=opener
            ):
                sonar_scanner._download_once(
                    "https://example.test/a.zip", destination
                )
            self.assertEqual(destination.read_bytes(), b"abcdef")
            self.assertEqual(opener.calls[0][1], sonar_scanner.DOWNLOAD_TIMEOUT_SECONDS)
            insecure_final = _FakeOpener(
                _FakeResponse([b"data"], "http://example.test/final.zip")
            )
            with mock.patch.object(
                sonar_scanner, "_download_opener", return_value=insecure_final
            ):
                with self.assertRaisesRegex(
                    sonar_scanner.ScannerToolError, "non-HTTPS"
                ):
                    sonar_scanner._download_once(
                        "https://example.test/a.zip", destination
                    )

    def test_downloader_redirect_transport_and_tls_floor(self):
        handler = sonar_scanner._HttpsOnlyRedirectHandler()
        request = urllib.request.Request("https://example.test/a.zip")
        redirected = handler.redirect_request(
            request,
            io.BytesIO(),
            302,
            "Found",
            {"location": "https://mirror.example.test/a.zip"},
            "https://mirror.example.test/a.zip",
        )
        self.assertEqual(redirected.full_url, "https://mirror.example.test/a.zip")
        with self.assertRaisesRegex(sonar_scanner.ScannerToolError, "non-HTTPS"):
            handler.redirect_request(
                request,
                io.BytesIO(),
                302,
                "Found",
                {"location": "http://mirror.example.test/a.zip"},
                "http://mirror.example.test/a.zip",
            )
        context = mock.MagicMock()
        with mock.patch.object(
            sonar_scanner.ssl, "create_default_context", return_value=context
        ):
            self.assertIs(sonar_scanner._scanner_tls_context(), context)
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_default_downloader_retries_only_transient_network_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "scanner.zip"
            calls = {"count": 0}

            def flaky_download(url: str, dest: Path) -> None:
                calls["count"] += 1
                if calls["count"] == 1:
                    raise OSError("temporary network failure")
                dest.write_bytes(b"ok")

            with mock.patch.object(
                sonar_scanner, "_download_once", side_effect=flaky_download
            ), mock.patch.object(sonar_scanner.time, "sleep") as sleep:
                sonar_scanner._default_downloader(
                    "https://example.test/a.zip", destination
                )
            self.assertEqual(calls["count"], 2)
            sleep.assert_called_once_with(1)
            with mock.patch.object(
                sonar_scanner,
                "_download_once",
                side_effect=sonar_scanner.ScannerToolError("insecure"),
            ):
                with self.assertRaisesRegex(
                    sonar_scanner.ScannerToolError, "insecure"
                ):
                    sonar_scanner._default_downloader(
                        "http://example.test/a.zip", destination
                    )

    def test_cli_sonar_tool_install_subcommand_writes_runner_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            executable = root / "sonar-scanner"
            executable.write_text(
                "#!/bin/sh\necho 'SonarScanner CLI 8.5.0.16571'\n", encoding="utf-8"
            )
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
