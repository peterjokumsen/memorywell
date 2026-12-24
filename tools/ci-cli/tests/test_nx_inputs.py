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
        project = load_json(ROOT / "apps" / "screenshot-report" / "project.json")
        self.assertNotIn("implicitDependencies", project)
        for target_name in ("build", "test", "test:coverage"):
            inputs = project["targets"][target_name]["inputs"]
            self.assertIn("screenshotReport", inputs, target_name)
        report_inputs = set(named_inputs(self.nx, "screenshotReport"))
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
        self.assertNotIn("{workspaceRoot}/pnpm-lock.yaml", python)
        for shared in (node, dotnet, go, python):
            self.assertIn(
                "{workspaceRoot}/.github/actions/setup-native-toolchain/action.yml",
                shared,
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
        expected = {
            "platform:dotnet": "dotnetShared",
            "platform:angular": "nodeShared",
            "platform:agnostic": "nodeShared",
        }
        for path in sorted(ROOT.glob("**/project.json")):
            if "node_modules" in path.parts or ".nx" in path.parts:
                continue
            data = load_json(path)
            relative = path.parent.relative_to(ROOT).as_posix()
            tags = set(data.get("tags", []))
            if relative == "tools/memwell-cli":
                shared = {"goShared"}
            elif relative == "tools/ci-cli":
                shared = {"pythonShared"}
            elif "platform:dotnet" in tags:
                shared = {"dotnetShared"}
            else:
                shared = {"nodeShared"}
                if "platform:angular" in tags:
                    shared.add("webTooling")
            for name, target in data.get("targets", {}).items():
                if name in {"serve", "clean", "watch", "tidy", "ensure-coverage-dir"}:
                    continue
                inputs = target.get("inputs", [])
                self.assertTrue(shared.issubset(inputs), f"{relative}:{name} {inputs}")
                self.assertIn("default", inputs, f"{relative}:{name}")
                for item in inputs:
                    if item.startswith("{workspaceRoot}"):
                        self.assertNotIn("WORKSPACE_IMAGE", item)
                        self.assertNotIn("docker", item)
            if "platform:dotnet" in tags:
                for name, target in data.get("targets", {}).items():
                    inputs = target.get("inputs", [])
                    self.assertNotIn("nodeShared", inputs, f"{relative}:{name}")
                    self.assertNotIn("goShared", inputs, f"{relative}:{name}")
            if "platform:angular" in tags:
                for name, target in data.get("targets", {}).items():
                    inputs = target.get("inputs", [])
                    self.assertNotIn("dotnetShared", inputs, f"{relative}:{name}")
                    self.assertNotIn("goShared", inputs, f"{relative}:{name}")
            for tag, expected_input in expected.items():
                if tag in tags:
                    for name, target in data.get("targets", {}).items():
                        if name not in {"serve", "clean", "watch", "tidy", "ensure-coverage-dir"}:
                            self.assertIn(expected_input, target.get("inputs", []))


if __name__ == "__main__":
    unittest.main()
