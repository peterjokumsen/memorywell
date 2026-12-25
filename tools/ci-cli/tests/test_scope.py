from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from memwell_ci import scope


def run_git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return completed.stdout.strip()


def init_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    run_git(repo, "init", "-b", "main")
    run_git(repo, "config", "user.name", "Test")
    run_git(repo, "config", "user.email", "test@example.com")
    (repo / "file.txt").write_text("one\n")
    run_git(repo, "add", ".")
    run_git(repo, "commit", "-m", "one")
    return repo


class ScopeTests(unittest.TestCase):
    def parse(self, lines: list[str]) -> dict[str, str]:
        return dict(line.split("=", 1) for line in lines)

    def _seed_scope_repo(self, tmp: Path) -> tuple[Path, str, str, str]:
        repo = init_repo(tmp)
        base = run_git(repo, "rev-parse", "HEAD")
        (repo / "file.txt").write_text("two\n")
        run_git(repo, "commit", "-am", "two")
        parent = run_git(repo, "rev-parse", "HEAD")
        (repo / "child.txt").write_text("child\n")
        run_git(repo, "add", ".")
        run_git(repo, "commit", "-m", "child")
        head = run_git(repo, "rev-parse", "HEAD")
        return repo, base, parent, head

    def _assert_push_scope(self, parent: str, head: str) -> None:
        push = self.parse(scope.resolve_scope("push", parent, head))
        self.assertEqual(push["mode"], "affected")
        self.assertEqual(push["reason"], "direct-base")
        self.assertEqual(push["base"], parent)
        self.assertEqual(push["incremental_base"], parent)
        self.assertEqual(push["incremental_reason"], "direct-base")
        self.assertEqual(push["cumulative_reason"], "direct-base")

    def _assert_pr_and_fallback_scopes(
        self, repo: Path, base: str, parent: str, head: str
    ) -> None:
        run_git(repo, "update-ref", "refs/remotes/origin/main", base)
        pr = self.parse(scope.resolve_scope("pull_request", parent, head))
        self.assertEqual(pr["mode"], "affected")
        self.assertEqual(pr["reason"], "pr-cumulative")
        self.assertEqual(pr["base"], base)
        self.assertEqual(pr["incremental_base"], parent)
        self.assertEqual(pr["cumulative_base"], base)
        self.assertEqual(pr["incremental_reason"], "pr-incremental")
        self.assertEqual(pr["cumulative_reason"], "pr-cumulative")
        self.assertEqual(pr["head"], head)
        head_from_default = self.parse(scope.resolve_scope("push", "0" * 40, head))
        self.assertEqual(head_from_default["reason"], "base-missing")
        from_head = self.parse(scope.resolve_scope("push", parent, ""))
        self.assertEqual(from_head["head"], head)
        invalid = self.parse(scope.resolve_scope("push", parent, "not-a-sha"))
        self.assertEqual(invalid["reason"], "head-unavailable")
        missing_base = self.parse(scope.resolve_scope("push", "f" * 40, head))
        self.assertEqual(missing_base["reason"], "base-unavailable")

    def test_push_direct_base_and_pr_cumulative(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, parent, head = self._seed_scope_repo(Path(tmp))
            old_cwd = os.getcwd()
            os.chdir(repo)
            try:
                self._assert_push_scope(parent, head)
                self._assert_pr_and_fallback_scopes(repo, base, parent, head)
            finally:
                os.chdir(old_cwd)

    def test_fake_git_fallbacks(self):
        head = "1" * 40
        base = "2" * 40
        main = "3" * 40

        def resolver(responses: dict[tuple[str, ...], tuple[int, str]]):
            def git(args: list[str]) -> tuple[int, str]:
                return responses.get(tuple(args), (1, ""))

            return git

        cases = [
            ({("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head), ("rev-parse", "--is-shallow-repository"): (0, "true")}, "shallow-history"),
            ({("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head), ("rev-parse", "--is-shallow-repository"): (0, "false"), ("rev-parse", "--verify", f"{base}^{{commit}}"): (0, base), ("merge-base", "--all", base, head): (0, "")}, "base-merge-base-failed"),
            ({("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head), ("rev-parse", "--is-shallow-repository"): (0, "false"), ("rev-parse", "--verify", f"{base}^{{commit}}"): (0, base), ("merge-base", "--all", base, head): (0, f"{head}\n{base}")}, "ambiguous-base-merge-base"),
            ({("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head), ("rev-parse", "--is-shallow-repository"): (0, "false"), ("rev-parse", "--verify", f"{base}^{{commit}}"): (0, base), ("merge-base", "--all", base, head): (0, head)}, "head-not-ahead-of-base"),
            ({("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head), ("rev-parse", "--is-shallow-repository"): (0, "false"), ("rev-parse", "--verify", f"{base}^{{commit}}"): (0, base), ("merge-base", "--all", base, head): (0, "4" * 40)}, "base-not-ancestor"),
        ]
        for responses, reason in cases:
            lines = scope.resolve_scope("push", base, head, git=resolver(responses))
            self.assertEqual(self.parse(lines)["reason"], reason)

        common = {
            ("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head),
            ("rev-parse", "--is-shallow-repository"): (0, "false"),
            ("rev-parse", "--verify", f"{base}^{{commit}}"): (0, base),
            ("merge-base", "--all", base, head): (0, base),
            ("rev-parse", "--verify", f"origin/main^{{commit}}"): (0, main),
            ("merge-base", "--all", main, head): (0, main),
        }
        responses = dict(common)
        responses[("merge-base", "--is-ancestor", main, base)] = (0, "")
        responses[("merge-base", "--is-ancestor", base, head)] = (0, "")
        result = self.parse(scope.resolve_scope("pull_request", base, head, git=resolver(responses)))
        self.assertEqual(result["reason"], "pr-cumulative")

        for override, reason in [
            ({("rev-parse", "--verify", f"origin/main^{{commit}}"): (1, "")}, "main-unavailable"),
            ({("merge-base", "--all", main, head): (0, "")}, "main-merge-base-failed"),
            ({("merge-base", "--all", main, head): (0, f"{main}\n{base}")}, "ambiguous-main-merge-base"),
            ({("merge-base", "--all", main, head): (0, head)}, "head-already-in-main"),
            ({("merge-base", "--is-ancestor", main, base): (1, "")}, "base-not-descended-from-main"),
            ({("merge-base", "--is-ancestor", base, head): (1, "")}, "base-not-ancestor"),
        ]:
            responses = dict(common)
            responses[("merge-base", "--is-ancestor", main, base)] = (0, "")
            responses[("merge-base", "--is-ancestor", base, head)] = (0, "")
            responses.update(override)
            lines = scope.resolve_scope("pull_request", base, head, git=resolver(responses))
            self.assertEqual(self.parse(lines)["reason"], reason, reason)

    def test_main_push_uses_validated_ancestor_or_conservative_fallback(self):
        head = "1" * 40
        older = "2" * 40
        non_ancestor = "3" * 40
        missing = "4" * 40

        def resolver(responses: dict[tuple[str, ...], tuple[int, str]]):
            def git(args: list[str]) -> tuple[int, str]:
                return responses.get(tuple(args), (1, ""))

            return git

        base = {
            ("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head),
            ("rev-parse", "--is-shallow-repository"): (0, "false"),
        }
        accepted = {
            **base,
            ("rev-parse", "--verify", f"{older}^{{commit}}"): (0, older),
            ("merge-base", "--is-ancestor", older, head): (0, ""),
        }
        result = self.parse(
            scope.resolve_scope(
                "push",
                head,
                head,
                git=resolver(accepted),
                ref="refs/heads/main",
                successful_main_heads=[non_ancestor, older],
            )
        )
        self.assertEqual(result["mode"], "affected")
        self.assertEqual(result["reason"], "main-validated-ancestor")
        self.assertEqual(result["base"], older)
        self.assertEqual(result["incremental_base"], older)
        self.assertEqual(result["cumulative_base"], older)
        self.assertEqual(result["incremental_reason"], "main-validated-ancestor")

        non_ancestor_responses = {
            **base,
            ("rev-parse", "--verify", f"{non_ancestor}^{{commit}}"): (0, non_ancestor),
            ("merge-base", "--is-ancestor", non_ancestor, head): (1, ""),
        }
        self.assertEqual(
            self.parse(
                scope.resolve_scope(
                    "push",
                    head,
                    head,
                    git=resolver(non_ancestor_responses),
                    ref="refs/heads/main",
                    successful_main_heads=[non_ancestor],
                )
            )["reason"],
            "main-no-validated-ancestor",
        )
        self.assertEqual(
            self.parse(
                scope.resolve_scope(
                    "push",
                    head,
                    head,
                    git=resolver(base),
                    ref="refs/heads/main",
                    successful_main_heads=[missing],
                )
            )["reason"],
            "main-validated-ancestor-unavailable",
        )
        same_head = {
            **base,
            ("rev-parse", "--verify", f"{head}^{{commit}}"): (0, head),
        }
        self.assertEqual(
            self.parse(
                scope.resolve_scope(
                    "push",
                    head,
                    head,
                    git=resolver(same_head),
                    ref="refs/heads/main",
                    successful_main_heads=[head],
                )
            )["reason"],
            "main-head-already-validated",
        )
        self.assertEqual(
            self.parse(
                scope.resolve_scope(
                    "push",
                    head,
                    head,
                    git=resolver(base),
                    ref="refs/heads/main",
                    successful_main_heads=[],
                )
            )["reason"],
            "main-no-validated-ancestor",
        )
        no_evidence = self.parse(
            scope.resolve_scope(
                "push",
                head,
                head,
                git=resolver(base),
                ref="refs/heads/main",
                successful_main_heads=None,
            )
        )
        self.assertEqual(no_evidence["mode"], "full")
        self.assertEqual(no_evidence["reason"], "main-validation-evidence-unavailable")
        explicit_reason = self.parse(
            scope.resolve_scope(
                "push",
                head,
                head,
                git=resolver(base),
                ref="refs/heads/main",
                successful_main_heads=(),
                main_evidence_reason="main-validation-evidence-unavailable",
            )
        )
        self.assertEqual(explicit_reason["mode"], "full")
        self.assertEqual(
            explicit_reason["reason"], "main-validation-evidence-unavailable"
        )

    def test_cli_requires_event_name(self):
        class Args:
            event_name = ""
            base_sha = ""
            head_sha = ""
            main_ref = "origin/main"

        self.assertEqual(scope._cmd_resolve_scope(Args()), 2)



if __name__ == "__main__":
    unittest.main()
