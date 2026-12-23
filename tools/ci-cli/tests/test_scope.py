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

    def test_push_direct_base_and_pr_cumulative(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = init_repo(Path(tmp))
            base = run_git(repo, "rev-parse", "HEAD")
            (repo / "file.txt").write_text("two\n")
            run_git(repo, "commit", "-am", "two")
            parent = run_git(repo, "rev-parse", "HEAD")
            (repo / "child.txt").write_text("child\n")
            run_git(repo, "add", ".")
            run_git(repo, "commit", "-m", "child")
            head = run_git(repo, "rev-parse", "HEAD")
            old_cwd = os.getcwd()
            os.chdir(repo)
            try:
                push = self.parse(scope.resolve_scope("push", parent, head))
                self.assertEqual(push["mode"], "affected")
                self.assertEqual(push["reason"], "direct-base")
                self.assertEqual(push["base"], parent)
                self.assertEqual(push["incremental_base"], parent)
                run_git(repo, "update-ref", "refs/remotes/origin/main", base)
                pr = self.parse(scope.resolve_scope("pull_request", parent, head))
                self.assertEqual(pr["mode"], "affected")
                self.assertEqual(pr["reason"], "pr-cumulative")
                self.assertEqual(pr["base"], base)
                self.assertEqual(pr["incremental_base"], parent)
                self.assertEqual(pr["cumulative_base"], base)
                self.assertEqual(pr["head"], head)
                # Missing/zero base falls back or resolves HEAD.
                head_from_default = self.parse(scope.resolve_scope("push", "0" * 40, head))
                self.assertEqual(head_from_default["reason"], "base-missing")
                from_head = self.parse(scope.resolve_scope("push", parent, ""))
                self.assertEqual(from_head["head"], head)
                invalid = self.parse(scope.resolve_scope("push", parent, "not-a-sha"))
                self.assertEqual(invalid["reason"], "head-unavailable")
                missing_base = self.parse(scope.resolve_scope("push", "f" * 40, head))
                self.assertEqual(missing_base["reason"], "base-unavailable")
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

    def test_cli_requires_event_name(self):
        class Args:
            event_name = ""
            base_sha = ""
            head_sha = ""
            main_ref = "origin/main"

        self.assertEqual(scope._cmd_resolve_scope(Args()), 2)

    def test_image_scope_affected_full_and_fail_closed(self):
        def resolver(changed: str | None, code: int = 0):
            return lambda args: (
                code,
                changed if changed is not None else "",
            ) if args[:2] == ["diff", "--name-only"] else (1, "")

        docker = scope.resolve_image_scope(
            "affected", "a" * 40, "b" * 40, resolver(".github/docker/workspace/Dockerfile\n")
        )
        self.assertEqual((docker.mode, docker.reason), ("build", "matched-inputs"))
        self.assertEqual(docker.matched, (".github/docker/workspace/Dockerfile",))

        ci_workflow = scope.resolve_image_scope(
            "affected", "a" * 40, "b" * 40, resolver(".github/workflows/ci.yml\n")
        )
        self.assertEqual(ci_workflow.mode, "build")
        self.assertEqual(ci_workflow.reason, "matched-inputs")

        unrelated = scope.resolve_image_scope(
            "affected", "a" * 40, "b" * 40, resolver("docs/UX.md\napps/web-shell/src/app.ts\n")
        )
        self.assertEqual((unrelated.mode, unrelated.reason), ("skip", "unrelated-changes"))

        unchanged = scope.resolve_image_scope("affected", "a", "b", resolver(""))
        self.assertEqual((unchanged.mode, unchanged.reason), ("skip", "unchanged"))

        diff_failed = scope.resolve_image_scope("affected", "a", "b", resolver("", 1))
        self.assertEqual((diff_failed.mode, diff_failed.reason), ("build", "diff-failed"))

        full = scope.resolve_image_scope("full", "", "", resolver(""))
        self.assertEqual((full.mode, full.reason), ("build", "full-scope"))

        unknown = scope.resolve_image_scope("weird", "a", "b", resolver(""))
        self.assertEqual((unknown.mode, unknown.reason), ("build", "unknown-scope"))

        missing = scope.resolve_image_scope("affected", "", "b", resolver(""))
        self.assertEqual((missing.mode, missing.reason), ("build", "range-unavailable"))

    def test_image_scope_cli_outputs_contract(self):
        class Args:
            scope_mode = "affected"
            scope_base = "a"
            scope_head = "b"

        original = scope.resolve_image_scope
        try:
            scope.resolve_image_scope = lambda *a: scope.ImageScopeOutcome(
                mode="skip",
                reason="unchanged",
                scope_mode="affected",
                base="a",
                head="b",
            )
            self.assertEqual(scope._cmd_image_scope(Args()), 0)
        finally:
            scope.resolve_image_scope = original


if __name__ == "__main__":
    unittest.main()
