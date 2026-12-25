from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BACKENDS = ROOT / "backends"


def _load_toml(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


class PythonBackendWorkspaceTests(unittest.TestCase):
    def test_locked_uv_workspace_pins_python_311_and_all_members(self):
        lock = (BACKENDS / "uv.lock").read_text(encoding="utf-8")
        self.assertIn('requires-python = "==3.11.*"', lock)
        for package in ("memorywell-backends", "memorywell-core", "memorywell-bff", "memorywell-workers"):
            self.assertIn(f'name = "{package}"', lock)
        for tool in ('name = "pytest"', 'name = "pytest-cov"', 'name = "ruff"', 'name = "complexipy"', 'name = "pyright"'):
            self.assertIn(tool, lock)
        root = _load_toml(BACKENDS / "pyproject.toml")
        self.assertEqual(root["tool"]["uv"]["workspace"]["members"], ["core", "bff", "workers"])
        self.assertEqual((ROOT / ".github" / "toolchains" / "uv-version").read_text().strip(), "0.13.0")
        self.assertEqual((ROOT / ".github" / "toolchains" / "python-version").read_text().strip(), "3.11")

    def test_hosts_depend_on_shared_core_workspace_package(self):
        for name in ("bff", "workers"):
            project = _load_toml(BACKENDS / name / "pyproject.toml")
            self.assertIn("memorywell-core", project["project"]["dependencies"])
            self.assertEqual(
                project["tool"]["uv"]["sources"]["memorywell-core"],
                {"workspace": True},
                name,
            )
            self.assertIn("azure-functions", " ".join(project["project"]["dependencies"]))
        core = _load_toml(BACKENDS / "core" / "pyproject.toml")
        deps = " ".join(core["project"]["dependencies"])
        for expected in ("azure-identity", "azure-cosmos", "azure-eventgrid", "psycopg", "opentelemetry"):
            self.assertIn(expected, deps)

    def test_quality_tooling_configuration_and_toolchain_action(self):
        ruff = _load_toml(BACKENDS / "ruff.toml")
        self.assertEqual(ruff["target-version"], "py311")
        self.assertEqual(ruff["lint"]["mccabe"]["max-complexity"], 10)
        self.assertEqual(ruff["lint"]["pylint"]["max-statements"], 40)
        pyright = json.loads((BACKENDS / "pyrightconfig.json").read_text(encoding="utf-8"))
        self.assertEqual(pyright["typeCheckingMode"], "strict")
        self.assertEqual(pyright["pythonVersion"], "3.11")
        action = (
            ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("python-backend:", action)
        self.assertIn('uv==${EXPECTED_UV}', action)
        self.assertIn("uv sync --frozen --all-packages --all-groups", action)
        self.assertIn("backends/uv.lock", action)

    def test_docs_record_adr_inventory_and_parity_manifest(self):
        adr = (ROOT / "docs" / "adr" / "0007-python-backend-migration.md").read_text(encoding="utf-8")
        self.assertIn("Python 3.11", adr)
        self.assertIn("uv", adr)
        self.assertIn("SonarScanner CLI", adr)
        inventory = (ROOT / "docs" / "PYTHON_MIGRATION.md").read_text(encoding="utf-8")
        self.assertIn("Test parity manifest", inventory)
        self.assertIn("backends/core/tests", inventory)
        self.assertIn("Historical #420 timing baseline", inventory)


if __name__ == "__main__":
    unittest.main()
