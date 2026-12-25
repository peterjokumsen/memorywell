from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

from memwell_ci import cli, validation as val

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
REPO = "peterjokumsen/memorywell"


def result(code: int = 0, stdout: str = "", stderr: str = "") -> val.CommandResult:
    return val.CommandResult(code, stdout, stderr)


def snapshot(
    *,
    head: str = SHA_C,
    base: str = SHA_A,
    base_ref: str = "main",
    state: str = "OPEN",
    pr: int = 292,
) -> dict:
    return {
        "number": pr,
        "url": f"https://github.com/{REPO}/pull/{pr}",
        "state": state,
        "isDraft": False,
        "headRefName": "feat/286-agent-validation",
        "headRefOid": head,
        "baseRefName": base_ref,
        "baseRefOid": base,
        "statusCheckRollup": [],
    }


def check(
    name: str,
    *,
    bucket: str = "pass",
    state: str = "SUCCESS",
    link: str = "",
    description: str = "",
    workflow: str = "ci",
) -> dict:
    return {
        "name": name,
        "bucket": bucket,
        "state": state,
        "link": link,
        "description": description,
        "workflow": workflow,
        "event": "pull_request",
    }


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeGh:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], int | None]] = []
        self.snapshots: deque[dict] = deque()
        self.check_batches: deque[list[dict]] = deque()
        self.watch_results: deque[val.CommandResult] = deque()
        self.logs: dict[tuple[str, str], val.CommandResult] = {}
        self.repo_stdout = REPO
        self.default_snapshot = snapshot()
        self.default_checks = [
            check("Required"),
            check("SonarCloud Code Analysis", workflow="SonarCloud"),
            check("Lint & formatting", link="https://example.test/1"),
        ]

    def _pr_view(self) -> val.CommandResult:
        payload = self.snapshots.popleft() if len(self.snapshots) > 1 else (
            self.snapshots[0] if self.snapshots else self.default_snapshot
        )
        return result(0, json.dumps(payload))

    def _pr_checks(self, watch: bool) -> val.CommandResult:
        if watch:
            return self.watch_results.popleft() if self.watch_results else result(0)
        payload = self.check_batches.popleft() if len(self.check_batches) > 1 else (
            self.check_batches[0] if self.check_batches else self.default_checks
        )
        return result(0, json.dumps(payload))

    def _run_view(self, args: list[str]) -> val.CommandResult:
        job_id = args[args.index("--job") + 1] if "--job" in args else ""
        return self.logs.get((args[2], job_id), result(1, "", "log unavailable"))

    def __call__(self, args: list[str], timeout: int | None = None) -> val.CommandResult:
        self.calls.append((list(args), timeout))
        pair = tuple(args[:2])
        if pair == ("pr", "view"):
            return self._pr_view()
        if pair == ("pr", "checks"):
            return self._pr_checks("--watch" in args)
        if pair == ("run", "view"):
            return self._run_view(args)
        if pair == ("repo", "view"):
            return result(0, self.repo_stdout)
        return result(0)


class CommandTests(unittest.TestCase):
    def test_run_command_and_run_gh(self):
        completed = val.run_command(["python3", "-c", "print('ok')"])
        self.assertEqual(completed.returncode, 0)
        self.assertIn("ok", completed.stdout)
        with self.assertRaises(val.ValidationError):
            val.run_command(["definitely-not-a-real-command-xyz"])
        timed_out = val.run_command(
            ["python3", "-c", "import time; time.sleep(0.2)"], timeout=0.01
        )
        self.assertEqual(timed_out.returncode, 124)
        with mock.patch.object(
            val, "run_command", return_value=result(0, "x")
        ) as command:
            self.assertEqual(val.run_gh(["pr", "view", "1"], 5), result(0, "x"))
            command.assert_called_once_with(["gh", "pr", "view", "1"], 5)

    def test_pr_snapshot_and_checks_errors(self):
        fake = FakeGh()
        snap = val.pr_snapshot(fake, 292, REPO)
        self.assertEqual(snap["headRefOid"], SHA_C)
        self.assertIn("--repo", fake.calls[0][0])
        bad_runner = lambda args, timeout=None: result(1, "", "auth failed")
        with self.assertRaisesRegex(val.ValidationError, "gh pr view failed"):
            val.pr_snapshot(bad_runner, 292)
        invalid_json = lambda args, timeout=None: result(0, "not json")
        with self.assertRaisesRegex(val.ValidationError, "invalid JSON"):
            val.pr_snapshot(invalid_json, 292)
        self.assertEqual(
            val.list_checks(
                lambda args, timeout=None: result(1, "", "no checks reported yet"), 1
            ),
            [],
        )
        with self.assertRaisesRegex(val.ValidationError, "gh pr checks failed"):
            val.list_checks(lambda args, timeout=None: result(1, "", "boom"), 1)
        with self.assertRaisesRegex(val.ValidationError, "invalid JSON"):
            val.list_checks(lambda args, timeout=None: result(0, "not json"), 1)
        with self.assertRaisesRegex(val.ValidationError, "unexpected payload"):
            val.list_checks(lambda args, timeout=None: result(0, '{"ok":true}'), 1)
        checks = val.list_checks(
            lambda args, timeout=None: result(0, json.dumps([check("x")])), 1
        )
        self.assertEqual(checks[0]["name"], "x")


class WatchAndDiagnoseTests(unittest.TestCase):
    def test_watch_passed_waits_for_registration(self):
        fake = FakeGh()
        fake.check_batches = deque(
            [
                [],
                [
                    check("Tests (tools)"),
                    check("SonarCloud analysis"),
                    check("Required"),
                    check("SonarCloud Code Analysis"),
                ],
            ]
        )
        fake.watch_results = deque([result(0, "all checks passed")])
        clock = FakeClock()
        outcome = val.watch_pr(
            fake,
            292,
            REPO,
            require_checks=("Tests (tools)",),
            registration_interval=3,
            registration_grace=10,
            clock=clock.clock,
            sleep=clock.sleep,
        )
        self.assertEqual(outcome["status"], "passed")
        self.assertEqual(outcome["exit_code"], 0)
        self.assertEqual(outcome["summary"]["passed"], 4)
        self.assertTrue(clock.sleeps)
        watch_calls = [
            args for args, _ in fake.calls if "--watch" in args and args[:2] == ["pr", "checks"]
        ]
        self.assertEqual(len(watch_calls), 1)
        self.assertIn("--fail-fast", watch_calls[0])
        self.assertTrue(watch_calls[0].index("--watch") < watch_calls[0].index("--fail-fast"))
        self.assertEqual(val.format_watch_text(outcome)[0], "P")
        self.assertIn("passed", val.format_watch_text(outcome))

    def test_watch_registration_timeout_stale_and_closed(self):
        fake = FakeGh()
        fake.check_batches = deque([[]])
        clock = FakeClock()
        with self.assertRaises(val.ChecksNotRegisteredError) as raised:
            val.wait_for_checks_registered(
                fake,
                292,
                REPO,
                snapshot(),
                require_checks=("SonarCloud analysis",),
                grace_seconds=5,
                interval_seconds=2,
                clock=clock.clock,
                sleep=clock.sleep,
            )
        self.assertEqual(raised.exception.exit_code, 6)
        self.assertIn("SonarCloud analysis", str(raised.exception))
        self.assertTrue(clock.sleeps)

        fake = FakeGh()
        fake.check_batches = deque(
            [[check("x")], [check("Required"), check("SonarCloud Code Analysis")]]
        )
        val.wait_for_checks_registered(
            fake, 292, REPO, snapshot(), grace_seconds=5, clock=FakeClock().clock
        )

        for changed, expected in [
            (snapshot(head=SHA_B), val.StaleHeadError),
            (snapshot(base=SHA_B), val.BaseChangedError),
            (snapshot(state="CLOSED"), val.PrClosedError),
        ]:
            fake = FakeGh()
            fake.snapshots = deque([changed])
            fake.check_batches = deque([[]])
            clock = FakeClock()
            with self.assertRaises(expected):
                val.wait_for_checks_registered(
                    fake,
                    292,
                    REPO,
                    snapshot(),
                    grace_seconds=5,
                    clock=clock.clock,
                    sleep=clock.sleep,
                )
        for exception, code in [
            (val.StaleHeadError("x"), 4),
            (val.BaseChangedError("x"), 5),
            (val.PrClosedError("x"), 3),
            (val.ChecksNotRegisteredError("x"), 6),
            (val.AttemptLimitError("x"), 7),
            (val.WatchTimeoutError("x"), 124),
            (val.CancelledError("x"), 130),
        ]:
            self.assertEqual(exception.exit_code, code)

    def test_watch_stops_registration_wait_on_terminal_required_failure(self):
        fake = FakeGh()
        fake.default_checks = [
            check(
                "Required",
                bucket="fail",
                state="FAILURE",
                link="https://github.com/peterjokumsen/memorywell/actions/runs/1/job/2",
            ),
            check("SonarCloud analysis", bucket="skipping", state="SKIPPED"),
            check(
                "Validate Nx workspace",
                bucket="fail",
                state="FAILURE",
                link="https://github.com/peterjokumsen/memorywell/actions/runs/1/job/3",
            ),
        ]
        fake.watch_results = deque([result(1, "Validate Nx workspace failed")])
        clock = FakeClock()
        outcome = val.watch_pr(
            fake,
            292,
            REPO,
            registration_grace=1800,
            clock=clock.clock,
            sleep=clock.sleep,
        )
        self.assertEqual(outcome["status"], "checks-failed")
        self.assertEqual(outcome["exit_code"], 1)
        self.assertEqual(clock.sleeps, [])
        self.assertIn("Validate Nx workspace", val.format_watch_text(outcome))

        for present in (
            check("Required"),
            check("Required", bucket="pending", state="IN_PROGRESS"),
        ):
            fake = FakeGh()
            fake.check_batches = deque([[present]])
            clock = FakeClock()
            with self.assertRaises(val.ChecksNotRegisteredError):
                val.wait_for_checks_registered(
                    fake,
                    292,
                    REPO,
                    snapshot(),
                    grace_seconds=4,
                    interval_seconds=2,
                    clock=clock.clock,
                    sleep=clock.sleep,
                )
            self.assertTrue(clock.sleeps)

        fake = FakeGh()
        fake.check_batches = deque(
            [[check("Required", bucket="skipping", state="SKIPPED")]]
        )
        clock = FakeClock()
        val.wait_for_checks_registered(
            fake,
            292,
            REPO,
            snapshot(),
            grace_seconds=1800,
            clock=clock.clock,
            sleep=clock.sleep,
        )
        self.assertEqual(clock.sleeps, [])

    def test_watch_failure_collects_actionable_redacted_logs(self):
        fake = FakeGh()
        failed_check = check(
            "Tests (tools)",
            bucket="fail",
            state="FAILURE",
            link="https://github.com/peterjokumsen/memorywell/actions/runs/123/job/456",
            description="test failure",
        )
        fake.default_checks = [
            failed_check,
            check("Lint & formatting"),
            check("Required"),
            check("SonarCloud Code Analysis"),
        ]
        fake.watch_results = deque([result(1, "Tests (tools) failed")])
        raw_log = (
            "\x1b[31mFAIL test_something failed\x1b[0m\n"
            "token=abc123secret\n"
            "Authorization: Bearer abcdef.ghij.klmnop\n"
            "##[error]AssertionError: expected 1 received 2\n"
            "AssertionError: expected 1 received 2\n"
            "filler line\n"
            "-----BEGIN RSA PRIVATE KEY-----\nsecret\n-----END RSA PRIVATE KEY-----"
        )
        fake.logs[("123", "456")] = result(0, raw_log)
        outcome = val.watch_pr(fake, 292, REPO)
        self.assertEqual(outcome["status"], "checks-failed")
        self.assertEqual(outcome["exit_code"], 1)
        diagnostic = outcome["diagnostic"]
        self.assertEqual(diagnostic["summary"]["failed"], 1)
        self.assertEqual(len(diagnostic["failures"]), 1)
        failure = diagnostic["failures"][0]
        self.assertTrue(failure["logRetrieved"])
        self.assertTrue(failure["errorLines"])
        joined = json.dumps(diagnostic)
        self.assertNotIn("abc123secret", joined)
        self.assertNotIn("abcdef.ghij.klmnop", joined)
        self.assertNotIn("PRIVATE KEY", joined)
        self.assertIn("[REDACTED]", joined)
        self.assertIn("AssertionError", joined)
        text = val.format_watch_text(outcome)
        self.assertIn("checks-failed", text)
        self.assertIn("Tests (tools)", text)
        self.assertIn("failed=1", text)
        self.assertTrue(any(args[:2] == ["run", "view"] for args, _ in fake.calls))

        no_diag = val.watch_pr(
            FakeGhWatchFail(), 292, REPO, diagnose_on_failure=False
        )
        self.assertIsNone(no_diag["diagnostic"])
        self.assertIn("watch output", val.format_watch_text(no_diag))

    def test_watch_stale_base_closed_timeout_cancel(self):
        cases = [
            (snapshot(head=SHA_B), val.StaleHeadError),
            (snapshot(base=SHA_B), val.BaseChangedError),
            (snapshot(state="CLOSED"), val.PrClosedError),
        ]
        for changed, expected in cases:
            fake = FakeGh()
            fake.snapshots = deque([snapshot(), snapshot(), changed])
            fake.watch_results = deque([result(0)])
            with self.assertRaises(expected):
                val.watch_pr(fake, 292, REPO)
        fake = FakeGh()
        fake.snapshots = deque([snapshot(state="CLOSED")])
        with self.assertRaises(val.PrClosedError):
            val.watch_pr(fake, 292, REPO)

        fake = FakeGh()
        fake.watch_results = deque([result(124, "", "timed out")])
        with self.assertRaises(val.WatchTimeoutError) as timeout_error:
            val.watch_pr(fake, 292, REPO)
        self.assertEqual(timeout_error.exception.exit_code, 124)

        fake = FakeGh()
        fake.watch_results = deque([result(130, "", "cancelled")])
        with self.assertRaises(val.CancelledError) as cancelled:
            val.watch_pr(fake, 292, REPO)
        self.assertEqual(cancelled.exception.exit_code, 130)

        fake = FakeGh()
        with self.assertRaises(val.WatchTimeoutError):
            val.watch_pr(fake, 292, REPO, timeout=0)

    def test_diagnose_external_log_missing_and_stale(self):
        fake = FakeGh()
        sonar = check(
            "SonarCloud Code Analysis",
            bucket="fail",
            state="FAILURE",
            link="https://sonarcloud.io/project/issues?id=x",
            description="Quality Gate failed: 2 new issues",
        )
        missing_link = check(
            "Tests (web)",
            bucket="fail",
            state="FAILURE",
            link="https://github.com/o/r/actions/runs/99/job/1",
        )
        fake.default_checks = [sonar, missing_link, check("passed")]
        diag = val.diagnose_pr(fake, 292, REPO)
        self.assertEqual(len(diag["failures"]), 2)
        self.assertIn("inspect the check link", diag["failures"][0]["note"])
        self.assertIn("Quality Gate failed", diag["failures"][0]["description"])
        self.assertFalse(diag["failures"][1]["logRetrieved"])
        self.assertIn("log unavailable", diag["failures"][1]["note"])

        fake = FakeGh()
        fake.default_checks = [check("all good")]
        diag = val.diagnose_pr(fake, 292, REPO)
        self.assertEqual(diag["failures"], [])
        self.assertEqual(diag["summary"]["passed"], 1)

        fake = FakeGh()
        fake.snapshots = deque([snapshot(), snapshot(head=SHA_B)])
        fake.default_checks = [check("failed", bucket="fail", state="FAILURE")]
        with self.assertRaises(val.StaleHeadError):
            val.diagnose_pr(fake, 292, REPO)

    def test_watch_required_only_and_diagnostic_helpers(self):
        fake = FakeGh()
        fake.watch_results = deque([result(0)])
        val.watch_pr(fake, 292, REPO, required_only=True)
        watch = [args for args, _ in fake.calls if "--watch" in args][0]
        self.assertIn("--required", watch)
        self.assertIn("[REDACTED]", val.sanitize_text("password=hunter2"))
        self.assertIn("truncated", val.sanitize_text("x" * 100, 40))
        lines = val.extract_error_lines(
            "line one\nERROR: bad\nERROR: bad\nfailed call\nexit code 1\n", max_lines=2
        )
        self.assertEqual(len(lines), 2)
        diagnostic = {
            "pr": 1,
            "headSha": SHA_A,
            "baseRefName": "main",
            "baseSha": SHA_B,
            "summary": {"failed": 1, "passed": 0, "pending": 0},
            "failures": [
                {
                    "name": "Tests",
                    "link": "https://example.test",
                    "errorLines": ["ERROR: bad"],
                    "note": "note",
                }
            ],
        }
        text = val.format_diagnostic_text(diagnostic)
        self.assertIn("failed=1", text)
        self.assertIn("ERROR: bad", text)
        self.assertIn("note", text)

    def test_required_checks_must_register_and_be_successful(self):
        self.assertEqual(
            val.DEFAULT_REQUIRED_CHECKS,
            ("Required", "SonarCloud Code Analysis"),
        )
        self.assertEqual(
            val._required_names(("Extra",)),
            ("Required", "SonarCloud Code Analysis", "Extra"),
        )
        for bad_name, bad_bucket, bad_state in (
            ("Required", "skipping", "SKIPPED"),
            ("Required", "pending", "NEUTRAL"),
            ("SonarCloud Code Analysis", "skipping", "SKIPPED"),
        ):
            bad_check = check(bad_name, bucket=bad_bucket, state=bad_state)
            other = (
                check("SonarCloud Code Analysis")
                if bad_name == "Required"
                else check("Required")
            )
            fake = FakeGh()
            fake.check_batches = deque([
                [check("Required"), check("SonarCloud Code Analysis")],
                [bad_check, other, check("Lint & formatting")],
            ])
            fake.watch_results = deque([result(0)])
            outcome = val.watch_pr(
                fake,
                292,
                REPO,
                registration_grace=0,
                clock=FakeClock().clock,
                sleep=FakeClock().sleep,
            )
            self.assertEqual(outcome["status"], "checks-failed")
            self.assertEqual(outcome["exit_code"], 1)
            self.assertTrue(outcome["requiredFailures"])
            self.assertIn(bad_check["name"], val.format_watch_text(outcome))

        # A watch result of 0 must not hide required checks missing after watch.
        fake = FakeGh()
        fake.check_batches = deque([
            [check("Required"), check("SonarCloud Code Analysis")],
            [check("Lint & formatting")],
        ])
        fake.watch_results = deque([result(0)])
        with self.assertRaises(val.ChecksNotRegisteredError):
            val.watch_pr(
                fake,
                292,
                REPO,
                registration_grace=0,
                clock=FakeClock().clock,
                sleep=FakeClock().sleep,
            )

        # A skipped required aggregate is surfaced by diagnostics too.
        fake = FakeGh()
        fake.default_checks = [
            check("Required", bucket="skipping", state="SKIPPED"),
            check("SonarCloud Code Analysis"),
        ]
        diagnostic = val.diagnose_pr(fake, 292, REPO)
        self.assertEqual(len(diagnostic["failures"]), 1)
        self.assertIn("not SUCCESS", diagnostic["failures"][0]["note"])


class FakeGhWatchFail(FakeGh):
    def __init__(self) -> None:
        super().__init__()
        self.watch_results = deque([result(1, "watch output failure")])
        self.default_checks = [
            check("failed", bucket="fail", state="FAILURE"),
            check("Required"),
            check("SonarCloud Code Analysis"),
        ]


class AttemptTests(unittest.TestCase):
    def test_record_limit_across_commits_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "attempts.json"
            self.assertEqual(val.attempts_status(state_file, REPO, 286)["remaining"], 3)
            first = val.record_attempt(state_file, REPO, 286, SHA_A, "failed", "first try")
            self.assertEqual((first["used"], first["remaining"]), (1, 2))
            val.record_attempt(state_file, REPO, 286, SHA_B, "handover", "session handover")
            third = val.record_attempt(state_file, REPO, 286, SHA_C, "failed", "token=secret")
            self.assertTrue(third["exhausted"])
            self.assertNotIn("secret", third["attempts"][-1]["note"])
            self.assertIn("[REDACTED]", third["attempts"][-1]["note"])
            with self.assertRaises(val.AttemptLimitError) as limited:
                val.record_attempt(state_file, REPO, 286, SHA_C, "failed")
            self.assertEqual(limited.exception.exit_code, 7)
            # Different PRs have independent budgets.
            self.assertEqual(val.attempts_status(state_file, REPO, 287)["used"], 0)
            saved = json.loads(state_file.read_text())
            self.assertEqual(saved["schemaVersion"], 1)

    def test_record_validation_errors_and_default_state_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "attempts.json"
            with self.assertRaises(val.ValidationError):
                val.record_attempt(state_file, REPO, 286, "bad-sha", "failed")
            with self.assertRaises(val.ValidationError):
                val.record_attempt(state_file, REPO, 286, SHA_A, "Bad Outcome!")
            state_file.write_text("not json")
            with self.assertRaisesRegex(val.ValidationError, "Could not read"):
                val.attempts_status(state_file, REPO, 286)
            state_file.write_text('{"schemaVersion": 99, "prs": {}}')
            with self.assertRaisesRegex(val.ValidationError, "unsupported format"):
                val.attempts_status(state_file, REPO, 286)
            with mock.patch.dict(os.environ, {"MEMWELL_CI_STATE_FILE": str(state_file)}):
                self.assertEqual(val._default_state_file(), state_file)
            completed = mock.Mock(returncode=0, stdout=".git\n")
            with mock.patch.object(val.subprocess, "run", return_value=completed):
                with mock.patch.dict(os.environ, {}, clear=True):
                    self.assertEqual(
                        val._default_state_file(),
                        (Path.cwd() / ".git" / "memorywell-ci" / "attempts.json").resolve(),
                    )
            with mock.patch.object(
                val.subprocess, "run", side_effect=OSError("no git")
            ):
                with mock.patch.dict(os.environ, {}, clear=True):
                    self.assertEqual(
                        val._default_state_file(), Path.cwd() / ".memorywell-ci" / "attempts.json"
                    )

    def test_resolve_repo(self):
        fake = FakeGh()
        self.assertEqual(val._resolve_repo(fake, "owner/repo"), "owner/repo")
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "env/repo"}):
            self.assertEqual(val._resolve_repo(fake, None), "env/repo")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(val._resolve_repo(fake, None), REPO)
            fake.repo_stdout = ""
            fake.default_snapshot = snapshot()
            fake.check_batches = deque([])
            no_repo = lambda args, timeout=None: result(1, "", "no repo")
            with self.assertRaisesRegex(val.ValidationError, "Could not resolve"):
                val._resolve_repo(no_repo, None)


class ValidationCliTests(unittest.TestCase):
    def test_pr_watch_cli_json_and_exit_codes(self):
        fake = FakeGh()
        fake.watch_results = deque([result(0)])
        with mock.patch.object(val, "run_gh", fake):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(["pr-watch", "--pr", "292", "--repo", REPO, "--json"])
            self.assertEqual(code, 0)
            parsed = json.loads(stdout.getvalue())
            self.assertEqual(parsed["status"], "passed")
        with mock.patch.object(val, "run_gh", FakeGhWatchFail()):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(["pr-watch", "--pr", "292", "--repo", REPO])
            self.assertEqual(code, 1)
            self.assertIn("checks-failed", stdout.getvalue())
        with mock.patch.object(val, "watch_pr", side_effect=KeyboardInterrupt):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(val._cmd_pr_watch(type("A", (), {
                    "pr": 1, "repo": None, "timeout": 1, "registration_grace": 1,
                    "interval": 1, "require_check": [], "required_only": False,
                    "no_diagnose": False, "max_log_chars": 10, "json": False,
                })()), 130)
        with mock.patch.object(val, "watch_pr", side_effect=val.StaleHeadError("stale")):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(cli.main(["pr-watch", "--pr", "292", "--repo", REPO]), 4)
            self.assertIn("stale", stderr.getvalue())

    def test_pr_diagnose_cli_and_errors(self):
        fake = FakeGh()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "diag.json"
            with mock.patch.object(val, "run_gh", fake):
                code = cli.main(
                    ["pr-diagnose", "--pr", "292", "--repo", REPO, "--output", str(output)]
                )
            self.assertEqual(code, 0)
            parsed = json.loads(output.read_text())
            self.assertEqual(parsed["pr"], 292)
        with mock.patch.object(val, "run_gh", FakeGhWatchFail()):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(["pr-diagnose", "--pr", "292", "--repo", REPO])
            self.assertEqual(code, 0)
            self.assertIn("failures", stdout.getvalue())
        with mock.patch.object(val, "diagnose_pr", side_effect=KeyboardInterrupt):
            self.assertEqual(val._cmd_pr_diagnose(type("A", (), {
                "pr": 1, "repo": None, "max_log_chars": 10, "max_total_chars": 20,
                "output": None,
            })()), 130)

    def test_attempts_cli_status_record_and_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "attempts.json"
            with mock.patch.object(val, "run_gh", FakeGh()):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    code = cli.main([
                        "attempts", "status", "--pr", "286", "--repo", REPO,
                        "--state-file", str(state_file),
                    ])
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(stdout.getvalue())["remaining"], 3)
                for _ in range(3):
                    stdout = io.StringIO()
                    with contextlib.redirect_stdout(stdout):
                        code = cli.main([
                            "attempts", "record", "--pr", "286", "--repo", REPO,
                            "--head-sha", SHA_A, "--outcome", "failed",
                            "--state-file", str(state_file),
                        ])
                    self.assertEqual(code, 0)
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    code = cli.main([
                        "attempts", "record", "--pr", "286", "--repo", REPO,
                        "--head-sha", SHA_A, "--outcome", "failed",
                        "--state-file", str(state_file),
                    ])
                self.assertEqual(code, 7)
                self.assertIn("attempt limit", stderr.getvalue().lower())

    def test_parser_lists_commands_and_help_module(self):
        parser = cli.build_parser()
        self.assertIsNotNone(parser)
        import runpy
        import sys

        with mock.patch.object(sys, "argv", ["memwell_ci", "--help"]):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_module("memwell_ci", run_name="__main__")
        self.assertEqual(raised.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
