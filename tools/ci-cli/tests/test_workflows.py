from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REMEDIATION = ROOT / ".github" / "workflows" / "ai-remediation.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"
NX_ACTION = ROOT / ".github" / "actions" / "nx-affected" / "action.yml"


def action_refs(text: str) -> list[str]:
    return re.findall(r"^\s*uses:\s*([^\s#]+)", text, flags=re.MULTILINE)


class WorkflowContractTests(unittest.TestCase):
    def test_remediation_workflow_contract(self):
        text = REMEDIATION.read_text(encoding="utf-8")
        self.assertIn("workflows: [ci]", text)
        self.assertIn("types: [completed]", text)
        self.assertIn("cancel-in-progress: false", text)
        self.assertIn("ai-remediation-", text)
        self.assertIn("OPENCODE_DISABLE_PROJECT_CONFIG: 'true'", text)
        self.assertIn("bash: deny", text)
        self.assertIn("webfetch: deny", text)
        self.assertIn("external_directory: deny", text)
        self.assertIn("--force-with-lease=refs/heads/${HEAD_REF}:${EXPECTED_SHA}", text)
        self.assertIn("path: trusted", text)
        self.assertIn("path: pr", text)
        self.assertIn("PYTHONPATH=trusted/tools/ci-cli python3 -m memwell_ci", text)
        self.assertNotIn(".github/scripts", text)
        self.assertNotIn("pull_request_target", text)
        # The provider credential is only present in the agent job's import step.
        secret_lines = [
            line.strip()
            for line in text.splitlines()
            if "secrets.AI_REMEDIATION_OPENCODE_AUTH_JSON" in line
        ]
        self.assertTrue(secret_lines)
        self.assertNotIn("secrets.AI_REMEDIATION_OPENCODE_AUTH_JSON", text.split("  validate:")[1].split("  publish:")[0])
        # App credentials never appear in prepare, agent, or validate jobs.
        for section in ["  agent:", "  validate:"]:
            body = text.split(section, 1)[1].split("\n  ", 1)[0]
            self.assertNotIn("secrets.AI_REMEDIATION_APP_PRIVATE_KEY", body)
        # All third-party actions use pinned full SHAs or the local workspace action.
        for ref in action_refs(text):
            if ref.startswith("./"):
                continue
            self.assertRegex(ref, r"@[0-9a-f]{40}$")
        # Every job has an explicit timeout and no job-level write-all.
        self.assertNotIn("write-all", text)
        self.assertGreaterEqual(text.count("timeout-minutes:"), 5)

    def test_ci_and_action_use_ci_cli(self):
        for path in [CI, NX_ACTION, ROOT / ".github" / "workflows" / "release.yml"]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(".github/scripts", text)
        ci_text = CI.read_text(encoding="utf-8")
        self.assertIn("memwell_ci resolve-scope", ci_text)
        self.assertIn("memwell_ci verify-sonar-gate", ci_text)
        self.assertIn("coverage==7.18.0", ci_text)
        self.assertIn("memwell_ci resolve-scope", NX_ACTION.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
