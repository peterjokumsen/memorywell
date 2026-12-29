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
        go = set(named_inputs(self.nx, "goShared"))
        python = set(named_inputs(self.nx, "pythonShared"))
        python_backend = set(named_inputs(self.nx, "pythonBackend"))
        self.assertIn("{workspaceRoot}/pnpm-lock.yaml", node)
        self.assertIn("{workspaceRoot}/.github/toolchains/node-version", node)
        self.assertIn("{workspaceRoot}/.github/toolchains/pnpm-version", node)
        self.assertNotIn("{workspaceRoot}/tools/memwell-cli/go.mod", node)
        self.assertIn("{workspaceRoot}/tools/memwell-cli/go.mod", go)
        self.assertIn("{workspaceRoot}/tools/memwell-cli/go.sum", go)
        self.assertIn("{workspaceRoot}/.github/toolchains/go-version", go)
        self.assertNotIn("{workspaceRoot}/pnpm-lock.yaml", go)
        self.assertIn("{workspaceRoot}/.github/toolchains/python-version", python)
        self.assertIn("{workspaceRoot}/.github/toolchains/coverage-version", python)
        self.assertIn("{workspaceRoot}/.github/toolchains/ruff-version", python)
        self.assertIn("{workspaceRoot}/.github/toolchains/complexipy-version", python)
        self.assertIn("{workspaceRoot}/tools/ci-cli/complexity.toml", python)
        self.assertIn("{workspaceRoot}/tools/ci-cli/requirements-dev.in", python)
        self.assertIn("{workspaceRoot}/tools/ci-cli/requirements-dev.txt", python)
        self.assertNotIn("{workspaceRoot}/pnpm-lock.yaml", python)
        for shared in (node, go, python):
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

    def test_backend_python_targets_own_sources_and_canonical_targets(self):
        for relative, package in [
            ("backends/core", "memorywell_core"),
            ("backends/bff", "memorywell_bff"),
            ("backends/workers", "memorywell_workers"),
        ]:
            project = load_json(ROOT / relative / "project.json")
            self.assertIn("platform:python", project["tags"], relative)
            for target_name in (
                "build",
                "package",
                "lint",
                "typecheck",
                "format:check",
                "format",
                "test",
                "test:coverage",
            ):
                target = project["targets"].get(target_name)
                self.assertIsNotNone(target, f"{relative}:{target_name}")
                self.assertIn("pythonBackend", target["inputs"], f"{relative}:{target_name}")
                self.assertIn("default", target["inputs"], f"{relative}:{target_name}")
            for legacy in project["targets"]:
                self.assertFalse(legacy.startswith("python:"), f"{relative}:{legacy}")
            self.assertIn(
                f'uv build --package memorywell-{package.split("_")[-1]}',
                project["targets"]["build"]["options"]["command"],
            )
            self.assertIn(
                f'pytest -q {relative.removeprefix("backends/")}/tests',
                project["targets"]["test"]["options"]["command"],
            )
            self.assertIn(
                "COVERAGE_RCFILE=backends/pyproject.toml",
                project["targets"]["test:coverage"]["options"]["command"],
            )
            expected_cov = (
                f'--cov=backends/{relative.removeprefix("backends/")}'
                if relative in {"backends/bff", "backends/workers"}
                else f'--cov=backends/{relative.removeprefix("backends/")}/{package}'
            )
            self.assertIn(
                expected_cov,
                project["targets"]["test:coverage"]["options"]["command"],
            )
            self.assertEqual(
                project["targets"]["test:coverage"]["outputs"],
                [f"{{workspaceRoot}}/coverage/backends/{relative.removeprefix('backends/')}"],
            )
        self.assertFalse((ROOT / "backends" / "workspace").exists())
        for relative in ("backends/bff", "backends/core", "backends/workers"):
            self.assertFalse((ROOT / relative / "tests" / "project.json").exists())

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
    if "platform:python" in tags:
        return {"pythonBackend"}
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
        ("platform:python", ("nodeShared", "goShared")),
        ("platform:angular", ("pythonBackend", "goShared")),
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
        "platform:python": "pythonBackend",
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
