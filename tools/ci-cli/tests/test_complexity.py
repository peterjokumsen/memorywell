from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memwell_ci import complexity, python_tools

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tools" / "ci-cli" / "tests" / "fixtures" / "complexity"
POLICY = ROOT / "tools" / "ci-cli" / "complexity.toml"
RUFF_VERSION = ROOT / ".github" / "toolchains" / "ruff-version"
COMPLEXIPY_VERSION = ROOT / ".github" / "toolchains" / "complexipy-version"

FAKE_RUFF = """#!/bin/sh
if [ "$1" = "--version" ]; then
  echo "ruff 1.0.0"
  exit 0
fi
printf '%s' "$FAKE_RUFF_JSON"
exit 1
"""
FAKE_COMPLEXIPY = """#!/bin/sh
if [ "$1" = "--version" ]; then
  echo "complexipy 1.0.0"
  exit 0
fi
output=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--output" ]; then
    shift
    output="$1"
  fi
  shift
done
printf '%s' "$FAKE_COMPLEXIPY_JSON" > "$output"
exit 0
"""


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _write_common(root: Path, ruff_version: str = "1.0.0", cpx_version: str = "1.0.0") -> None:
    toolchains = root / ".github" / "toolchains"
    toolchains.mkdir(parents=True, exist_ok=True)
    (toolchains / "ruff-version").write_text(f"{ruff_version}\n", encoding="utf-8")
    (toolchains / "complexipy-version").write_text(f"{cpx_version}\n", encoding="utf-8")
    policy_path = root / "tools" / "ci-cli" / "complexity.toml"
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    (root / "tools" / "ci-cli" / "tests").mkdir(parents=True, exist_ok=True)
    policy_path.write_text(POLICY.read_text(encoding="utf-8"), encoding="utf-8")


def _copy_fixture(root: Path, fixture_name: str) -> Path:
    dest = root / "tools" / "ci-cli" / "memwell_ci" / "fixture.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURES / fixture_name, dest)
    return dest


def _install_fake_tools(root: Path) -> None:
    bin_dir = python_tools.local_venv_dir(root) / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    _write_executable(bin_dir / "ruff", FAKE_RUFF)
    _write_executable(bin_dir / "complexipy", FAKE_COMPLEXIPY)


def _def_line(path: Path, name: str) -> int:
    for line_number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if text.startswith(f"def {name}"):
            return line_number
    raise AssertionError(f"missing def {name} in {path}")


def _fake_fixture_root(root: Path, fixture_name: str) -> tuple[Path, int]:
    _write_common(root)
    dest = _copy_fixture(root, fixture_name)
    _install_fake_tools(root)
    return dest, _def_line(dest, "route_capture")


def _real_root(root: Path, fixture_name: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _write_common(root)
    shutil.copyfile(RUFF_VERSION, root / ".github" / "toolchains" / "ruff-version")
    shutil.copyfile(COMPLEXIPY_VERSION, root / ".github" / "toolchains" / "complexipy-version")
    dest = _copy_fixture(root, fixture_name)
    bin_dir = python_tools.local_venv_dir(root) / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for tool in ("ruff", "complexipy"):
        (bin_dir / tool).symlink_to(python_tools.resolve_tool(ROOT, tool))
    return root


def _run_check(root: Path) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = complexity.run_lint(root)
    return code, stdout.getvalue(), stderr.getvalue()


class ComplexityPolicyTests(unittest.TestCase):
    def test_workspace_policy_lock_and_nx_wiring(self):
        policy = complexity.load_policy(ROOT)
        self.assertEqual(
            policy.paths, ("tools/ci-cli/memwell_ci", "tools/ci-cli/tests")
        )
        self.assertEqual(
            (
                policy.advisory_cognitive,
                policy.advisory_statements,
                policy.blocking_cognitive,
                policy.blocking_cyclomatic,
                policy.blocking_branches,
                policy.blocking_statements,
            ),
            (8, 30, 15, 10, 10, 40),
        )
        self.assertEqual(RUFF_VERSION.read_text().strip(), "0.12.3")
        self.assertEqual(COMPLEXIPY_VERSION.read_text().strip(), "9.0.0")
        requirements_in = (ROOT / "tools" / "ci-cli" / "requirements-dev.in").read_text()
        requirements = (ROOT / "tools" / "ci-cli" / "requirements-dev.txt").read_text()
        for expected in ("ruff==0.12.3", "complexipy==9.0.0"):
            self.assertIn(expected, requirements_in)
            self.assertIn(expected, requirements)
        self.assertIn("--hash=sha256:", requirements)
        project = json.loads(
            (ROOT / "tools" / "ci-cli" / "project.json").read_text(encoding="utf-8")
        )
        self.assertIn("memwell_ci.complexity lint", project["targets"]["lint"]["options"]["command"])
        self.assertIn(
            "tsconfig.graph-evaluator.json", project["targets"]["lint"]["options"]["command"]
        )
        setup = project["targets"]["setup-tools"]
        self.assertFalse(setup["cache"])
        self.assertIn("memwell_ci.python_tools install", setup["options"]["command"])

    def test_policy_validation_reports_actionable_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            invalid = root / "complexity.toml"
            invalid.write_text("[", encoding="utf-8")
            with self.assertRaisesRegex(complexity.ToolingError, "Could not read complexity policy"):
                complexity.load_policy(root, invalid)
            invalid.write_text("[scope]\npaths = []\n", encoding="utf-8")
            with self.assertRaisesRegex(complexity.ToolingError, "scope\\].paths"):
                complexity.load_policy(root, invalid)

    def test_syntax_check_skips_venv_and_reports_invalid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "tools" / "ci-cli" / "memwell_ci" / "good.py"
            good.parent.mkdir(parents=True)
            good.write_text("value = 1\n", encoding="utf-8")
            venv_bad = root / "tools" / "ci-cli" / ".venv" / "bad.py"
            venv_bad.parent.mkdir(parents=True)
            venv_bad.write_text("def broken(:\n", encoding="utf-8")
            self.assertEqual(complexity.validate_syntax(root), 1)
            bad = root / "tools" / "ci-cli" / "memwell_ci" / "bad.py"
            bad.write_text("def broken(:\n", encoding="utf-8")
            with self.assertRaisesRegex(
                complexity.ToolingError,
                r"syntax check failed at tools/ci-cli/memwell_ci/bad\.py:1",
            ):
                complexity.validate_syntax(root)


class ToolDiscoveryTests(unittest.TestCase):
    def test_missing_tool_fails_closed_with_install_guidance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_common(root)
            with mock.patch.object(python_tools.shutil, "which", return_value=None):
                with self.assertRaisesRegex(
                    python_tools.ToolingError,
                    r"Missing required tool 'ruff' \(pinned 1\.0\.0\).*setup-tools.*PYTHON_QUALITY",
                ):
                    python_tools.verify_tool(root, "ruff")

    def test_version_mismatch_fails_closed_and_matching_version_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_common(root, ruff_version="2.0.0")
            _install_fake_tools(root)
            with self.assertRaisesRegex(
                python_tools.ToolingError,
                r"does not match pinned 2\.0\.0.*ruff 1\.0\.0.*setup-tools",
            ):
                python_tools.verify_tool(root, "ruff")
            (root / ".github" / "toolchains" / "ruff-version").write_text(
                "1.0.0\n", encoding="utf-8"
            )
            resolved = python_tools.verify_tool(root, "ruff")
            self.assertTrue(resolved.endswith("ruff"))

    def test_bad_tool_outputs_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_common(root)
            _copy_fixture(root, "simple.py.fixture")
            _install_fake_tools(root)
            with mock.patch.dict(os.environ, {"FAKE_RUFF_JSON": "not-json"}):
                with self.assertRaisesRegex(complexity.ToolingError, "ruff returned invalid JSON"):
                    complexity.run_lint(root)
            with mock.patch.dict(
                os.environ,
                {"FAKE_RUFF_JSON": "[]", "FAKE_COMPLEXIPY_JSON": ""},
            ):
                with self.assertRaisesRegex(
                    complexity.ToolingError, "complexipy did not produce valid JSON"
                ):
                    complexity.run_lint(root)


class ComplexityCheckerFixtureTests(unittest.TestCase):
    def test_overloaded_fixture_fails_with_actionable_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest, line = _fake_fixture_root(root, "overloaded.py.fixture")
            ruff = [
                {
                    "code": "C901",
                    "filename": str(dest),
                    "location": {"row": line},
                    "message": "`route_capture` is too complex (19 > 10)",
                },
                {
                    "code": "PLR0915",
                    "filename": str(dest),
                    "location": {"row": line},
                    "message": "Too many statements (54 > 30)",
                },
            ]
            complexipy = [
                {
                    "path": str(dest),
                    "function_name": "route_capture",
                    "line_start": line,
                    "complexity": 39,
                }
            ]
            env = {
                "FAKE_RUFF_JSON": json.dumps(ruff),
                "FAKE_COMPLEXIPY_JSON": json.dumps(complexipy),
            }
            with mock.patch.dict(os.environ, env):
                code, stdout, stderr = _run_check(root)
            self.assertEqual(code, 1)
            prefix = f"tools/ci-cli/memwell_ci/fixture.py:{line} route_capture"
            for expected in (
                f"BLOCKING {prefix} cognitive actual=39 limit=15",
                f"BLOCKING {prefix} cyclomatic actual=19 limit=10",
                f"BLOCKING {prefix} statements actual=54 limit=40",
                "3 blocking, 0 advisory",
            ):
                self.assertIn(expected, stdout)
            self.assertIn("docs/PYTHON_QUALITY.md", stderr)

    def test_simple_fixture_passes_and_advisory_warns_without_failing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest, line = _fake_fixture_root(root, "simple.py.fixture")
            with mock.patch.dict(
                os.environ, {"FAKE_RUFF_JSON": "[]", "FAKE_COMPLEXIPY_JSON": "[]"}
            ):
                code, stdout, _stderr = _run_check(root)
            self.assertEqual(code, 0)
            self.assertIn("0 blocking, 0 advisory", stdout)

            ruff = [
                {
                    "code": "PLR0915",
                    "filename": str(dest),
                    "location": {"row": line},
                    "message": "Too many statements (33 > 30)",
                }
            ]
            complexipy = [
                {
                    "path": str(dest),
                    "function_name": "route_capture",
                    "line_start": line,
                    "complexity": 9,
                }
            ]
            env = {
                "FAKE_RUFF_JSON": json.dumps(ruff),
                "FAKE_COMPLEXIPY_JSON": json.dumps(complexipy),
            }
            with mock.patch.dict(os.environ, env):
                code, stdout, _stderr = _run_check(root)
            self.assertEqual(code, 0)
            self.assertIn("ADVISORY tools/ci-cli/memwell_ci/fixture.py", stdout)
            self.assertIn("statements actual=33 limit=30", stdout)
            self.assertIn("cognitive actual=9 limit=8", stdout)
            self.assertIn("0 blocking, 2 advisory", stdout)

    def test_real_pinned_tools_fail_overloaded_and_pass_simple(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _real_root(Path(tmp) / "overloaded", "overloaded.py.fixture")
            code, stdout, stderr = _run_check(root)
            self.assertEqual(code, 1)
            self.assertIn("BLOCKING tools/ci-cli/memwell_ci/fixture.py:", stdout)
            self.assertIn("route_capture", stdout)
            self.assertRegex(stdout, r"cognitive actual=\d+ limit=15")
            self.assertRegex(stdout, r"cyclomatic actual=\d+ limit=10")
            self.assertRegex(stdout, r"statements actual=\d+ limit=40")
            self.assertIn("docs/PYTHON_QUALITY.md", stderr)
        with tempfile.TemporaryDirectory() as tmp:
            root = _real_root(Path(tmp) / "simple", "simple.py.fixture")
            code, stdout, _stderr = _run_check(root)
            self.assertEqual(code, 0)
            self.assertIn("0 blocking, 0 advisory", stdout)

    def test_representative_constructs_fixture_meets_blocking_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _real_root(Path(tmp) / "constructs", "constructs.py.fixture")
            code, stdout, _stderr = _run_check(root)
            self.assertEqual(code, 0)
            self.assertIn("0 blocking,", stdout)


if __name__ == "__main__":
    unittest.main()
