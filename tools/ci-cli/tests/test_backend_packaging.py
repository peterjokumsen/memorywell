from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from memwell_ci import backend_packaging

ROOT = Path(__file__).resolve().parents[3]


class BackendPackagingTests(unittest.TestCase):
    def test_committed_requirements_match_lock_closure_and_are_pinned(self):
        for host in ("bff", "workers"):
            path = ROOT / "backends" / host / "requirements.txt"
            parsed = backend_packaging.parse_requirements(path)
            expected = backend_packaging.dependency_closure(
                backend_packaging.load_lock(ROOT), host
            )
            self.assertEqual(set(parsed), set(expected))
            self.assertEqual(
                {name: version for name, (version, _) in parsed.items()},
                expected,
            )
            self.assertIn("azure-functions", parsed)
            self.assertIn("azure-cosmos", parsed)
            self.assertIn("memorywell-core", backend_packaging.WORKSPACE_PACKAGES)
            text = path.read_text(encoding="utf-8")
            for forbidden in ("-e ", " @ ", "://", "memorywell-core", "tests/"):
                self.assertNotIn(forbidden, text)
        self.assertEqual(backend_packaging.validate_host_runtime(ROOT), [])

    def test_requirements_exports_match_uv_when_available(self):
        uv = shutil.which("uv")
        if uv is None:
            self.skipTest("uv not installed")
        for host, package in backend_packaging.HOSTS.items():
            completed = subprocess.run(
                [
                    uv,
                    "export",
                    "--frozen",
                    "--package",
                    package,
                    "--no-dev",
                    "--no-hashes",
                    "--no-emit-workspace",
                    "--no-emit-project",
                    "--no-header",
                    "--no-annotate",
                    "--format",
                    "requirements-txt",
                ],
                cwd=ROOT / "backends",
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            exported = sorted(
                line.strip()
                for line in completed.stdout.splitlines()
                if line.strip() and not line.strip().startswith("#")
            )
            committed = (
                (ROOT / "backends" / host / "requirements.txt")
                .read_text(encoding="utf-8")
                .splitlines()
            )
            self.assertEqual(committed, exported, host)

    def test_invalid_requirement_shapes_and_runtime_drift_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in (
                "backends/bff",
                "backends/workers",
                "backends/core",
                "backends/uv.lock",
                ".github/toolchains/python-version",
            ):
                source = ROOT / relative
                target = root / relative
                if source.is_dir():
                    shutil.copytree(
                        source,
                        target,
                        ignore=shutil.ignore_patterns(
                            "__pycache__", ".*", "dist", "build"
                        ),
                    )
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
            (root / "backends" / "bff" / "requirements.txt").write_text(
                "azure-functions>=1\n-e ../core\n", encoding="utf-8"
            )
            problems = backend_packaging.validate_host_runtime(root)
            self.assertTrue(
                any(
                    "Non-pinned requirement line" in item
                    or "exact-pinned" in item
                    for item in problems
                ),
                problems,
            )
            (root / ".github" / "toolchains" / "python-version").write_text(
                "3.12\n", encoding="utf-8"
            )
            self.assertTrue(
                any(
                    "python-version must be 3.11" in item
                    for item in backend_packaging.validate_host_runtime(root)
                )
            )


if __name__ == "__main__":
    unittest.main()
