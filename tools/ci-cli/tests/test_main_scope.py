from __future__ import annotations

import unittest

from memwell_ci import main_scope

SHA_ONE = "1" * 40
SHA_TWO = "2" * 40


class MainScopeEvidenceTests(unittest.TestCase):
    def test_fetch_filters_successful_main_ci_runs_newest_first(self):
        captured: list[tuple[str, str, int]] = []

        def get_json(url: str, token: str, timeout: int) -> dict:
            captured.append((url, token, timeout))
            return {
                "workflow_runs": [
                    {
                        "id": 11,
                        "head_sha": SHA_ONE,
                        "event": "push",
                        "head_branch": "main",
                        "conclusion": "success",
                        "created_at": "2026-12-24T20:00:00Z",
                    },
                    {
                        "id": 12,
                        "head_sha": SHA_TWO,
                        "event": "pull_request",
                        "head_branch": "main",
                        "conclusion": "success",
                    },
                    {
                        "id": 13,
                        "head_sha": SHA_TWO,
                        "event": "workflow_dispatch",
                        "head_branch": "main",
                        "conclusion": "success",
                    },
                    {
                        "id": 14,
                        "head_sha": "3" * 40,
                        "event": "push",
                        "head_branch": "main",
                        "conclusion": "failure",
                    },
                    {
                        "id": 15,
                        "head_sha": "4" * 40,
                        "event": "push",
                        "head_branch": "feature",
                        "conclusion": "success",
                    },
                    {
                        "id": 16,
                        "head_sha": SHA_ONE,
                        "event": "push",
                        "head_branch": "main",
                        "conclusion": "success",
                    },
                ]
            }

        runs = main_scope.fetch_successful_main_runs(
            "peterjokumsen/memorywell",
            "token-value",
            get_json=get_json,
        )
        self.assertEqual([run.head_sha for run in runs], [SHA_ONE, SHA_TWO])
        self.assertEqual(runs[0].run_id, 11)
        self.assertEqual(runs[1].event, "workflow_dispatch")
        url, token, timeout = captured[0]
        self.assertIn("/repos/peterjokumsen/memorywell/actions/workflows/ci.yml/runs?", url)
        self.assertIn("branch=main", url)
        self.assertIn("status=success", url)
        self.assertIn("per_page=50", url)
        self.assertEqual(token, "token-value")
        self.assertEqual(timeout, main_scope.DEFAULT_TIMEOUT)

    def test_invalid_inputs_and_api_errors_fail_closed(self):
        def fail_url(repo: str) -> str:
            return main_scope._runs_url(
                repository=repo,
                workflow_file="ci.yml",
                api_url=main_scope.DEFAULT_API_URL,
                max_runs=10,
            )

        for repo in ("", "no-slash", "owner/", "../repo", "owner/repo/extra"):
            with self.subTest(repo=repo):
                with self.assertRaises(main_scope.MainValidationEvidenceError):
                    fail_url(repo)
        for workflow in ("", "../ci.yml", "a b.yml"):
            with self.subTest(workflow=workflow):
                with self.assertRaises(main_scope.MainValidationEvidenceError):
                    main_scope._runs_url(
                        repository="owner/repo",
                        workflow_file=workflow,
                        api_url=main_scope.DEFAULT_API_URL,
                        max_runs=10,
                    )
        with self.assertRaises(main_scope.MainValidationEvidenceError):
            main_scope._runs_url(
                repository="owner/repo",
                workflow_file="ci.yml",
                api_url="ftp://example.test",
                max_runs=10,
            )
        with self.assertRaises(main_scope.MainValidationEvidenceError):
            main_scope.fetch_successful_main_runs(
                "owner/repo",
                max_runs=0,
                get_json=lambda *_: {"workflow_runs": []},
            )

        def raise_error(*_args: object) -> dict:
            raise main_scope.MainValidationEvidenceError("api unavailable")

        heads, reason = main_scope.load_successful_main_heads(
            "owner/repo", get_json=raise_error
        )
        self.assertEqual(heads, ())
        self.assertEqual(reason, "main-validation-evidence-unavailable")
        with self.assertRaises(main_scope.MainValidationEvidenceError):
            main_scope.fetch_successful_main_runs("owner/repo", get_json=raise_error)

    def test_malformed_payload_and_empty_success_are_distinct(self):
        with self.assertRaises(main_scope.MainValidationEvidenceError):
            main_scope.fetch_successful_main_runs(
                "owner/repo", get_json=lambda *_: {"workflow_runs": "bad"}
            )
        heads, reason = main_scope.load_successful_main_heads(
            "owner/repo",
            get_json=lambda *_: {"workflow_runs": []},
        )
        self.assertEqual(heads, ())
        self.assertEqual(reason, "")


if __name__ == "__main__":
    unittest.main()
