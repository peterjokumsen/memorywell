from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NX_JSON = ROOT / "nx.json"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def named_inputs(nx: dict, name: str) -> list[str]:
    values: list[str] = []
    for item in nx["namedInputs"].get(name, []):
        if isinstance(item, str) and item in nx["namedInputs"] and item not in {
            "default",
            "production",
        }:
            values.extend(named_inputs(nx, item))
        else:
            values.append(item)
    return values


class NxInputBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.nx = load_json(NX_JSON)

    def test_screenshot_report_inputs_cover_generator_cli_and_report_actions(self):
        project = load_json(ROOT / "apps" / "ci-dashboard" / "project.json")
        self.assertNotIn("implicitDependencies", project)
        for target_name in ("build", "test", "test:coverage"):
            inputs = project["targets"][target_name]["inputs"]
            self.assertIn("ciDashboard", inputs, target_name)
        report_inputs = set(named_inputs(self.nx, "ciDashboard"))
        for expected in [
            "{workspaceRoot}/tools/memwell-cli/internal/screenshotreport/**/*",
            "{workspaceRoot}/tools/memwell-cli/internal/visualdiff/*.go",
            "{workspaceRoot}/tools/memwell-cli/internal/cli/cli.go",
            "{workspaceRoot}/tools/memwell-cli/cmd/memwell/main.go",
            "{workspaceRoot}/tools/memwell-cli/go.mod",
            "{workspaceRoot}/tools/memwell-cli/go.sum",
            "{workspaceRoot}/.github/actions/publish-screenshot-report/action.yml",
            "{workspaceRoot}/.github/actions/write-screenshot-provenance/action.yml",
            "{workspaceRoot}/.github/actions/download-screenshot-baseline/action.yml",
        ]:
            self.assertIn(expected, report_inputs)

    def test_shared_globals_do_not_leak_platform_or_image_inputs(self):
        self.assertNotIn("sharedGlobals", self.nx["namedInputs"])
        joined = json.dumps(self.nx)
        for forbidden in ["WORKSPACE_IMAGE", ".github/docker", "workspace-image", "build-workspace-image"]:
            self.assertNotIn(forbidden, joined)
        self.assertEqual(self.nx["namedInputs"]["default"][0], "{projectRoot}/**/*")
        self.assertNotIn("sharedGlobals", self.nx["namedInputs"]["default"])

    def test_platform_named_inputs_are_narrow_and_versioned(self):
        node = set(named_inputs(self.nx, "nodeShared"))
        dotnet = set(named_inputs(self.nx, "dotnetShared"))
        go = set(named_inputs(self.nx, "goShared"))
        python = set(named_inputs(self.nx, "pythonShared"))
        python_backend = set(named_inputs(self.nx, "pythonBackend"))
        self.assertIn("{workspaceRoot}/pnpm-lock.yaml", node)
        self.assertIn("{workspaceRoot}/.github/toolchains/node-version", node)
        self.assertIn("{workspaceRoot}/.github/toolchains/pnpm-version", node)
        self.assertNotIn("{workspaceRoot}/tools/memwell-cli/go.mod", node)
        self.assertNotIn("{workspaceRoot}/Directory.Build.props", node)
        self.assertIn("{workspaceRoot}/Directory.Build.props", dotnet)
        self.assertIn("{workspaceRoot}/MemoryWell.slnx", dotnet)
        self.assertIn("{workspaceRoot}/.github/toolchains/dotnet-version", dotnet)
        self.assertIn("{workspaceRoot}/global.json", dotnet)
        self.assertNotIn("{workspaceRoot}/pnpm-lock.yaml", dotnet)
        self.assertNotIn("{workspaceRoot}/tools/memwell-cli/go.mod", dotnet)
        self.assertIn("{workspaceRoot}/tools/memwell-cli/go.mod", go)
        self.assertIn("{workspaceRoot}/tools/memwell-cli/go.sum", go)
        self.assertIn("{workspaceRoot}/.github/toolchains/go-version", go)
        self.assertNotIn("{workspaceRoot}/pnpm-lock.yaml", go)
        self.assertNotIn("{workspaceRoot}/Directory.Build.props", go)
        self.assertIn("{workspaceRoot}/.github/toolchains/python-version", python)
        self.assertIn("{workspaceRoot}/.github/toolchains/coverage-version", python)
        self.assertIn("{workspaceRoot}/.github/toolchains/ruff-version", python)
        self.assertIn("{workspaceRoot}/.github/toolchains/complexipy-version", python)
        self.assertIn("{workspaceRoot}/tools/ci-cli/complexity.toml", python)
        self.assertIn("{workspaceRoot}/tools/ci-cli/requirements-dev.in", python)
        self.assertIn("{workspaceRoot}/tools/ci-cli/requirements-dev.txt", python)
        self.assertNotIn("{workspaceRoot}/pnpm-lock.yaml", python)
        for shared in (node, dotnet, go, python):
            self.assertIn(
                "{workspaceRoot}/.github/actions/setup-native-toolchain/action.yml",
                shared,
            )
        for expected in [
            "{workspaceRoot}/tools/ci-cli/requirements-dev.txt",
            "{workspaceRoot}/backends/pyproject.toml",
            "{workspaceRoot}/backends/uv.lock",
            "{workspaceRoot}/backends/ruff.toml",
            "{workspaceRoot}/backends/pyrightconfig.json",
            "{workspaceRoot}/.github/toolchains/uv-version",
        ]:
            self.assertIn(expected, python_backend)

    def test_backend_python_targets_own_sources_and_preserve_dotnet_gates(self):
        for relative, package in [
            ("backends/core", "memorywell_core"),
            ("backends/bff", "memorywell_bff"),
            ("backends/workers", "memorywell_workers"),
        ]:
            project = load_json(ROOT / relative / "project.json")
            self.assertIn("platform:dotnet", project["tags"], relative)
            for dotnet_target in ("build", "lint", "format:check", "format"):
                self.assertIn(dotnet_target, project["targets"], f"{relative}:{dotnet_target}")
            for python_target in (
                "python:lint",
                "python:format:check",
                "python:format",
                "python:typecheck",
                "python:test",
                "python:test:coverage",
                "python:build",
                "python:package",
            ):
                target = project["targets"].get(python_target)
                self.assertIsNotNone(target, f"{relative}:{python_target}")
                self.assertIn("pythonBackend", target["inputs"], f"{relative}:{python_target}")
                self.assertIn("default", target["inputs"], f"{relative}:{python_target}")
            self.assertIn(
                f'pytest -q {relative.removeprefix("backends/")}/tests',
                project["targets"]["python:test"]["options"]["command"],
            )

    def test_dotnet_formatting_inputs_and_targets_cover_tool_config_and_sources(self):
        formatting = set(named_inputs(self.nx, "dotnetFormatting"))
        for expected in [
            "{workspaceRoot}/.config/dotnet-tools.json",
            "{workspaceRoot}/.csharpierrc.json",
            "{workspaceRoot}/.csharpierignore",
            "{workspaceRoot}/.gitignore",
            "{projectRoot}/.gitignore",
        ]:
            self.assertIn(expected, formatting)
        self.assertNotIn("{workspaceRoot}/MemoryWell.slnx", formatting)
        self.assertNotIn("nodeShared", formatting)
        self.assertNotIn("goShared", formatting)

        projects = [
            "backends/bff",
            "backends/bff/tests",
            "backends/core",
            "backends/core/tests",
            "backends/workers",
            "backends/workers/tests",
        ]
        for relative in projects:
            targets = load_json(ROOT / relative / "project.json")["targets"]
            for name, cache in (("format:check", True), ("format", False)):
                self.assertIn(name, targets, relative)
                target = targets[name]
                self.assertEqual(target["executor"], "@memorywell/api-plugin:format")
                self.assertIs(target["cache"], cache)
                for expected in [
                    "default",
                    "!{projectRoot}/tests/**",
                    "dotnetShared",
                    "dotnetFormatting",
                ]:
                    self.assertIn(expected, target["inputs"], f"{relative}:{name}")
                self.assertEqual(
                    bool(target.get("options", {}).get("check", False)),
                    name == "format:check",
                )

        workspace = load_json(ROOT / "backends" / "workspace" / "project.json")
        self.assertEqual(workspace["name"], "dotnet-workspace")
        self.assertIn("platform:dotnet", workspace["tags"])
        for name, cache in (("format:check", True), ("format", False)):
            target = workspace["targets"][name]
            self.assertEqual(target["executor"], "@memorywell/api-plugin:format")
            self.assertIs(target["cache"], cache)
            for expected in ["default", "dotnetShared", "dotnetFormatting"]:
                self.assertIn(expected, target["inputs"], f"dotnet-workspace:{name}")
            self.assertEqual(
                target["options"],
                {
                    "files": ["Directory.Build.props", "MemoryWell.slnx"],
                    **({"check": True} if name == "format:check" else {}),
                },
            )
        self.assertIn("!dotnet-workspace", self.nx["release"]["projects"])

    def test_every_project_declares_matching_platform_inputs(self):
        for path in sorted(ROOT.glob("**/project.json")):
            if "node_modules" in path.parts or ".nx" in path.parts:
                continue
            data = load_json(path)
            relative = path.parent.relative_to(ROOT).as_posix()
            tags = set(data.get("tags", []))
            targets = data.get("targets", {})
            shared = _expected_shared_inputs(relative, tags)
            _assert_target_inputs(self, relative, targets, shared)
            _assert_platform_boundaries(self, relative, targets, tags)
            _assert_platform_inputs(self, relative, targets, tags)


EXCLUDED_TARGETS = {"serve", "clean", "watch", "tidy", "ensure-coverage-dir"}


def _expected_shared_inputs(relative: str, tags: set[str]) -> set[str]:
    if relative == "tools/memwell-cli":
        return {"goShared"}
    if relative == "tools/ci-cli":
        return {"pythonShared"}
    if "platform:dotnet" in tags:
        return {"dotnetShared"}
    shared = {"nodeShared"}
    if "platform:angular" in tags:
        shared.add("webTooling")
    return shared


def _assert_target_inputs(test: unittest.TestCase, relative: str, targets: dict, shared: set[str]) -> None:
    for name, target in targets.items():
        if name in EXCLUDED_TARGETS:
            continue
        inputs = target.get("inputs", [])
        test.assertTrue(shared.issubset(inputs), f"{relative}:{name} {inputs}")
        test.assertIn("default", inputs, f"{relative}:{name}")
        for item in inputs:
            if item.startswith("{workspaceRoot}"):
                test.assertNotIn("WORKSPACE_IMAGE", item)
                test.assertNotIn("docker", item)


def _assert_platform_boundaries(
    test: unittest.TestCase, relative: str, targets: dict, tags: set[str]
) -> None:
    rules = [
        ("platform:dotnet", ("nodeShared", "goShared")),
        ("platform:angular", ("dotnetShared", "goShared")),
    ]
    for tag, forbidden in rules:
        if tag not in tags:
            continue
        for name, target in targets.items():
            inputs = target.get("inputs", [])
            for item in forbidden:
                test.assertNotIn(item, inputs, f"{relative}:{name}")


def _assert_platform_inputs(
    test: unittest.TestCase, relative: str, targets: dict, tags: set[str]
) -> None:
    expected = {
        "platform:dotnet": "dotnetShared",
        "platform:angular": "nodeShared",
        "platform:agnostic": "nodeShared",
    }
    for tag, expected_input in expected.items():
        if tag not in tags:
            continue
        for name, target in targets.items():
            if name in EXCLUDED_TARGETS:
                continue
            test.assertIn(expected_input, target.get("inputs", []))


if __name__ == "__main__":
    unittest.main()
