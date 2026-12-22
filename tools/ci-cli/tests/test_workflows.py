from __future__ import annotations

import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
NX_ACTION = ROOT / ".github" / "actions" / "nx-affected" / "action.yml"


def action_refs(text: str) -> list[str]:
    return re.findall(r"^\s*uses:\s*([^\s#]+)", text, flags=re.MULTILINE)


class WorkflowContractTests(unittest.TestCase):
    def test_no_event_driven_remediation_workflow_or_secrets(self):
        self.assertFalse((WORKFLOWS / "ai-remediation.yml").exists())
        self.assertFalse((ROOT / ".github" / "scripts").exists())
        self.assertFalse((ROOT / "tools" / "ci-cli" / "memwell_ci" / "remediation.py").exists())
        self.assertEqual(
            sorted(path.name for path in WORKFLOWS.glob("*.yml")),
            [
                "ci.yml",
                "nightly-web-screenshots.yml",
                "publish-pr-screenshot-report.yml",
                "release.yml",
                "teardown.yml",
                "workspace-image.yml",
            ],
        )
        for path in WORKFLOWS.glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("AI_REMEDIATION_", text, path.name)
            self.assertNotIn("ai-remediation", text, path.name)
            self.assertNotIn("pull_request_target", text, path.name)
        ci_text = CI.read_text(encoding="utf-8")
        for ref in action_refs(ci_text):
            if ref.startswith("./"):
                continue
            self.assertRegex(ref, r"@[0-9a-f]{40}$")

    def test_workflows_consume_workspace_image_without_setup_action(self):
        self.assertFalse((ROOT / ".github" / "actions" / "setup-workspace").exists())
        for name in [
            "ci.yml",
            "nightly-web-screenshots.yml",
            "publish-pr-screenshot-report.yml",
            "release.yml",
            "teardown.yml",
        ]:
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertIn("image: ${{ vars.WORKSPACE_IMAGE }}", text, name)
            self.assertNotIn("setup-workspace", text, name)
            self.assertEqual(text.count("runs-on:"), text.count("container:"), name)

    def test_ci_and_action_use_ci_cli(self):
        for path in [CI, NX_ACTION, WORKFLOWS / "release.yml"]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(".github/scripts", text)
        ci_text = CI.read_text(encoding="utf-8")
        self.assertIn("./tools/shims/ci_resolve-scope", ci_text)
        self.assertIn("./tools/shims/ci_verify-sonar-gate", ci_text)
        self.assertIn("coverage==7.18.0", ci_text)
        self.assertIn("./tools/shims/ci_resolve-scope", NX_ACTION.read_text(encoding="utf-8"))
        self.assertIn("./tools/shims/ci_release", (WORKFLOWS / "release.yml").read_text(encoding="utf-8"))

    def test_screenshot_workflows_emit_baseline_and_provenance_metadata(self):
        ci_text = CI.read_text(encoding="utf-8")
        nightly_text = (WORKFLOWS / "nightly-web-screenshots.yml").read_text(encoding="utf-8")
        publish_action = (
            ROOT / ".github" / "actions" / "publish-screenshot-report" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("WEB_E2E_SCREENSHOTS: '1'", ci_text)
        for text in [ci_text, nightly_text]:
            self.assertIn("write-screenshot-provenance", text)
            self.assertIn("screenshot-baseline", text)
        self.assertIn("report-metadata.json", publish_action)
        baseline_action = (
            ROOT / ".github" / "actions" / "download-screenshot-baseline" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("screenshot-report baseline", baseline_action)
        self.assertIn("--output-json", baseline_action)
        provenance_action = (
            ROOT / ".github" / "actions" / "write-screenshot-provenance" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("comparison_status", provenance_action)
        self.assertIn("baselineSelection", provenance_action)

    def test_ci_cli_shims_exist_and_forward_help(self):
        shims = [
            "ci",
            "ci_resolve-scope",
            "ci_verify-sonar-gate",
            "ci_release",
            "ci_pr-watch",
            "ci_pr-diagnose",
            "ci_attempts",
        ]
        for name in shims:
            path = ROOT / "tools" / "shims" / name
            self.assertTrue(path.is_file(), name)
            self.assertTrue(os.access(path, os.X_OK), name)
            completed = subprocess.run(
                [str(path), "--help"],
                cwd="/tmp",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, f"{name}: {completed.stderr}")


if __name__ == "__main__":
    unittest.main()
