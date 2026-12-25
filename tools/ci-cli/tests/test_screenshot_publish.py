from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from memwell_ci import cli, screenshot_publish

REPOSITORY = "org/repo"
RUN_ID = "100"
PR_NUMBER = "42"
SHA = "a" * 40


def base_env(**overrides: str) -> dict[str, str]:
    env = {
        "REPOSITORY": REPOSITORY,
        "RUN_ID": RUN_ID,
        "RUN_EVENT": "pull_request",
        "RUN_CONCLUSION": "success",
        "RUN_ATTEMPT": "1",
        "HEAD_SHA": SHA,
        "HEAD_REPO": REPOSITORY,
        "BASE_REF": "main",
        "EVENT_PR": PR_NUMBER,
        "GH_TOKEN": "test-token",
    }
    env.update(overrides)
    return env


def run_payload(**overrides: object) -> dict:
    payload: dict = {
        "id": 100,
        "event": "pull_request",
        "status": "completed",
        "conclusion": "success",
        "head_sha": SHA,
        "run_attempt": 1,
        "run_number": 1,
        "created_at": "2026-12-25T10:00:00Z",
        "head_repository": {"full_name": REPOSITORY},
    }
    payload.update(overrides)
    return payload


def pr_payload(**overrides: object) -> dict:
    payload: dict = {
        "number": 42,
        "title": "Safe PR title",
        "state": "open",
        "base": {"ref": "main"},
        "head": {"sha": SHA, "repo": {"full_name": REPOSITORY}},
    }
    payload.update(overrides)
    return payload


def artifact(
    name: str = "web-screenshots",
    *,
    expired: bool = False,
    artifact_id: int = 1,
    head_sha: str = SHA,
) -> dict:
    return {
        "id": artifact_id,
        "name": name,
        "expired": expired,
        "workflow_run": {"id": 100, "head_sha": head_sha},
    }


REPORT_FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "reports"
    / "reference-51279026798.workflow.json"
)


def workflow_report(*, run_id: int = 100, attempt: int = 1, sha: str = SHA, status: str = "success") -> dict:
    payload = copy.deepcopy(json.loads(REPORT_FIXTURE.read_text(encoding="utf-8")))
    payload["run"]["repository"] = REPOSITORY
    payload["run"]["runId"] = run_id
    payload["run"]["runAttempt"] = attempt
    payload["run"]["candidate"]["sha"] = sha
    payload["run"]["candidate"]["pullRequest"] = 42
    payload["status"] = status
    payload["reportingStatus"] = "complete"
    payload["gate"]["status"] = status
    payload["gate"]["authoritative"] = True
    return payload


class FakeGh:
    def __init__(
        self,
        *,
        run: dict | None = None,
        pr: dict | None = None,
        pulls_for_commit: list | None = None,
        artifacts: list[dict] | None = None,
        download_fail: set[str] | None = None,
        download_files: dict[str, dict[str, bytes]] | None = None,
        api_errors: dict[str, str] | None = None,
        workflow_runs: list[dict] | None = None,
    ) -> None:
        self.run = run if run is not None else run_payload()
        self.pr = pr if pr is not None else pr_payload()
        self.pulls_for_commit = (
            pulls_for_commit if pulls_for_commit is not None else [self.pr]
        )
        self.artifacts = (
            artifacts
            if artifacts is not None
            else [
                artifact("ci-report-workflow", artifact_id=3),
                artifact("web-screenshots", artifact_id=1),
                artifact("web-screenshot-diff", artifact_id=2),
            ]
        )
        self.download_fail = download_fail or set()
        self.download_files = download_files or {}
        self.api_errors = api_errors or {}
        self.workflow_runs = (
            workflow_runs
            if workflow_runs is not None
            else [
                {
                    "id": 100,
                    "run_attempt": 1,
                    "run_number": 1,
                    "head_sha": SHA,
                    "event": "pull_request",
                    "status": "completed",
                    "created_at": "2026-12-25T10:00:00Z",
                    "pull_requests": [{"number": 42}],
                }
            ]
        )
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []

    def __call__(
        self, args: list[str], env: dict[str, str], timeout: int
    ) -> screenshot_publish.CommandResult:
        self.calls.append(args)
        self.envs.append(env)
        if args and args[0] == "api":
            endpoint = args[1]
            if endpoint in self.api_errors:
                return screenshot_publish.CommandResult(1, "", self.api_errors[endpoint])
            payload = self._api_payload(endpoint)
            if isinstance(payload, screenshot_publish.CommandResult):
                return payload
            return screenshot_publish.CommandResult(0, json.dumps(payload))
        if args[:2] == ["run", "download"]:
            name = args[args.index("--name") + 1]
            destination = Path(args[args.index("--dir") + 1])
            if name in self.download_fail:
                return screenshot_publish.CommandResult(1, "", f"download failed for {name}")
            files = self.download_files.get(name, self._default_download_files(name))
            for relative, content in files.items():
                path = destination / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            return screenshot_publish.CommandResult(0, "")
        raise AssertionError(f"Unexpected gh args: {args}")

    def _api_payload(self, endpoint: str):
        if endpoint == f"repos/{REPOSITORY}/actions/runs/{RUN_ID}":
            return self.run
        if endpoint == f"repos/{REPOSITORY}/pulls/{PR_NUMBER}":
            return self.pr
        if endpoint == f"repos/{REPOSITORY}/commits/{SHA}/pulls":
            return self.pulls_for_commit
        if endpoint == f"repos/{REPOSITORY}/actions/runs/{RUN_ID}/artifacts?per_page=100":
            return {"artifacts": self.artifacts}
        if endpoint == f"repos/{REPOSITORY}/actions/runs?head_sha={SHA}&event=pull_request&per_page=20":
            return {"workflow_runs": self.workflow_runs}
        return screenshot_publish.CommandResult(1, "", f"unexpected endpoint {endpoint}")

    def _default_download_files(self, name: str) -> dict[str, bytes]:
        if name == "ci-report-workflow":
            return {"ci-report.json": json.dumps(workflow_report()).encode()}
        if name == "web-screenshots":
            return {
                "web-dashboard/desktop-chrome/populated.png": screenshot_publish.PNG_SIGNATURE
                + b"image-data"
            }
        if name == "web-screenshot-diff":
            return {"results.json": json.dumps({"changed": []}).encode()}
        return {}


class PrecheckTests(unittest.TestCase):
    def evaluate(self, runner: FakeGh, **env_overrides: str):
        return screenshot_publish.evaluate_pr_precheck(
            base_env(**env_overrides), runner=runner
        )

    def test_eligible_same_repo_main_pr_with_valid_artifacts(self):
        runner = FakeGh()
        result = self.evaluate(runner)
        self.assertTrue(result.eligible)
        self.assertEqual(result.reason, "eligible")
        self.assertFalse(result.fatal)
        self.assertEqual(result.pr_number, PR_NUMBER)
        self.assertEqual(result.head_sha, SHA)
        self.assertEqual(result.run_id, RUN_ID)
        self.assertEqual(result.gallery_url, "https://org.github.io/repo/pr/42/")
        self.assertEqual(result.run_url, f"https://github.com/{REPOSITORY}/actions/runs/{RUN_ID}")
        self.assertEqual(result.diff_artifact, "valid")
        outputs = dict(line.split("=", 1) for line in result.output_lines())
        self.assertEqual(outputs["eligible"], "true")
        self.assertEqual(outputs["reason"], "eligible")
        self.assertEqual(outputs["diff_artifact"], "valid")
        self.assertEqual(outputs["gallery_url"], "https://org.github.io/repo/pr/42/")
        self.assertEqual(outputs["screenshots"], "valid")
        self.assertEqual(outputs["report_available"], "true")
        self.assertEqual(outputs["report_status"], "success")
        self.assertEqual(outputs["pr_title"], "Safe PR title")
        self.assertTrue(all(env.get("GH_TOKEN") == "test-token" for env in runner.envs))
        downloads = [call for call in runner.calls if call[:2] == ["run", "download"]]
        self.assertEqual(
            [call[call.index("--name") + 1] for call in downloads],
            ["ci-report-workflow", "web-screenshots", "web-screenshot-diff"],
        )
        self.assertTrue(all(call[2] == RUN_ID for call in downloads))

    def test_pr_resolution_fallback_via_commit_pulls(self):
        runner = FakeGh()
        result = self.evaluate(runner, EVENT_PR="")
        self.assertTrue(result.eligible, result.message)
        self.assertIn(f"repos/{REPOSITORY}/commits/{SHA}/pulls", [call[1] for call in runner.calls])

    def test_expected_ineligible_cases_are_nonfatal(self):
        cases = [
            (base_env(RUN_EVENT="push"), "event-not-pull-request", {}),
            (base_env(HEAD_REPO="other/repo"), "fork-pr", {}),
            (base_env(RUN_CONCLUSION="cancelled"), "cancelled-run", {}),
            (base_env(RUN_CONCLUSION=""), "run-not-completed", {}),
            (base_env(BASE_REF="feat/stack"), "base-not-main", {}),
            (base_env(EVENT_PR=""), "pr-unresolved", {"pulls_for_commit": []}),
        ]
        for env, reason, kwargs in cases:
            with self.subTest(reason=reason, env=env):
                runner = FakeGh(**kwargs)
                result = screenshot_publish.evaluate_pr_precheck(env, runner=runner)
                self.assertFalse(result.eligible)
                self.assertFalse(result.fatal, result.message)
                self.assertEqual(result.reason, reason)

    def test_stale_head_closed_pr_and_stale_run_cases(self):
        runner = FakeGh(pr=pr_payload(head={"sha": "b" * 40, "repo": {"full_name": REPOSITORY}}))
        result = self.evaluate(runner)
        self.assertEqual(result.reason, "stale-head")
        self.assertFalse(result.fatal)

        runner = FakeGh(pr=pr_payload(state="closed"))
        result = self.evaluate(runner)
        self.assertEqual(result.reason, "pr-not-open")
        self.assertFalse(result.fatal)

        runner = FakeGh(pr=pr_payload(base={"ref": "feat/stack"}))
        result = self.evaluate(runner)
        self.assertEqual(result.reason, "base-not-main")
        self.assertFalse(result.fatal)

        runner = FakeGh(pr=pr_payload(head={"sha": SHA, "repo": {"full_name": "other/repo"}}))
        result = self.evaluate(runner)
        self.assertEqual(result.reason, "fork-pr")
        self.assertFalse(result.fatal)

        runner = FakeGh(run=run_payload(head_sha="c" * 40))
        result = self.evaluate(runner)
        self.assertEqual(result.reason, "stale-run")

        runner = FakeGh(run=run_payload(run_attempt=2))
        result = self.evaluate(runner)
        self.assertEqual(result.reason, "stale-run-attempt")

    def test_artifact_missing_expired_and_empty_skip_without_fatal_error(self):
        for artifacts, reason in [
            ([], "artifact-missing"),
            ([artifact("web-screenshots", expired=True)], "artifact-expired"),
        ]:
            with self.subTest(reason=reason):
                result = self.evaluate(FakeGh(artifacts=artifacts))
                self.assertFalse(result.eligible)
                self.assertFalse(result.fatal)
                self.assertEqual(result.reason, reason)
        result = self.evaluate(
            FakeGh(
                artifacts=[artifact("web-screenshots")],
                download_files={"web-screenshots": {}},
            )
        )
        self.assertEqual(result.reason, "artifact-empty")
        self.assertFalse(result.fatal)

    def test_artifact_invalid_provenance_and_download_errors_are_fatal(self):
        cases = [
            (
                FakeGh(artifacts=[artifact("web-screenshots", head_sha="d" * 40)]),
                "artifact-provenance-invalid",
            ),
            (
                FakeGh(artifacts=[artifact("web-screenshots")], download_fail={"web-screenshots"}),
                "download-failed",
            ),
            (
                FakeGh(
                    artifacts=[artifact("web-screenshots")],
                    download_files={
                        "web-screenshots": {
                            "web-dashboard/desktop-chrome/populated.png": b"not-a-png"
                        }
                    },
                ),
                "artifact-invalid",
            ),
            (
                FakeGh(
                    api_errors={
                        f"repos/{REPOSITORY}/actions/runs/{RUN_ID}": "HTTP 500"
                    }
                ),
                "api-error",
            ),
        ]
        for runner, reason in cases:
            with self.subTest(reason=reason):
                result = self.evaluate(runner)
                self.assertFalse(result.eligible)
                self.assertTrue(result.fatal)
                self.assertEqual(result.reason, reason)

    def test_optional_diff_artifact_states_do_not_block_valid_screenshots(self):
        cases = [
            ([artifact("web-screenshots")], "absent"),
            (
                [artifact("web-screenshots"), artifact("web-screenshot-diff", expired=True)],
                "expired",
            ),
            (
                [artifact("web-screenshots"), artifact("web-screenshot-diff", head_sha="e" * 40)],
                "invalid",
            ),
            (
                [
                    artifact("web-screenshots"),
                    artifact("web-screenshot-diff", artifact_id=2),
                ],
                "invalid",
            ),
        ]
        for artifacts, expected in cases:
            with self.subTest(expected=expected, artifacts=artifacts):
                runner = FakeGh(
                    artifacts=artifacts,
                    download_files={
                        "web-screenshots": {
                            "app/device/state.png": screenshot_publish.PNG_SIGNATURE + b"x"
                        },
                        "web-screenshot-diff": {"results.json": b"{not-json"},
                    },
                )
                result = self.evaluate(runner)
                self.assertTrue(result.eligible, result.message)
                self.assertEqual(result.diff_artifact, expected)

    def test_png_validation_requires_safe_three_part_png_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = root / "app/device/state.png"
            valid.parent.mkdir(parents=True)
            valid.write_bytes(screenshot_publish.PNG_SIGNATURE + b"x")
            self.assertEqual(screenshot_publish._validate_screenshot_files(root), (1, 1))
            (root / "app/device/bad.png").write_bytes(b"bad")
            self.assertEqual(screenshot_publish._validate_screenshot_files(root), (2, 1))
            outside = root.parent / "outside.png"
            outside.write_bytes(screenshot_publish.PNG_SIGNATURE)
            link = root / "app/device/link.png"
            if not link.exists():
                link.symlink_to(outside)
            self.assertEqual(screenshot_publish._validate_screenshot_files(root), (2, 1))


    def test_report_without_screenshots_is_eligible_including_failed_candidate(self):
        runner = FakeGh(
            artifacts=[artifact("ci-report-workflow")],
            run=run_payload(conclusion="failure"),
            download_files={
                "ci-report-workflow": {
                    "ci-report.json": json.dumps(workflow_report(status="failure")).encode()
                }
            },
        )
        result = self.evaluate(runner, RUN_CONCLUSION="failure")
        self.assertTrue(result.eligible, result.message)
        self.assertEqual(result.report_status, "failure")
        self.assertEqual(result.screenshots, "absent")
        self.assertEqual(result.diff_artifact, "absent")
        outputs = dict(line.split("=", 1) for line in result.output_lines())
        self.assertEqual(outputs["report_available"], "true")
        self.assertEqual(outputs["screenshots"], "absent")

    def test_screenshot_only_legacy_report_remains_eligible(self):
        runner = FakeGh(
            artifacts=[artifact("web-screenshots"), artifact("web-screenshot-diff", artifact_id=2)]
        )
        result = self.evaluate(runner)
        self.assertTrue(result.eligible, result.message)
        self.assertEqual(result.screenshots, "valid")
        self.assertFalse(result.report_available)
        self.assertEqual(result.diff_artifact, "valid")

    def test_invalid_report_fails_closed_while_invalid_optional_screenshots_keep_dashboard(self):
        invalid = self.evaluate(
            FakeGh(
                artifacts=[artifact("ci-report-workflow"), artifact("web-screenshots")],
                download_files={"ci-report-workflow": {"ci-report.json": b"{bad"}},
            )
        )
        self.assertFalse(invalid.eligible)
        self.assertTrue(invalid.fatal)
        self.assertEqual(invalid.reason, "report-invalid")

        mismatch = self.evaluate(
            FakeGh(
                artifacts=[artifact("ci-report-workflow")],
                download_files={
                    "ci-report-workflow": {
                        "ci-report.json": json.dumps(
                            workflow_report(sha="e" * 40)
                        ).encode()
                    }
                },
            )
        )
        self.assertFalse(mismatch.eligible)
        self.assertTrue(mismatch.fatal)
        self.assertEqual(mismatch.reason, "report-identity-invalid")

        mismatch_attempt = self.evaluate(
            FakeGh(
                artifacts=[artifact("ci-report-workflow")],
                download_files={
                    "ci-report-workflow": {
                        "ci-report.json": json.dumps(workflow_report(attempt=2)).encode()
                    }
                },
            )
        )
        self.assertTrue(mismatch_attempt.fatal)
        self.assertEqual(mismatch_attempt.reason, "report-identity-invalid")

        report_provenance = self.evaluate(
            FakeGh(artifacts=[artifact("ci-report-workflow", head_sha="d" * 40)])
        )
        self.assertTrue(report_provenance.fatal)
        self.assertEqual(report_provenance.reason, "report-artifact-provenance-invalid")

        download_failure = self.evaluate(
            FakeGh(artifacts=[artifact("ci-report-workflow")], download_fail={"ci-report-workflow"})
        )
        self.assertTrue(download_failure.fatal)
        self.assertEqual(download_failure.reason, "report-download-failed")

        optional_invalid_screenshots = self.evaluate(
            FakeGh(
                artifacts=[artifact("ci-report-workflow"), artifact("web-screenshots", artifact_id=2)],
                download_files={
                    "web-screenshots": {
                        "web-dashboard/desktop-chrome/populated.png": b"not-a-png"
                    }
                },
            )
        )
        self.assertTrue(optional_invalid_screenshots.eligible, optional_invalid_screenshots.message)
        self.assertEqual(optional_invalid_screenshots.screenshots, "invalid")
        self.assertEqual(optional_invalid_screenshots.diff_artifact, "absent")

    def test_expired_report_without_screenshots_skips_publication(self):
        result = self.evaluate(FakeGh(artifacts=[artifact("ci-report-workflow", expired=True)]))
        self.assertFalse(result.eligible)
        self.assertFalse(result.fatal)
        self.assertEqual(result.reason, "report-artifact-expired")

    def test_superseded_and_newer_attempt_runs_are_not_published(self):
        superseded = self.evaluate(
            FakeGh(
                workflow_runs=[
                    {
                        "id": 100,
                        "run_attempt": 1,
                        "run_number": 1,
                        "head_sha": SHA,
                        "event": "pull_request",
                        "status": "completed",
                        "created_at": "2026-12-25T10:00:00Z",
                        "pull_requests": [{"number": 42}],
                    },
                    {
                        "id": 101,
                        "run_attempt": 1,
                        "run_number": 2,
                        "head_sha": SHA,
                        "event": "pull_request",
                        "status": "completed",
                        "created_at": "2026-12-25T10:01:00Z",
                        "pull_requests": [{"number": 42}],
                    },
                ]
            )
        )
        self.assertFalse(superseded.eligible)
        self.assertFalse(superseded.fatal)
        self.assertEqual(superseded.reason, "superseded-run")

        newer_attempt = self.evaluate(
            FakeGh(
                run=run_payload(run_attempt=2),
                workflow_runs=[
                    {
                        "id": 100,
                        "run_attempt": 3,
                        "run_number": 1,
                        "head_sha": SHA,
                        "event": "pull_request",
                        "status": "completed",
                        "created_at": "2026-12-25T10:00:00Z",
                        "pull_requests": [{"number": 42}],
                    }
                ],
            ),
            RUN_ATTEMPT="2",
        )
        self.assertFalse(newer_attempt.eligible)
        self.assertEqual(newer_attempt.reason, "superseded-run-attempt")

class CurrentPrTests(unittest.TestCase):
    def test_check_current_pr_accepts_and_rejects(self):
        runner = FakeGh()
        ok, message = screenshot_publish.check_current_pr(
            repository=REPOSITORY,
            pr_number=PR_NUMBER,
            head_sha=SHA,
            runner=runner,
            env=base_env(),
        )
        self.assertTrue(ok, message)
        self.assertIn("still targets main", message)

        stale = FakeGh(pr=pr_payload(head={"sha": "b" * 40, "repo": {"full_name": REPOSITORY}}))
        ok, message = screenshot_publish.check_current_pr(
            repository=REPOSITORY,
            pr_number=PR_NUMBER,
            head_sha=SHA,
            runner=stale,
            env=base_env(),
        )
        self.assertFalse(ok)
        self.assertIn("head no longer matches", message)

        api_error = FakeGh(
            api_errors={f"repos/{REPOSITORY}/pulls/{PR_NUMBER}": "HTTP 502"}
        )
        ok, message = screenshot_publish.check_current_pr(
            repository=REPOSITORY,
            pr_number=PR_NUMBER,
            head_sha=SHA,
            runner=api_error,
            env=base_env(),
        )
        self.assertFalse(ok)
        self.assertIn("HTTP 502", message)

    def test_cli_precheck_writes_outputs_and_exit_codes(self):
        eligible = screenshot_publish.PrecheckResult(
            eligible=True,
            reason="eligible",
            message="ok",
            fatal=False,
            pr_number=PR_NUMBER,
            gallery_url="https://org.github.io/repo/pr/42/",
            head_sha=SHA,
            run_id=RUN_ID,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "outputs.txt"
            with mock.patch.object(
                screenshot_publish, "evaluate_pr_precheck", return_value=eligible
            ):
                output = io.StringIO()
                with redirect_stdout(output):
                    code = cli.main(
                        ["pr-screenshot-precheck", "--github-output", str(path)]
                    )
            self.assertEqual(code, 0)
            lines = dict(
                line.split("=", 1)
                for line in path.read_text(encoding="utf-8").splitlines()
            )
            self.assertEqual(lines["eligible"], "true")
            self.assertEqual(lines["pr_number"], PR_NUMBER)
            self.assertIn("eligible", output.getvalue())
        fatal = screenshot_publish.PrecheckResult(
            eligible=False,
            reason="api-error",
            message="API unavailable",
            fatal=True,
        )
        with mock.patch.object(
            screenshot_publish, "evaluate_pr_precheck", return_value=fatal
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(["pr-screenshot-precheck"])
        self.assertEqual(code, 1)
        self.assertIn("::error::PR screenshot publisher skipped (api-error)", output.getvalue())
        notice = screenshot_publish.PrecheckResult(
            eligible=False,
            reason="artifact-missing",
            message="No screenshots captured",
            fatal=False,
        )
        with mock.patch.object(
            screenshot_publish, "evaluate_pr_precheck", return_value=notice
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(["pr-screenshot-precheck"])
        self.assertEqual(code, 0)
        self.assertIn("::notice::PR screenshot publisher skipped (artifact-missing)", output.getvalue())

    def test_check_current_pr_with_run_metadata_rejects_stale_and_superseded(self):
        runner = FakeGh()
        ok, message = screenshot_publish.check_current_pr(
            repository=REPOSITORY,
            pr_number=PR_NUMBER,
            head_sha=SHA,
            run_id=RUN_ID,
            run_attempt="1",
            runner=runner,
            env=base_env(),
        )
        self.assertTrue(ok, message)

        stale_attempt = FakeGh(run=run_payload(run_attempt=2))
        ok, message = screenshot_publish.check_current_pr(
            repository=REPOSITORY,
            pr_number=PR_NUMBER,
            head_sha=SHA,
            run_id=RUN_ID,
            run_attempt="1",
            runner=stale_attempt,
            env=base_env(),
        )
        self.assertFalse(ok)
        self.assertIn("attempt changed", message)

        superseded = FakeGh(
            workflow_runs=[
                {
                    "id": 101,
                    "run_attempt": 1,
                    "run_number": 2,
                    "head_sha": SHA,
                    "event": "pull_request",
                    "status": "in_progress",
                    "created_at": "2026-12-25T10:01:00Z",
                    "pull_requests": [{"number": 42}],
                }
            ]
        )
        ok, message = screenshot_publish.check_current_pr(
            repository=REPOSITORY,
            pr_number=PR_NUMBER,
            head_sha=SHA,
            run_id=RUN_ID,
            run_attempt="1",
            runner=superseded,
            env=base_env(),
        )
        self.assertFalse(ok)
        self.assertIn("newer CI run", message)

    def test_cli_recheck_reports_stale_and_valid(self):
        with mock.patch.object(
            screenshot_publish, "check_current_pr", return_value=(True, "current")
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(
                    ["pr-screenshot-recheck", "--pr", "42", "--head-sha", SHA]
                )
        self.assertEqual(code, 0)
        self.assertIn("current", output.getvalue())
        with mock.patch.object(
            screenshot_publish, "check_current_pr", return_value=(False, "stale")
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(
                    ["pr-screenshot-recheck", "--pr", "42", "--head-sha", SHA]
                )
        self.assertEqual(code, 1)
        self.assertIn("::warning::Skipping screenshot publication: stale", output.getvalue())


if __name__ == "__main__":
    unittest.main()
