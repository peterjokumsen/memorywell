from __future__ import annotations

import re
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

    def test_ci_and_action_use_ci_cli(self):
        for path in [CI, NX_ACTION, WORKFLOWS / "release.yml"]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(".github/scripts", text)
        ci_text = CI.read_text(encoding="utf-8")
        self.assertIn("memwell_ci resolve-scope", ci_text)
        self.assertIn("memwell_ci verify-sonar-gate", ci_text)
        self.assertIn("coverage==7.18.0", ci_text)
        self.assertIn("memwell_ci resolve-scope", NX_ACTION.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
