from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import validation as val

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".agents" / "workflows"
COMMANDS = ROOT / ".opencode" / "commands"
README = WORKFLOWS / "README.md"
AGENTS = ROOT / "AGENTS.md"
OPERATIONS = (
    "plan",
    "implement",
    "validate",
    "review",
    "resolve",
    "housekeeping",
    "next",
)
REPO = "peterjokumsen/memorywell"
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
SHA_D = "d" * 40


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _assert_terms(
    case: unittest.TestCase, text: str, terms: tuple[str, ...]
) -> None:
    lowered = text.casefold()
    for term in terms:
        case.assertIn(term.casefold(), lowered, term)


def _frontmatter(text: str) -> str:
    if not text.startswith("---\n"):
        return ""
    return text[4:].partition("\n---\n")[0]


def _adapter_body(text: str) -> str:
    parts = text.split("---\n", 2)
    return parts[2].strip() if len(parts) == 3 else ""


def _result(
    code: int = 0, stdout: str = "", stderr: str = ""
) -> val.CommandResult:
    return val.CommandResult(code, stdout, stderr)


def _snapshot(head: str = SHA_A) -> dict:
    return {
        "number": 477,
        "url": f"https://github.com/{REPO}/pull/477",
        "state": "OPEN",
        "headRefName": "feat/477-workflows",
        "headRefOid": head,
        "baseRefName": "main",
        "baseRefOid": SHA_B,
        "statusCheckRollup": [],
    }


def _required_checks() -> list[dict]:
    return [
        {"name": "Required", "bucket": "pass", "state": "SUCCESS"},
        {
            "name": "SonarCloud Code Analysis",
            "bucket": "pass",
            "state": "SUCCESS",
        },
    ]


class _FakeGh:
    def __init__(self, snapshots: list[dict], checks: list[dict]) -> None:
        self.snapshots = snapshots
        self.checks = checks
        self.calls: list[list[str]] = []

    def __call__(
        self, args: list[str], timeout: int | None = None
    ) -> val.CommandResult:
        self.calls.append(list(args))
        if args[:2] == ["pr", "view"]:
            return _result(0, json.dumps(self._next_snapshot()))
        if args[:2] == ["pr", "checks"] and "--watch" not in args:
            return _result(0, json.dumps(self.checks))
        if args[:2] == ["pr", "checks"]:
            return _result(0)
        return _result(1)

    def _next_snapshot(self) -> dict:
        if len(self.snapshots) > 1:
            return self.snapshots.pop(0)
        return self.snapshots[0]


class WorkflowContractTests(unittest.TestCase):
    def test_playbooks_and_adapters_are_canonical_and_thin(self):
        readme = _text(README)
        agents = _text(AGENTS)
        for operation in OPERATIONS:
            playbook = WORKFLOWS / f"{operation}.md"
            adapter = COMMANDS / f"{operation}.md"
            self.assertTrue(playbook.is_file(), playbook)
            self.assertTrue(adapter.is_file(), adapter)
            self.assertGreater(len(_text(playbook)), 200)
            for index in (readme, agents):
                self.assertIn(f"{operation}.md", index.casefold())
                self.assertIn(f"/{operation}", index.casefold())
            adapter_text = _text(adapter)
            self.assertIn(f".agents/workflows/{operation}.md", adapter_text)
            self.assertIn("$ARGUMENTS", adapter_text)
            self.assertIn("description:", _frontmatter(adapter_text))
            self.assertLessEqual(len(_adapter_body(adapter_text).splitlines()), 5)

    def test_shared_contract_portable_invocation_and_existing_skills(self):
        readme = _text(README)
        _assert_terms(
            self,
            readme,
            (
                "NX_NO_CLOUD=true",
                "Required",
                "SonarCloud Code Analysis",
                "ci_pr-watch",
                "ci_pr-diagnose",
                "ci_attempts",
                "three-attempt",
                "gh stack merge",
                "unverified",
                "Codex",
                "--implement",
                "apply",
                "Read .agents/workflows/plan.md and follow it for #477.",
            ),
        )
        for relative in (
            ".opencode/skills/agent-ci-validation/SKILL.md",
            ".opencode/agents/reviewer.md",
            ".opencode/skills/monitor-ci/SKILL.md",
        ):
            self.assertTrue((ROOT / relative).is_file(), relative)

    def test_operation_playbooks_reference_authoritative_sources(self):
        expectations = {
            "plan": ("docs/PLAN.md", "acceptance", "stack", "ambiguous", "GitHub"),
            "validate": (
                "NX_NO_CLOUD=true",
                "docs/NX_WORKSPACE.md",
                "affected",
                "Required",
                "ambiguous",
            ),
            "implement": (
                "docs/STACKED_PRS.md",
                "docs/REMEDIATION.md",
                "ci_attempts",
                "ci_pr-watch",
                "Refs #",
                "gh stack",
            ),
            "review": (
                ".opencode/agents/reviewer.md",
                "severity",
                "file:line",
                "read-only",
                "ambiguous",
            ),
            "resolve": (
                ".opencode/skills/agent-ci-validation/SKILL.md",
                "ci_pr-watch",
                "ci_pr-diagnose",
                "ci_attempts",
                "3/3",
            ),
            "housekeeping": (
                "dry-run",
                "apply",
                "deduplic",
                "checklist",
                "unverified",
            ),
            "next": (
                "--implement",
                "three active implementation",
                "overlap",
                "dependencies",
                "ambiguous",
            ),
        }
        for operation, terms in expectations.items():
            _assert_terms(self, _text(WORKFLOWS / f"{operation}.md"), terms)

    def test_ambiguous_targets_are_documented_for_every_operation(self):
        for operation in OPERATIONS:
            text = _text(WORKFLOWS / f"{operation}.md").casefold()
            self.assertIn("ambiguous", text, operation)

    def test_monitor_ci_routes_to_authoritative_gate(self):
        command = _text(COMMANDS / "monitor-ci.md")
        skill = _text(ROOT / ".opencode/skills/monitor-ci/SKILL.md")
        _assert_terms(
            self,
            command,
            (
                "/resolve",
                "ci_pr-watch",
                "ci_attempts",
                "NX_NO_CLOUD",
                "Required",
                "SonarCloud Code Analysis",
                "not the authoritative",
            ),
        )
        self.assertIn("Nx Cloud Connection Check", skill)
        self.assertNotIn("ci_pr-watch", skill)


class WorkflowScenarioTests(unittest.TestCase):
    def test_happy_candidate_watch_passes(self):
        runner = _FakeGh([_snapshot()], _required_checks())
        outcome = val.watch_pr(
            runner,
            477,
            REPO,
            timeout=10,
            registration_grace=5,
            registration_interval=0,
            clock=lambda: 0.0,
            sleep=lambda _: None,
        )
        self.assertEqual(outcome["status"], "passed")
        self.assertEqual(outcome["exit_code"], 0)
        watch_calls = [call for call in runner.calls if "--watch" in call]
        self.assertTrue(any("--fail-fast" in call for call in watch_calls))

    def test_stale_candidate_blocks_with_exit_code_4(self):
        runner = _FakeGh([_snapshot(SHA_A), _snapshot(SHA_C)], _required_checks())
        with self.assertRaises(val.StaleHeadError) as raised:
            val.watch_pr(
                runner,
                477,
                REPO,
                timeout=10,
                registration_grace=5,
                registration_interval=0,
                clock=lambda: 0.0,
                sleep=lambda _: None,
            )
        self.assertEqual(raised.exception.exit_code, 4)

    def test_missing_github_access_is_blocked_not_green(self):
        def unauthenticated(args: list[str], timeout: int | None = None) -> val.CommandResult:
            return _result(1, stderr="authentication required")

        with self.assertRaises(val.ValidationError) as raised:
            val.pr_snapshot(unauthenticated, 477, REPO)
        self.assertEqual(raised.exception.exit_code, 2)
        self.assertIn("gh pr view failed", str(raised.exception))

    def test_exhausted_attempt_budget_stops_at_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "attempts.json"
            for sha in (SHA_A, SHA_B, SHA_C):
                val.record_attempt(state_file, REPO, 477, sha, "failed", "dry-run")
            status = val.attempts_status(state_file, REPO, 477)
            self.assertTrue(status["exhausted"])
            self.assertEqual(status["remaining"], 0)
            with self.assertRaises(val.AttemptLimitError) as raised:
                val.record_attempt(state_file, REPO, 477, SHA_D, "failed", "fourth")
            self.assertEqual(raised.exception.exit_code, 7)


if __name__ == "__main__":
    unittest.main()
