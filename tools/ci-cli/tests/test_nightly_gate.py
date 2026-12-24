from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from memwell_ci import cli, graph_evaluator, nightly_gate

BASE = "a" * 40
HEAD = "b" * 40
MERGE_BASE = "c" * 40
ZERO = "0" * 40


def direct_base_git(
    *,
    head: str = HEAD,
    base: str = BASE,
    merge_base: str | None = None,
    merge_base_code: int = 0,
    merge_base_output: str | None = None,
) -> object:
    resolved_merge_base = merge_base if merge_base is not None else base
    raw_merge_base = (
        merge_base_output if merge_base_output is not None else resolved_merge_base
    )
    responses = {
        ("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head),
        ("rev-parse", "--is-shallow-repository"): (0, "false"),
        ("rev-parse", "--verify", f"{base}^{{commit}}"): (0, base),
        ("merge-base", "--all", base, head): (merge_base_code, raw_merge_base),
    }

    def git(args: list[str]) -> tuple[int, str]:
        return responses.get(tuple(args), (1, ""))

    return git


def evaluator_payload(
    projects: object = None,
    *,
    result_error: str = "",
    include_operation: bool = True,
) -> dict:
    payload: dict = {
        "schemaVersion": 1,
        "metrics": {"graphInitializationCount": 1, "nxSubprocessCount": 0},
        "evaluator": {"nxVersion": "24.1.1"},
        "operations": [],
    }
    if include_operation:
        payload["operations"].append(
            {
                "kind": "queries",
                "results": [
                    {
                        "id": nightly_gate.GATE_QUERY_ID,
                        "projects": projects,
                        "error": result_error,
                    }
                ],
            }
        )
    return payload


def response_for(
    projects: object = None,
    *,
    error: str = "",
    result_error: str = "",
    payload: dict | None = None,
) -> graph_evaluator.EvaluationResponse:
    return graph_evaluator.EvaluationResponse(
        payload=payload
        if payload is not None
        else evaluator_payload(projects, result_error=result_error),
        duration_seconds=0.1,
        error=error,
        graph_initialization_count=1,
        nx_subprocess_count=0,
        nx_version="24.1.1",
    )


class FakeEvaluator:
    def __init__(self, response: graph_evaluator.EvaluationResponse | Exception) -> None:
        self.response = response
        self.calls: list[tuple[list[dict], dict]] = []

    def __call__(self, operations: list[dict], **kwargs: object):
        self.calls.append((operations, dict(kwargs)))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def output_map(result: nightly_gate.GateResult) -> dict[str, str]:
    return dict(line.split("=", 1) for line in result.output_lines())


class NightlyGateEvaluationTests(unittest.TestCase):
    def test_schedule_and_manual_dispatch_always_qualify_full(self):
        evaluator = FakeEvaluator(response_for(["screenshot-report"]))
        for event_name, reason in [
            ("schedule", "schedule-full"),
            ("workflow_dispatch", "workflow-dispatch-full"),
        ]:
            with self.subTest(event=event_name):
                result = nightly_gate.evaluate_gate(
                    event_name, "refs/heads/main", "", "", evaluator=evaluator
                )
                self.assertTrue(result.eligible)
                self.assertFalse(result.failed)
                self.assertEqual(result.reason, reason)
                self.assertEqual(evaluator.calls, [])
                outputs = output_map(result)
                self.assertEqual(outputs["eligible"], "true")
                self.assertEqual(outputs["reason"], reason)
                summary = result.summary_markdown()
                self.assertIn("Trigger policy:", summary)
                self.assertIn("full Web/BFF E2E", summary)
                self.assertIn(reason, summary)

    def test_main_push_qualifies_only_when_screenshot_report_is_affected(self):
        affected = FakeEvaluator(response_for(["memwell-cli", "screenshot-report"]))
        result = nightly_gate.evaluate_gate(
            "push",
            "refs/heads/main",
            BASE,
            HEAD,
            git=direct_base_git(),
            evaluator=affected,
        )
        self.assertTrue(result.eligible)
        self.assertFalse(result.failed)
        self.assertEqual(result.reason, "screenshot-report-affected")
        self.assertEqual(result.affected_projects, ("memwell-cli", "screenshot-report"))
        self.assertEqual(len(affected.calls), 1)
        operations, kwargs = affected.calls[0]
        self.assertEqual(
            operations,
            [
                {
                    "kind": "queries",
                    "queries": [
                        {
                            "id": nightly_gate.GATE_QUERY_ID,
                            "mode": "affected",
                            "base": BASE,
                            "head": HEAD,
                        }
                    ],
                }
            ],
        )
        self.assertEqual(kwargs["root"], Path.cwd())
        summary = result.summary_markdown()
        self.assertIn(BASE, summary)
        self.assertIn(HEAD, summary)
        self.assertIn("screenshot-report", summary)
        self.assertIn("will run", summary)
        outputs = output_map(result)
        self.assertEqual(outputs["eligible"], "true")
        self.assertEqual(outputs["affected_projects"], '["memwell-cli", "screenshot-report"]')
        self.assertFalse(result.document()["failed"])

        unaffected = FakeEvaluator(response_for(["ci-cli"]))
        skipped = nightly_gate.evaluate_gate(
            "push",
            "refs/heads/main",
            BASE,
            HEAD,
            git=direct_base_git(),
            evaluator=unaffected,
        )
        self.assertFalse(skipped.eligible)
        self.assertFalse(skipped.failed)
        self.assertEqual(skipped.reason, "screenshot-report-not-affected")
        outputs = output_map(skipped)
        self.assertEqual(outputs["eligible"], "false")
        self.assertEqual(outputs["affected_project_count"], "1")
        summary = skipped.summary_markdown()
        self.assertIn("verified unaffected main push", summary)
        self.assertIn("skipped", summary)

    def test_large_affected_project_output_is_bounded_valid_json(self):
        projects = ["screenshot-report", *[f"project-with-a-long-name-{index:02d}" for index in range(60)]]
        result = nightly_gate.evaluate_gate(
            "push",
            "refs/heads/main",
            BASE,
            HEAD,
            git=direct_base_git(),
            evaluator=FakeEvaluator(response_for(projects)),
        )
        self.assertTrue(result.eligible)
        outputs = output_map(result)
        self.assertEqual(outputs["affected_project_count"], str(len(projects)))
        self.assertEqual(outputs["affected_projects_truncated"], "true")
        decoded = json.loads(outputs["affected_projects"])
        self.assertGreater(len(decoded), 0)
        self.assertLess(len(decoded), len(projects))
        self.assertTrue(all(isinstance(item, str) for item in decoded))
        self.assertIn("… (+", result.summary_markdown())

    def test_invalid_push_range_ref_and_event_fail_closed(self):
        evaluator = FakeEvaluator(response_for(["screenshot-report"]))
        cases = [
            (
                "missing base",
                "push",
                "refs/heads/main",
                "",
                HEAD,
                "invalid-range",
                "before commit",
            ),
            (
                "missing head",
                "push",
                "refs/heads/main",
                BASE,
                "",
                "invalid-range",
                "after commit",
            ),
            (
                "zero base",
                "push",
                "refs/heads/main",
                ZERO,
                HEAD,
                "invalid-range",
                "all-zero",
            ),
            (
                "malformed head",
                "push",
                "refs/heads/main",
                BASE,
                "not-a-sha",
                "invalid-range",
                "40-character",
            ),
            (
                "non-main push",
                "push",
                "refs/heads/feature",
                BASE,
                HEAD,
                "non-main-push",
                "not main",
            ),
            (
                "unsupported event",
                "pull_request",
                "refs/pull/1/merge",
                BASE,
                HEAD,
                "unsupported-event",
                "not handled",
            ),
        ]
        for label, event, ref, base, head, reason, detail in cases:
            with self.subTest(case=label):
                result = nightly_gate.evaluate_gate(
                    event,
                    ref,
                    base,
                    head,
                    git=direct_base_git(),
                    evaluator=evaluator,
                )
                self.assertTrue(result.failed)
                self.assertFalse(result.eligible)
                self.assertEqual(result.reason, reason)
                self.assertIn(detail, result.detail)
                self.assertEqual(evaluator.calls, [])
                outputs = output_map(result)
                self.assertEqual(outputs["eligible"], "false")
                self.assertEqual(outputs["failed"], "true")
                self.assertIn("failed closed", result.summary_markdown())

    def test_scope_fallback_to_full_fails_closed(self):
        cases = [
            ("base-not-ancestor", MERGE_BASE),
            ("ambiguous", f"{BASE}\n{MERGE_BASE}"),
            ("base-merge-base-failed", ""),
        ]
        for expected_detail, merge_base in cases:
            with self.subTest(detail=expected_detail):
                evaluator = FakeEvaluator(response_for(["screenshot-report"]))
                result = nightly_gate.evaluate_gate(
                    "push",
                    "refs/heads/main",
                    BASE,
                    HEAD,
                    git=direct_base_git(merge_base=merge_base),
                    evaluator=evaluator,
                )
                self.assertTrue(result.failed)
                self.assertEqual(result.reason, "invalid-range")
                self.assertIn(expected_detail, result.detail)
                self.assertEqual(evaluator.calls, [])

    def test_shallow_history_and_missing_commits_fail_closed(self):
        shallow = nightly_gate.evaluate_gate(
            "push",
            "refs/heads/main",
            BASE,
            HEAD,
            git=lambda args: {
                ("rev-parse", "--verify", f"{HEAD}^{{commit}}"): (0, HEAD),
                ("rev-parse", "--is-shallow-repository"): (0, "true"),
            }.get(tuple(args), (1, "")),
            evaluator=FakeEvaluator(response_for([])),
        )
        self.assertTrue(shallow.failed)
        self.assertEqual(shallow.reason, "invalid-range")
        self.assertIn("shallow-history", shallow.detail)

        missing_head = nightly_gate.evaluate_gate(
            "push",
            "refs/heads/main",
            BASE,
            HEAD,
            git=lambda args: (1, ""),
            evaluator=FakeEvaluator(response_for([])),
        )
        self.assertTrue(missing_head.failed)
        self.assertIn("head-unavailable", missing_head.detail)

    def test_graph_failures_and_malformed_responses_fail_closed(self):
        cases = [
            (
                "evaluator error",
                response_for(error="graph boom"),
                "graph-evaluator-failed",
                "graph boom",
            ),
            (
                "evaluator raises",
                RuntimeError("unexpected crash"),
                "graph-evaluator-failed",
                "unexpected crash",
            ),
            (
                "missing operations",
                response_for(payload=evaluator_payload(include_operation=False)),
                "malformed-evaluator-response",
                "queries operation",
            ),
            (
                "query error",
                response_for(None, result_error="parse failed"),
                "graph-query-failed",
                "parse failed",
            ),
            (
                "malformed projects",
                response_for("screenshot-report"),
                "malformed-evaluator-response",
                "list of project names",
            ),
        ]
        for label, response, reason, detail in cases:
            with self.subTest(case=label):
                result = nightly_gate.evaluate_gate(
                    "push",
                    "refs/heads/main",
                    BASE,
                    HEAD,
                    git=direct_base_git(),
                    evaluator=FakeEvaluator(response),
                )
                self.assertTrue(result.failed)
                self.assertFalse(result.eligible)
                self.assertEqual(result.reason, reason)
                self.assertIn(detail, result.detail)
                self.assertIn("failed closed", result.summary_markdown())

    def test_empty_affected_projects_is_a_verified_unaffected_push(self):
        result = nightly_gate.evaluate_gate(
            "push",
            "refs/heads/main",
            BASE,
            HEAD,
            git=direct_base_git(),
            evaluator=FakeEvaluator(response_for([])),
        )
        self.assertFalse(result.failed)
        self.assertFalse(result.eligible)
        self.assertEqual(result.reason, "screenshot-report-not-affected")
        self.assertEqual(result.affected_projects, ())
        self.assertIn("none", result.summary_markdown())


def run_git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


class NightlyGateGitRangeTests(unittest.TestCase):
    def test_multi_commit_and_merge_pushes_use_exact_before_after_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            run_git(repo, "init", "-b", "main")
            run_git(repo, "config", "user.name", "Test")
            run_git(repo, "config", "user.email", "test@example.com")
            (repo / "a.txt").write_text("one\n")
            run_git(repo, "add", ".")
            run_git(repo, "commit", "-m", "one")
            first = run_git(repo, "rev-parse", "HEAD")
            (repo / "a.txt").write_text("two\n")
            run_git(repo, "commit", "-am", "two")
            run_git(repo, "commit", "--allow-empty", "-m", "three")
            multi_head = run_git(repo, "rev-parse", "HEAD")
            previous_main = multi_head
            run_git(repo, "switch", "-c", "feature", first)
            (repo / "b.txt").write_text("feature\n")
            run_git(repo, "add", ".")
            run_git(repo, "commit", "-m", "feature")
            run_git(repo, "switch", "main")
            run_git(repo, "merge", "--no-ff", "feature", "-m", "merge feature")
            merge_head = run_git(repo, "rev-parse", "HEAD")

            old_cwd = os.getcwd()
            os.chdir(repo)
            try:
                for base, head in [(first, multi_head), (previous_main, merge_head)]:
                    evaluator = FakeEvaluator(response_for(["screenshot-report"]))
                    result = nightly_gate.evaluate_gate(
                        "push",
                        "refs/heads/main",
                        base,
                        head,
                        evaluator=evaluator,
                    )
                    self.assertTrue(result.eligible, result.detail)
                    self.assertFalse(result.failed)
                    self.assertEqual(result.base, base)
                    self.assertEqual(result.head, head)
                    operations, _kwargs = evaluator.calls[0]
                    query = operations[0]["queries"][0]
                    self.assertEqual((query["base"], query["head"]), (base, head))
            finally:
                os.chdir(old_cwd)


class NightlyGateCliTests(unittest.TestCase):
    def test_cli_writes_outputs_summary_document_and_exit_codes(self):
        unaffected = nightly_gate.GateResult(
            eligible=False,
            reason="screenshot-report-not-affected",
            event_name="push",
            ref="refs/heads/main",
            base=BASE,
            head=HEAD,
            affected_projects=("ci-cli",),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            github_output = root / "output.txt"
            summary = root / "summary.md"
            document = root / "gate.json"
            with mock.patch.object(
                nightly_gate, "evaluate_gate", return_value=unaffected
            ):
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    code = cli.main(
                        [
                            "nightly-gate",
                            "--event-name",
                            "push",
                            "--ref",
                            "refs/heads/main",
                            "--base-sha",
                            BASE,
                            "--head-sha",
                            HEAD,
                            "--github-output",
                            str(github_output),
                            "--summary-file",
                            str(summary),
                            "--output",
                            str(document),
                        ]
                    )
            self.assertEqual(code, 0)
            outputs = dict(
                line.split("=", 1)
                for line in github_output.read_text(encoding="utf-8").splitlines()
            )
            self.assertEqual(outputs["eligible"], "false")
            self.assertEqual(outputs["failed"], "false")
            self.assertEqual(outputs["reason"], "screenshot-report-not-affected")
            self.assertIn("Nightly E2E eligibility gate", summary.read_text(encoding="utf-8"))
            self.assertEqual(
                json.loads(document.read_text(encoding="utf-8"))["reason"],
                "screenshot-report-not-affected",
            )
            self.assertIn("eligible=false", stdout.getvalue())

            failed = nightly_gate.GateResult(
                eligible=False,
                reason="invalid-range",
                event_name="push",
                ref="refs/heads/main",
                base=BASE,
                detail="exact range unavailable",
                failed=True,
            )
            failed_summary = root / "failed-summary.md"
            with mock.patch.object(nightly_gate, "evaluate_gate", return_value=failed):
                stderr = io.StringIO()
                with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                    code = cli.main(
                        [
                            "nightly-gate",
                            "--event-name",
                            "push",
                            "--summary-file",
                            str(failed_summary),
                        ]
                    )
            self.assertEqual(code, 1)
            self.assertIn("::error::Nightly E2E gate failed closed", stderr.getvalue())
            self.assertIn("failed closed", failed_summary.read_text(encoding="utf-8"))

    def test_cli_default_evaluation_fail_closed_for_missing_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            stderr = io.StringIO()
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                code = cli.main(
                    [
                        "nightly-gate",
                        "--event-name",
                        "push",
                        "--ref",
                        "refs/heads/main",
                        "--summary-file",
                        str(summary),
                    ]
                )
            self.assertEqual(code, 1)
            text = summary.read_text(encoding="utf-8")
            self.assertIn("invalid-range", text)
            self.assertIn("failed closed", text)


if __name__ == "__main__":
    unittest.main()
