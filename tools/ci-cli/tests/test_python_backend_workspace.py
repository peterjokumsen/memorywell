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
        for package in ("memorywell-backends", "memorywell-core", "memorywell-bff"):
            self.assertIn(f'name = "{package}"', lock)
        for tool in ('name = "pytest"', 'name = "pytest-cov"', 'name = "ruff"', 'name = "complexipy"', 'name = "pyright"'):
            self.assertIn(tool, lock)
        root = _load_toml(BACKENDS / "pyproject.toml")
        self.assertEqual(root["tool"]["uv"]["workspace"]["members"], ["core", "bff"])
        self.assertEqual((ROOT / ".github" / "toolchains" / "uv-version").read_text().strip(), "0.13.0")
        self.assertEqual((ROOT / ".github" / "toolchains" / "python-version").read_text().strip(), "3.11")

    def test_hosts_depend_on_shared_core_workspace_package(self):
        for name in ("bff",):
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
        for expected in ("azure-identity", "azure-cosmos", "azure-storage-blob", "opentelemetry", "PyJWT"):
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


    def test_retired_backend_files_removed_and_sonar_imports_python_coverage(self):
        for relative in (
            "MemoryWell.slnx",
            "Directory.Build.props",
            "global.json",
            ".config/dotnet-tools.json",
            ".csharpierrc.json",
            ".csharpierignore",
            ".github/toolchains/dotnet-version",
            "backends/workspace/project.json",
            "backends/bff/MemoryWell.Bff.csproj",
            "backends/core/MemoryWell.Core.csproj",
            "backends/workers/MemoryWell.Workers.csproj",
        ):
            self.assertFalse((ROOT / relative).exists(), relative)
        for child in BACKENDS.rglob("*"):
            if ".venv" in child.parts or "__pycache__" in child.parts:
                continue
            if child.suffix in {".cs", ".csproj", ".slnx"}:
                self.fail(f"retired backend file remains: {child}")
        package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        dev_dependencies = package.get("devDependencies", {})
        self.assertNotIn("@nx/" + "dotnet", dev_dependencies)
        properties = (ROOT / "sonar-project.properties").read_text(encoding="utf-8")
        self.assertNotIn("sonar.cs.", properties)
        self.assertIn(
            "sonar.python.coverage.reportPaths=coverage/backends/core/coverage.xml,"
            "coverage/backends/bff/coverage.xml,"
            "coverage/tools/ci-cli/coverage.xml",
            properties,
        )
        config = json.loads(
            (ROOT / "sonar-local.json").read_text(encoding="utf-8")
        )
        expected_lcov = {
            report["path"]
            for command in config["coverage"]["commands"]
            for report in command["reports"]
            if report["format"] == "lcov"
        }
        lcov_line = next(
            line
            for line in properties.splitlines()
            if line.startswith("sonar.javascript.lcov.reportPaths=")
        )
        declared_lcov = set(lcov_line.split("=", 1)[1].split(","))
        self.assertEqual(declared_lcov, expected_lcov)
        self.assertNotIn("coverage/**/lcov.info", declared_lcov)
        self.assertFalse(
            any("backends/workers" in path for path in declared_lcov)
        )
        self.assertIn(
            "sonar.go.coverage.reportPaths=coverage/tools/memwell-cli/coverage.out",
            properties,
        )
        self.assertIn("sonar.python.version=3.11", properties)
        self.assertEqual(
            (ROOT / ".github" / "toolchains" / "sonarscanner-version")
            .read_text(encoding="utf-8")
            .strip(),
            "8.5.0.16571",
        )
        self.assertRegex(
            (ROOT / ".github" / "toolchains" / "sonarscanner-sha256")
            .read_text(encoding="utf-8")
            .strip(),
            r"^[0-9a-f]{64}$",
        )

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
