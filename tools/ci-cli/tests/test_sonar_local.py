from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memwell_ci import cli, sonar_local

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sonar-local"
RELEASED = FIXTURES / "released"
CONTRACT = RELEASED / "contracts" / "sonar-local" / "v1"
EVALUATOR = RELEASED / "agent-skills" / "sonar-scan" / "v1.0.1" / "sonar_result.py.txt"
PYTHONPATH = str(ROOT / "tools" / "ci-cli")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _script(body: str) -> bytes:
    return ("#!/bin/sh\n" + body).encode("utf-8")


def _write_archive(path: Path, members: list[tuple[str, bytes, str]]) -> None:
    with tarfile.open(path, "w:gz") as bundle:
        for name, content, kind in members:
            info = tarfile.TarInfo(name)
            info.mode = 0o755
            if kind == "file":
                info.size = len(content)
                bundle.addfile(info, io.BytesIO(content))
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = content.decode("utf-8")
                bundle.addfile(info)
            else:
                info.type = tarfile.DIRTYPE
                bundle.addfile(info)


class FakeRelease:
    def __init__(self, root: Path, binary: bytes | None = None) -> None:
        self.root = root
        archive = root / "sonar-local-v0.8.0-test.tar.gz"
        payload = binary or _script(
            'if [ "$1" = "--version" ]; then echo "sonar-local v0.8.0"; fi\n'
        )
        _write_archive(archive, [("sonar-local", payload, "file")])
        self.archive = archive
        self.asset = sonar_local.ReleaseAsset(
            platform="test-platform",
            archive_name=archive.name,
            archive_sha256=_sha256(archive),
            binary_name="sonar-local",
            binary_sha256=hashlib.sha256(payload).hexdigest(),
        )
        self.downloads = 0

    def downloader(self, url: str, destination: Path) -> None:
        self.downloads += 1
        destination.write_bytes(self.archive.read_bytes())


class ReleasePinTests(unittest.TestCase):
    def test_pinned_release_assets_and_contract_evidence_are_exact(self):
        self.assertEqual(sonar_local.RELEASE_TAG, "v0.8.0")
        self.assertEqual(sonar_local.BINARY_VERSION_OUTPUT, "sonar-local v0.8.0")
        self.assertEqual(
            set(sonar_local.RELEASE_ASSETS),
            {"linux-amd64", "linux-arm64", "darwin-amd64", "darwin-arm64", "windows-amd64"},
        )
        for platform, asset in sonar_local.RELEASE_ASSETS.items():
            self.assertEqual(asset.platform, platform)
            self.assertEqual(
                asset.archive_name, f"sonar-local-v0.8.0-{platform}.tar.gz"
            )
            self.assertRegex(asset.archive_sha256, r"^[0-9a-f]{64}$")
            self.assertRegex(asset.binary_sha256, r"^[0-9a-f]{64}$")
            self.assertEqual(
                sonar_local.release_url(asset),
                "https://github.com/peterjokumsen/ci-reporting/releases/download/"
                f"v0.8.0/sonar-local-v0.8.0-{platform}.tar.gz",
            )
        provenance = json.loads((CONTRACT / "PROVENANCE.json").read_text(encoding="utf-8"))
        self.assertEqual(provenance["repository"], "peterjokumsen/ci-reporting")
        self.assertEqual(provenance["release"], sonar_local.RELEASE_TAG)
        self.assertEqual(provenance["tag"], sonar_local.RELEASE_TAG)
        self.assertEqual(
            provenance["tagCommit"], "2f0dea4256d90eae568156a9394dca05413c173a"
        )
        self.assertEqual(_sha256(CONTRACT / "SHA256SUMS"), provenance["sha256sumsSha256"])
        self.assertEqual(_sha256(CONTRACT / "result.schema.json"), provenance["schemaSha256"])
        evaluator = json.loads((EVALUATOR.parent / "PROVENANCE.json").read_text(encoding="utf-8"))
        self.assertEqual(_sha256(EVALUATOR), evaluator["sha256"])
        self.assertEqual(evaluator["release"], "sonar-scan/v1.0.1")

    def test_released_contract_sha256sums_manifest_verifies(self):
        manifest = (CONTRACT / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        self.assertGreater(len(manifest), 10)
        for line in manifest:
            digest, relative = line.split("  ", 1)
            self.assertEqual(_sha256(CONTRACT / relative), digest, relative)


class EvaluatorConformanceTests(unittest.TestCase):
    def _evaluate(self, relative: str, **expected: str) -> tuple[int, dict]:
        args = [
            sys.executable,
            str(EVALUATOR),
            "--repo-root",
            str(ROOT),
            "--result",
            relative,
        ]
        for key, value in expected.items():
            args.extend([f"--expected-{key.replace('_', '-')}", value])
        completed = subprocess.run(
            args, capture_output=True, text=True, check=False
        )
        return completed.returncode, json.loads(completed.stdout)

    def _expected(self) -> dict[str, str]:
        return {
            "commit": "a" * 40,
            "branch": "feat/152-sonar-local",
            "baseline_branch": "main",
            "baseline_commit": "b" * 40,
            "project": "example_project",
            "organization": "example-org",
            "host": "https://sonarcloud.io",
            "target": "local-aaaaaaaaaaaa-0123456789abcdef",
        }

    def _fixture_rel(self, path: Path) -> str:
        return path.relative_to(ROOT).as_posix()

    def test_released_examples_validate_with_exact_provenance(self):
        expected_cases = (
            ("example-preflight.json", 0, "preflight-ready", 0),
            ("example-preflight-python.json", 0, "preflight-ready", 0),
            ("example-preflight-typescript.json", 0, "preflight-ready", 0),
            ("example-preflight-mixed.json", 0, "preflight-ready", 0),
            ("example-submit-findings.json", 5, "findings", 5),
            ("example-failure.json", 3, "incomplete-coverage", 3),
        )
        for name, runner_exit, classification, expected_exit in expected_cases:
            with self.subTest(name=name):
                relative = self._fixture_rel(CONTRACT / name)
                args = [
                    sys.executable,
                    str(EVALUATOR),
                    "--repo-root",
                    str(ROOT),
                    "--result",
                    relative,
                    "--runner-exit-code",
                    str(runner_exit),
                ]
                for key, value in self._expected().items():
                    args.extend([f"--expected-{key.replace('_', '-')}", value])
                completed = subprocess.run(
                    args, capture_output=True, text=True, check=False
                )
                report = json.loads(completed.stdout)
                self.assertEqual(completed.returncode, expected_exit)
                self.assertEqual(report["classification"], classification)
                self.assertEqual(report["runnerExitCodeMatches"], True)

    def test_released_invalid_fixtures_are_rejected(self):
        invalid = sorted((CONTRACT / "fixtures").glob("invalid-*.json"))
        self.assertGreater(len(invalid), 5)
        for path in invalid:
            with self.subTest(name=path.name):
                code, report = self._evaluate(
                    self._fixture_rel(path), **self._expected()
                )
                self.assertEqual(code, 1)
                self.assertEqual(report["classification"], "invalid")

    def test_scenario_fixtures_classify_schema_and_safety_cases(self):
        cases = (
            ("preflight-multiple-same-language.json", 0, "preflight-ready"),
            ("duplicate-report-path.json", 1, "invalid"),
            ("duplicate-finding.json", 1, "invalid"),
            ("malformed-enum.json", 1, "invalid"),
            ("incomplete-coverage.json", 3, "incomplete-coverage"),
            ("blocked-dirty-candidate.json", 2, "blocked"),
            ("unavailable-racing-analysis.json", 3, "unavailable"),
        )
        for name, expected_exit, classification in cases:
            with self.subTest(name=name):
                code, report = self._evaluate(
                    self._fixture_rel(FIXTURES / "scenarios" / name),
                    **self._expected(),
                )
                self.assertEqual(code, expected_exit)
                self.assertEqual(report["classification"], classification)


class WrapperTests(unittest.TestCase):
    def test_platform_mapping_supports_pinned_assets(self):
        for platform_name, machine, expected in (
            ("linux", "x86_64", "linux-amd64"),
            ("linux", "aarch64", "linux-arm64"),
            ("darwin", "x86_64", "darwin-amd64"),
            ("darwin", "arm64", "darwin-arm64"),
            ("win32", "AMD64", "windows-amd64"),
        ):
            with self.subTest(platform=platform_name, machine=machine):
                with mock.patch.object(sys, "platform", platform_name), mock.patch.object(
                    sonar_local.platform_module, "machine", return_value=machine
                ):
                    self.assertEqual(sonar_local.current_platform(), expected)
        with mock.patch.object(sys, "platform", "plan9"), mock.patch.object(
            sonar_local.platform_module, "machine", return_value="x86_64"
        ):
            with self.assertRaises(sonar_local.SonarLocalWrapperError):
                sonar_local.current_platform()

    def test_ensure_binary_installs_verifies_and_reuses_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeRelease(Path(tmp))
            cache = Path(tmp) / "cache"
            binary = sonar_local.ensure_binary(
                asset=fake.asset, cache_root=cache, downloader=fake.downloader
            )
            self.assertTrue(binary.is_file())
            self.assertEqual(fake.downloads, 1)
            self.assertTrue(binary.stat().st_mode & stat.S_IXUSR)
            again = sonar_local.ensure_binary(
                asset=fake.asset, cache_root=cache, downloader=fake.downloader
            )
            self.assertEqual(again, binary)
            self.assertEqual(fake.downloads, 1)

    def test_ensure_binary_rejects_wrong_archive_binary_and_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeRelease(Path(tmp))
            wrong_archive = sonar_local.ReleaseAsset(
                **{**fake.asset.__dict__, "archive_sha256": "0" * 64}
            )
            with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "archive checksum"):
                sonar_local.ensure_binary(
                    asset=wrong_archive,
                    cache_root=Path(tmp) / "cache-a",
                    downloader=fake.downloader,
                )
            wrong_binary = sonar_local.ReleaseAsset(
                **{**fake.asset.__dict__, "binary_sha256": "0" * 64}
            )
            with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "binary checksum"):
                sonar_local.ensure_binary(
                    asset=wrong_binary,
                    cache_root=Path(tmp) / "cache-b",
                    downloader=fake.downloader,
                )
            old_root = Path(tmp) / "old"
            old_root.mkdir()
            old = FakeRelease(
                old_root,
                binary=_script('echo "sonar-local v0.6.0"\n'),
            )
            with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "version mismatch"):
                sonar_local.ensure_binary(
                    asset=old.asset,
                    cache_root=Path(tmp) / "cache-c",
                    downloader=old.downloader,
                )

    def test_ensure_binary_rejects_unsafe_archives_and_bad_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, members in enumerate(
                (
                    [("../evil", b"x", "file")],
                    [("sonar-local", b"target", "symlink")],
                    [
                        ("sonar-local", _script("exit 0\n"), "file"),
                        ("extra", b"x", "file"),
                    ],
                )
            ):
                archive = root / f"bad-{index}.tar.gz"
                _write_archive(archive, members)
                asset = sonar_local.ReleaseAsset(
                    platform=f"bad-{index}",
                    archive_name=archive.name,
                    archive_sha256=_sha256(archive),
                    binary_name="sonar-local",
                    binary_sha256="a" * 64,
                )
                with self.subTest(members=members):
                    with self.assertRaises(sonar_local.SonarLocalWrapperError):
                        sonar_local.ensure_binary(
                            asset=asset,
                            cache_root=root / "cache",
                            downloader=lambda url, dest, archive=archive: dest.write_bytes(
                                archive.read_bytes()
                            ),
                        )
            with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "Unsupported platform"):
                sonar_local.ensure_binary(
                    platform_key="unsupported", cache_root=root / "cache"
                )

    def test_tampered_cache_binary_is_never_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeRelease(Path(tmp))
            cache = Path(tmp) / "cache"
            binary = sonar_local.ensure_binary(
                asset=fake.asset, cache_root=cache, downloader=fake.downloader
            )
            marker = Path(tmp) / "executed"
            binary.write_bytes(
                _script(f'touch "{marker}"\necho "sonar-local v0.8.0"\n')
            )
            binary.chmod(0o755)
            with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "checksum mismatch"):
                sonar_local.ensure_binary(
                    asset=fake.asset, cache_root=cache, downloader=fake.downloader
                )
            self.assertFalse(marker.exists())

    def test_wrapper_preserves_arguments_stdout_stderr_and_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "fake-binary"
            script.write_bytes(
                _script(
                    "printf 'OUT'; for arg in \"$@\"; do printf '<%s>' \"$arg\"; done; "
                    "printf '\\n'; printf 'ERR\\n' >&2; exit 4\n"
                )
            )
            script.chmod(0o755)
            code = (
                "import sys\n"
                "from pathlib import Path\n"
                "from memwell_ci import cli, sonar_local\n"
                "sonar_local.ensure_binary = lambda: Path(sys.argv[1])\n"
                "raise SystemExit(cli.main(sys.argv[2:]))\n"
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    code,
                    str(script),
                    "sonar-local",
                    "--submit",
                    "--target",
                    "local-aaaaaaaaaaaa-abc def",
                    "--result",
                    "dist/sonar-local/result.json",
                ],
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "PYTHONPATH": PYTHONPATH},
            )
            self.assertEqual(completed.returncode, 4)
            self.assertEqual(
                completed.stdout,
                "OUT<--submit><--target><local-aaaaaaaaaaaa-abc def>"
                "<--result><dist/sonar-local/result.json>\n",
            )
            self.assertEqual(completed.stderr, "ERR\n")

    def test_wrapper_help_and_install_failure_diagnostics(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = cli.main(["sonar-local", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("pinned ci-reporting sonar-local v0.8.0", stdout.getvalue())
        stderr = io.StringIO()
        with mock.patch.object(
            sonar_local,
            "ensure_binary",
            side_effect=sonar_local.SonarLocalWrapperError("offline blocked"),
        ), contextlib.redirect_stderr(stderr):
            code = cli.main(["sonar-local", "--result", "dist/result.json"])
        self.assertEqual(code, 3)
        self.assertIn("offline blocked", stderr.getvalue())

    def test_install_filesystem_errors_are_wrapped_and_clean_retry_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = FakeRelease(root)
            cache = root / "cache-temp-error"
            with mock.patch.object(
                sonar_local.tempfile,
                "mkdtemp",
                side_effect=PermissionError("cache is unwritable"),
            ):
                with self.assertRaisesRegex(
                    sonar_local.SonarLocalWrapperError, "Could not install"
                ):
                    sonar_local.ensure_binary(
                        asset=fake.asset,
                        cache_root=cache,
                        downloader=fake.downloader,
                    )
            conflict = root / "cache-conflict"
            conflict.mkdir()
            (conflict / "v0.8.0").write_text("not a directory", encoding="utf-8")
            with self.assertRaisesRegex(
                sonar_local.SonarLocalWrapperError, "Could not install"
            ):
                sonar_local.ensure_binary(
                    asset=fake.asset,
                    cache_root=conflict,
                    downloader=fake.downloader,
                )
            retry_cache = root / "cache-retry"
            with mock.patch.object(
                sonar_local.os,
                "replace",
                side_effect=OSError("disk full token=squ_disk_secret"),
            ):
                with self.assertRaisesRegex(
                    sonar_local.SonarLocalWrapperError, "Could not install"
                ):
                    sonar_local.ensure_binary(
                        asset=fake.asset,
                        cache_root=retry_cache,
                        downloader=fake.downloader,
                    )
            binary = sonar_local.ensure_binary(
                asset=fake.asset,
                cache_root=retry_cache,
                downloader=fake.downloader,
            )
            self.assertTrue(binary.is_file())
            self.assertEqual(
                list(binary.parent.parent.glob(".install-*")), []
            )

    def test_unreadable_cached_binary_error_is_wrapped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = FakeRelease(root)
            cache = root / "cache"
            binary = sonar_local.ensure_binary(
                asset=fake.asset, cache_root=cache, downloader=fake.downloader
            )
            with mock.patch.object(
                Path,
                "open",
                side_effect=PermissionError("cached binary is unreadable"),
            ):
                with self.assertRaisesRegex(
                    sonar_local.SonarLocalWrapperError, "Could not read"
                ):
                    sonar_local.ensure_binary(
                        asset=fake.asset,
                        cache_root=cache,
                        downloader=fake.downloader,
                    )
            self.assertTrue(binary.is_file())

    def test_run_cli_bootstrap_failure_is_sanitized_bounded_and_json_free(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        secret = "squ_super-secret-wrapper-token"
        failure = PermissionError(
            f"permission denied token={secret} " + ("x" * 2000)
        )
        with mock.patch.object(
            sonar_local, "ensure_binary", side_effect=failure
        ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = sonar_local.run_cli(["--result", "dist/sonar-local/result.json"])
        self.assertEqual(code, 3)
        self.assertEqual(stdout.getvalue(), "")
        message = stderr.getvalue()
        self.assertTrue(message.startswith("sonar-local: "))
        self.assertNotIn(secret, message)
        self.assertLessEqual(len(message), 520)

    def test_default_cache_root_and_unknown_architecture(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/tmp/cache-x"}):
            self.assertEqual(
                sonar_local._default_cache_root(),
                Path("/tmp/cache-x/memorywell/sonar-local"),
            )
        clean_env = {
            key: value
            for key, value in os.environ.items()
            if key != "XDG_CACHE_HOME"
        }
        with mock.patch.dict(os.environ, clean_env, clear=True), mock.patch.object(
            Path, "home", return_value=Path("/home/test")
        ):
            self.assertEqual(
                sonar_local._default_cache_root(),
                Path("/home/test/.cache/memorywell/sonar-local"),
            )
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(
            sonar_local.platform_module, "machine", return_value="mips"
        ):
            with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "architecture"):
                sonar_local.current_platform()

    def test_archive_extraction_rejects_empty_corrupt_and_unreadable_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / "empty.tar.gz"
            _write_archive(empty, [("sonar-local", b"", "file")])
            asset = sonar_local.ReleaseAsset(
                platform="empty",
                archive_name=empty.name,
                archive_sha256=_sha256(empty),
                binary_name="sonar-local",
                binary_sha256="a" * 64,
            )
            with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "invalid size"):
                sonar_local.ensure_binary(
                    asset=asset,
                    cache_root=root / "cache-empty",
                    downloader=lambda url, dest: dest.write_bytes(empty.read_bytes()),
                )
            broken = root / "broken.tar.gz"
            broken.write_bytes(b"not a tar archive")
            broken_asset = sonar_local.ReleaseAsset(
                platform="broken",
                archive_name=broken.name,
                archive_sha256=_sha256(broken),
                binary_name="sonar-local",
                binary_sha256="a" * 64,
            )
            with self.assertRaisesRegex(
                sonar_local.SonarLocalWrapperError, "Could not safely extract"
            ):
                sonar_local.ensure_binary(
                    asset=broken_asset,
                    cache_root=root / "cache-broken",
                    downloader=lambda url, dest: dest.write_bytes(broken.read_bytes()),
                )
            member = mock.Mock(isfile=lambda: True, size=1)
            member.name = "sonar-local"
            bundle = mock.MagicMock()
            bundle.__enter__.return_value.getmembers.return_value = [member]
            bundle.__enter__.return_value.extractfile.return_value = None
            with mock.patch.object(sonar_local.tarfile, "open", return_value=bundle):
                with self.assertRaisesRegex(
                    sonar_local.SonarLocalWrapperError, "not readable"
                ):
                    sonar_local._extract_release_binary(broken, root, asset)

    def test_download_handles_success_oversize_and_transport_error(self):
        class Response:
            def __init__(self, chunks: list[bytes]) -> None:
                self.chunks = list(chunks)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size: int) -> bytes:
                return self.chunks.pop(0) if self.chunks else b""

        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "archive.tgz"
            with mock.patch.object(
                sonar_local.urllib.request,
                "urlopen",
                return_value=Response([b"abc", b"def"]),
            ):
                sonar_local._download("https://example.test/archive", destination)
            self.assertEqual(destination.read_bytes(), b"abcdef")
            with mock.patch.object(sonar_local, "MAX_ARCHIVE_BYTES", 3), mock.patch.object(
                sonar_local.urllib.request,
                "urlopen",
                return_value=Response([b"abcdef"]),
            ):
                with self.assertRaisesRegex(sonar_local.SonarLocalWrapperError, "exceeds"):
                    sonar_local._download("https://example.test/archive", destination)
            with mock.patch.object(
                sonar_local.urllib.request,
                "urlopen",
                side_effect=OSError("offline"),
            ):
                with self.assertRaisesRegex(
                    sonar_local.SonarLocalWrapperError, "Could not download"
                ):
                    sonar_local._download("https://example.test/archive", destination)

    def test_verify_binary_rejects_links_and_version_exec_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            link = root / "sonar-local"
            link.symlink_to(root / "missing")
            asset = sonar_local.ReleaseAsset(
                platform="test",
                archive_name="test.tar.gz",
                archive_sha256="a" * 64,
                binary_name="sonar-local",
                binary_sha256="a" * 64,
            )
            with self.assertRaisesRegex(
                sonar_local.SonarLocalWrapperError, "missing or not a regular file"
            ):
                sonar_local._verify_binary(link, asset)
            script = root / "script"
            script.write_bytes(_script('echo "sonar-local v0.8.0"\n'))
            script.chmod(0o644)
            script_asset = sonar_local.ReleaseAsset(
                platform="test",
                archive_name="test.tar.gz",
                archive_sha256="a" * 64,
                binary_name="script",
                binary_sha256=_sha256(script),
            )
            with self.assertRaisesRegex(
                sonar_local.SonarLocalWrapperError, "Could not verify"
            ):
                sonar_local._verify_binary(script, script_asset)

    def test_install_rejects_symlinked_cache_and_binary_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = FakeRelease(root)
            cache = root / "cache-link"
            (cache / "v0.8.0").mkdir(parents=True)
            target = root / "real-platform"
            target.mkdir()
            (cache / "v0.8.0" / "test-platform").symlink_to(target)
            with self.assertRaisesRegex(
                sonar_local.SonarLocalWrapperError, "cache directory must not be a symlink"
            ):
                sonar_local.ensure_binary(
                    asset=fake.asset, cache_root=cache, downloader=fake.downloader
                )
            cache2 = root / "cache-race"
            binary_path = (
                cache2 / "v0.8.0" / "test-platform" / "sonar-local"
            )

            def racing_downloader(url: str, destination: Path) -> None:
                fake.downloader(url, destination)
                binary_path.parent.mkdir(parents=True, exist_ok=True)
                binary_path.symlink_to(root / "other")

            with self.assertRaisesRegex(
                sonar_local.SonarLocalWrapperError, "binary path must not be a symlink"
            ):
                sonar_local.ensure_binary(
                    asset=fake.asset,
                    cache_root=cache2,
                    downloader=racing_downloader,
                )

    def test_forward_arguments_and_run_cli_in_process(self):
        completed = type("Completed", (), {"returncode": 4})()
        with mock.patch.object(
            sonar_local.subprocess, "run", return_value=completed
        ) as run:
            self.assertEqual(
                sonar_local.forward_arguments(Path("/bin/fake"), ["--target", "x"]),
                4,
            )
            run.assert_called_once_with(["/bin/fake", "--target", "x"], check=False)
        with mock.patch.object(
            sonar_local.subprocess, "run", side_effect=OSError("missing binary")
        ):
            with self.assertRaisesRegex(
                sonar_local.SonarLocalWrapperError, "Could not execute"
            ):
                sonar_local.forward_arguments(Path("/bin/fake"), [])
        with mock.patch.object(
            sonar_local, "ensure_binary", return_value=Path("/bin/fake")
        ), mock.patch.object(
            sonar_local, "forward_arguments", return_value=5
        ) as forward:
            self.assertEqual(sonar_local.run_cli(["--result", "out.json"]), 5)
            forward.assert_called_once_with(
                Path("/bin/fake"), ["--result", "out.json"]
            )


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _properties(path: Path) -> dict[str, str]:
    properties: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith(("#", "!")):
            key, value = stripped.split("=", 1)
            properties[key.strip()] = value.strip()
    return properties


def _active_coverage_projects() -> dict[str, dict]:
    projects: dict[str, dict] = {}
    for group in ("apps", "libs", "tools", "backends"):
        for manifest in sorted((ROOT / group).glob("*/project.json")):
            payload = _json(manifest)
            if "test:coverage" in payload.get("targets", {}):
                projects[payload["name"]] = payload
    return projects


def _expected_reports(projects: dict[str, dict]) -> dict[str, tuple[str, str]]:
    expected: dict[str, tuple[str, str]] = {}
    for name, payload in projects.items():
        if name == "backends-core":
            expected["coverage/backends/core/coverage.xml"] = ("python", "cobertura")
        elif name == "backends-bff":
            expected["coverage/backends/bff/coverage.xml"] = ("python", "cobertura")
        elif name == "ci-cli":
            expected["coverage/tools/ci-cli/coverage.xml"] = ("python", "cobertura")
            expected["coverage/tools/ci-cli/lcov.info"] = ("typescript", "lcov")
        elif name == "memwell-cli":
            expected["coverage/tools/memwell-cli/coverage.out"] = (
                "go",
                "go-coverprofile",
            )
        else:
            outputs = payload["targets"]["test:coverage"]["outputs"]
            output = next(
                item.replace("{workspaceRoot}/", "") for item in outputs if "coverage/" in item
            )
            expected[f"{output}/lcov.info"] = ("typescript", "lcov")
    return expected


def _command_projects(argv: list[str]) -> set[str]:
    if "run-many" in argv:
        return set(argv[argv.index("-p") + 1].split(","))
    if "run" in argv:
        return {argv[argv.index("run") + 1].split(":", 1)[0]}
    raise AssertionError(f"Unexpected coverage argv: {argv}")


class ConfigParityTests(unittest.TestCase):
    def test_sonar_local_config_matches_current_nx_coverage_inventory(self):
        config = _json(ROOT / "sonar-local.json")
        self.assertEqual(set(config), {"schemaVersion", "hostUrl", "coverage", "local"})
        self.assertEqual(config["schemaVersion"], 1)
        self.assertEqual(config["hostUrl"], "https://sonarcloud.io")
        projects = _active_coverage_projects()
        expected = _expected_reports(projects)
        actual: dict[str, tuple[str, str]] = {}
        project_targets: list[str] = []
        for command in config["coverage"]["commands"]:
            self.assertIn("--skip-nx-cache", command["argv"])
            project_targets.extend(_command_projects(command["argv"]))
            for report in command["reports"]:
                self.assertNotIn(report["path"], actual)
                actual[report["path"]] = (report["language"], report["format"])
        self.assertEqual(actual, expected)
        self.assertEqual(sorted(project_targets), sorted(projects))
        self.assertNotIn("backends-workers", projects)
        self.assertFalse(any("backends/workers" in path for path in actual))

    def test_sonar_properties_match_config_and_project_identity(self):
        config = _json(ROOT / "sonar-local.json")
        properties = _properties(ROOT / "sonar-project.properties")
        self.assertEqual(properties["sonar.projectKey"], "peterjokumsen_memorywell")
        self.assertEqual(properties["sonar.organization"], "peterjokumsen")
        self.assertEqual(properties["sonar.host.url"], "https://sonarcloud.io")
        expected_by_property: dict[str, set[str]] = {
            "sonar.python.coverage.reportPaths": set(),
            "sonar.javascript.lcov.reportPaths": set(),
            "sonar.go.coverage.reportPaths": set(),
        }
        property_for_format = {
            "cobertura": "sonar.python.coverage.reportPaths",
            "lcov": "sonar.javascript.lcov.reportPaths",
            "go-coverprofile": "sonar.go.coverage.reportPaths",
        }
        for command in config["coverage"]["commands"]:
            for report in command["reports"]:
                property_name = property_for_format[report["format"]]
                expected_by_property[property_name].add(report["path"])
        for property_name, expected in expected_by_property.items():
            declared = set(properties[property_name].split(","))
            self.assertEqual(declared, expected, property_name)
            self.assertNotIn("coverage/**/lcov.info", declared)
            self.assertFalse(any("backends/workers" in path for path in declared))

    def test_sonar_local_config_paths_and_commands_are_safe(self):
        config = _json(ROOT / "sonar-local.json")
        self.assertEqual(
            config["local"],
            {
                "targetNamespacePrefix": "local-",
                "defaultResultPath": "dist/sonar-local/result.json",
                "toolCacheDir": ".cache/sonar-scanner",
            },
        )
        command_ids: list[str] = []
        report_paths: set[str] = set()
        allowed = {
            "python": {"cobertura"},
            "typescript": {"lcov"},
            "javascript": {"lcov"},
            "go": {"go-coverprofile"},
        }
        for command in config["coverage"]["commands"]:
            command_ids.append(command["id"])
            self.assertEqual(command["workingDirectory"], ".")
            self.assertTrue(command["argv"])
            self.assertTrue(all(isinstance(arg, str) and arg for arg in command["argv"]))
            self.assertTrue(command["reports"])
            for report in command["reports"]:
                path = report["path"]
                self.assertNotIn(path, report_paths)
                report_paths.add(path)
                self.assertFalse(path.startswith(("/", "~")) or ".." in Path(path).parts)
                self.assertIn(report["format"], allowed[report["language"]])
        self.assertEqual(len(command_ids), len(set(command_ids)))


if __name__ == "__main__":
    unittest.main()
