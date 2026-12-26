from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memwell_ci import distributed

ROOT = Path(__file__).resolve().parents[3]
SHA = "a" * 40
BASE = "b" * 40


class FakeRunner:
    def __init__(self, responses=None, side_effects=None):
        self.calls: list[tuple[list[str], dict[str, str], Path]] = []
        self.responses = responses or {}
        self.side_effects = side_effects or []

    def __call__(self, args, env, cwd):
        self.calls.append((list(args), dict(env), Path(cwd)))
        for effect in self.side_effects:
            result = effect(args, env, cwd)
            if result is not None:
                return result
        joined = " ".join(args)
        for key, result in self.responses.items():
            if key in joined:
                return result
        return distributed.CommandResult(0, "")


def snapshot_env(**extra):
    env = {
        "NX_CLOUD_ACCESS_TOKEN": "read-token",
    }
    env.update(extra)
    return env


class DistributedConfigTests(unittest.TestCase):
    def test_worker_templates_are_bounded_and_polyglot(self):
        config = ROOT / ".nx/pipelines/ci.yaml"
        self.assertTrue(config.is_file())
        pilot = distributed.parse_worker_template_counts(config, "pilot")
        self.assertEqual(pilot["kind"], "dynamic")
        self.assertEqual(pilot["counts"], {"small": 1, "medium": 2, "large": 3})
        self.assertEqual(pilot["maxWorkers"], 3)
        benchmark = distributed.parse_worker_template_counts(config, "benchmark-2")
        self.assertEqual(benchmark["kind"], "fixed")
        self.assertEqual(benchmark["maxWorkers"], 2)
        missing = distributed.parse_worker_template_counts(config, "missing")
        self.assertEqual(missing["kind"], "unknown")
        self.assertIsNone(missing["maxWorkers"])
        text = config.read_text()
        for expected in [
            "ubuntu24.04-node24.22-v3",
            "docker_linux_amd64/medium",
            "PNPM_VERSION",
            "PYTHON_VERSION",
            "BICEP_VERSION",
            "GO_VERSION",
            "install-node-modules",
            "stop-after:",
            "fail-after: 0",
            "self-healing" if False else "benchmark-4",
            '"${GO_ROOT}/bin/go" version',
            'PATH=${GO_ROOT}/bin:${HOME}/.local/bin:${PATH}',
            ".github/toolchains/uv-version",
            "uv sync --frozen --all-packages --all-groups",
            "test \"$(pnpm --version)\" = \"${PNPM_VERSION}\"",
            ".github/toolchains/ruff-version",
            ".github/toolchains/complexipy-version",
            "tools/ci-cli/requirements-dev.txt",
            "--require-hashes",
            '"$HOME/.local/bin/ruff" --version',
            '"$HOME/.local/bin/complexipy" --version',
        ]:
            self.assertIn(expected, text)
        self.assertNotIn('${GO_ROOT}/go/bin/go', text)
        self.assertNotIn("WORKSPACE_IMAGE", text)
        self.assertNotIn("DOCKERFILE", text)
        self.assertNotIn("self-healing", text)
        self.assertNotIn("fix-tasks", text)
        self.assertNotIn("auto-apply", text)

    def test_clean_generated_outputs_removes_only_generated_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in [
                "coverage/a.xml",
                "dist/out.txt",
                ".cache/native-federation/app/x",
                "backends/core/memorywell_core/__pycache__/x.pyc",
                "backends/bff/.pytest_cache/v/cache/nodeids",
                "backends/bff/memorywell_bff/__pycache__/x.pyc",
                "backends/core/memorywell_core/source.py",
                "backends/core/node_modules/__pycache__/keep.txt",
            ]:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x")
            removed = distributed.clean_generated_outputs(root)
            self.assertIn("coverage", removed)
            self.assertIn("dist", removed)
            self.assertFalse((root / "coverage").exists())
            self.assertFalse((root / "dist").exists())
            self.assertFalse(
                (root / "backends/core/memorywell_core/__pycache__").exists()
            )
            self.assertFalse((root / "backends/bff/.pytest_cache").exists())
            self.assertTrue((root / "backends/core/memorywell_core/source.py").is_file())
            self.assertTrue(
                (root / "backends/core/node_modules/__pycache__/keep.txt").is_file()
            )


class NxValidateTests(unittest.TestCase):
    def run_validate(self, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config_dir = root / ".nx" / "pipelines"
        config_dir.mkdir(parents=True)
        (config_dir / "ci.yaml").write_text(
            (ROOT / ".nx/pipelines/ci.yaml").read_text(encoding="utf-8")
        )
        report_dir = root / "ci-reports"
        cleaner_calls = []

        def cleaner(path: Path) -> list[str]:
            cleaner_calls.append(Path(path))
            return []

        runtime_kwargs = {"clean_outputs": kwargs.pop("clean_outputs", cleaner)}
        for key in ("runner", "now"):
            if key in kwargs:
                runtime_kwargs[key] = kwargs.pop(key)
        defaults = {
            "mode": "affected",
            "base": BASE,
            "head": SHA,
            "targets": ["lint", "build", "test:coverage"],
            "parallel": 2,
            "report_dir": report_dir,
            "root": root,
            "env": snapshot_env(),
            "runtime": distributed.ValidationRuntime(**runtime_kwargs),
        }
        defaults.update(kwargs)
        meta = distributed.run_nx_validate(**defaults)
        self.assertEqual(cleaner_calls, cleaner_calls)
        return meta, report_dir, cleaner_calls

    def test_default_local_execution_does_not_start_workers(self):
        runner = FakeRunner()
        meta, report_dir, cleaner_calls = self.run_validate(runner=runner)
        self.assertEqual(meta["executionMode"], "local")
        self.assertEqual(meta["cloudState"], "enabled")
        self.assertFalse(meta["distributedAttempted"])
        self.assertEqual(meta["exitCode"], 0)
        self.assertEqual(len(runner.calls), 1)
        args, env, _ = runner.calls[0]
        self.assertEqual(args[:3], ["pnpm", "exec", "nx"])
        self.assertIn("affected", args)
        self.assertIn(f"--base={BASE}", args)
        self.assertIn(f"--head={SHA}", args)
        self.assertIn("--parallel=2", args)
        self.assertNotIn("--skip-nx-cache", args)
        self.assertEqual(env["NX_PROFILE"], str((report_dir / "nx-profile.json").resolve()))
        self.assertEqual(env["NX_CLOUD_METRICS_DIRECTORY"], str((report_dir / "nx-metrics").resolve()))
        self.assertEqual(cleaner_calls, [])
        self.assertTrue((report_dir / "nx-exec.json").is_file())
        self.assertEqual((report_dir / "nx-exit-code.txt").read_text().strip(), "0")

    def test_no_cloud_and_fresh_skip_workers_and_cover_all_modes(self):
        runner = FakeRunner()
        meta, report_dir, _ = self.run_validate(
            runner=runner,
            env=snapshot_env(NX_NO_CLOUD="true"),
            distribute=True,
            worker_template="pilot",
        )
        self.assertEqual(meta["executionMode"], "no-cloud")
        self.assertEqual(meta["cloudState"], "disabled")
        self.assertFalse(meta["distributedAttempted"])
        self.assertEqual(len(runner.calls), 1)
        args, env, _ = runner.calls[0]
        self.assertNotIn("--skip-nx-cache", args)
        self.assertEqual(env.get("NX_NO_CLOUD"), "true")
        self.assertTrue((report_dir / "nx-exec.json").is_file())

        fresh_runner = FakeRunner()
        fresh_meta, fresh_dir, _ = self.run_validate(
            runner=fresh_runner,
            distribute=True,
            fresh=True,
        )
        self.assertEqual(fresh_meta["executionMode"], "local")
        self.assertEqual(fresh_meta["cloudState"], "bypassed")
        self.assertEqual(fresh_meta["executionReason"], "Fresh validation requested; Nx cache and distributed workers bypassed.")
        args, env, _ = fresh_runner.calls[0]
        self.assertIn("--skip-nx-cache", args)
        self.assertEqual(env.get("NX_NO_CLOUD"), "true")
        self.assertFalse(fresh_meta["distributedAttempted"])

        no_token_runner = FakeRunner()
        no_token_meta, _, _ = self.run_validate(
            runner=no_token_runner,
            env={},
            distribute=True,
        )
        self.assertEqual(no_token_meta["executionMode"], "no-cloud")
        self.assertEqual(no_token_meta["cloudState"], "unavailable")
        self.assertFalse(no_token_meta["distributedAttempted"])
        _, env, _ = no_token_runner.calls[0]
        self.assertEqual(env.get("NX_NO_CLOUD"), "true")

    def test_local_cloud_failure_circuit_breaker_retries_once_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            github_env = Path(tmp) / "github-env"
            github_env.write_text("")

            def cloud_failure_effect(args, env, cwd):
                if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                    if env.get("NX_NO_CLOUD") != "true":
                        return distributed.CommandResult(
                            1, "Nx Cloud: HTTP 503 service unavailable"
                        )
                    return distributed.CommandResult(0, "Successfully ran target")
                return None

            runner = FakeRunner(side_effects=[cloud_failure_effect])
            with mock.patch.dict(os.environ, {"GITHUB_ENV": str(github_env)}):
                meta, _, _ = self.run_validate(runner=runner, env=snapshot_env())
            self.assertEqual(meta["executionMode"], "local-fallback")
            self.assertEqual(meta["cloudState"], "cloud-outage")
            self.assertEqual(meta["exitCode"], 0)
            self.assertTrue(meta["fallback"]["used"])
            self.assertEqual(meta["fallback"]["classification"], "cloud-outage")
            self.assertTrue(meta["fallback"]["retriedLocally"])
            nx_calls = [
                call for call in runner.calls if call[0][:3] == ["pnpm", "exec", "nx"]
            ]
            self.assertEqual(len(nx_calls), 2)
            self.assertNotEqual(nx_calls[0][1].get("NX_NO_CLOUD"), "true")
            self.assertEqual(nx_calls[1][1].get("NX_NO_CLOUD"), "true")
            self.assertIn("NX_NO_CLOUD=true", github_env.read_text())
            self.assertEqual(
                [item["mode"] for item in meta["attempts"]],
                ["local", "local-fallback"],
            )

            def failing_retry_effect(args, env, cwd):
                if env.get("NX_NO_CLOUD") != "true":
                    return distributed.CommandResult(
                        1, "Nx Cloud: HTTP 503 service unavailable"
                    )
                return distributed.CommandResult(1, "task failed after fallback")

            failing_retry = FakeRunner(side_effects=[failing_retry_effect])
            with mock.patch.dict(os.environ, {"GITHUB_ENV": str(github_env)}):
                failed_meta, _, _ = self.run_validate(
                    runner=failing_retry, env=snapshot_env()
                )
            self.assertEqual(failed_meta["exitCode"], 1)
            self.assertEqual(failed_meta["executionMode"], "local-fallback")
            self.assertTrue(failed_meta["fallback"]["retriedLocally"])
            self.assertEqual(len(failing_retry.calls), 2)

    def test_local_cloud_failure_on_success_records_fallback_without_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            github_env = Path(tmp) / "github-env"
            github_env.write_text("")
            runner = FakeRunner(
                responses={
                    "affected": distributed.CommandResult(
                        0, "Nx Cloud encountered problems: HTTP 401 unauthorized"
                    )
                }
            )
            with mock.patch.dict(os.environ, {"GITHUB_ENV": str(github_env)}):
                meta, _, _ = self.run_validate(runner=runner, env=snapshot_env())
            self.assertEqual(meta["executionMode"], "local")
            self.assertEqual(meta["cloudState"], "auth-failed")
            self.assertEqual(meta["exitCode"], 0)
            self.assertTrue(meta["fallback"]["used"])
            self.assertEqual(meta["fallback"]["classification"], "auth-failed")
            self.assertFalse(meta["fallback"]["retriedLocally"])
            self.assertEqual(len(runner.calls), 1)
            self.assertIn("NX_NO_CLOUD=true", github_env.read_text())

    def test_local_cloud_failure_with_task_failure_preserves_failure_without_retry(self):
        def task_failure_effect(args, env, cwd):
            if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                report_dir = Path(cwd) / "ci-reports"
                report_dir.mkdir(parents=True, exist_ok=True)
                (report_dir / "nx-profile.json").write_text(
                    json.dumps(
                        [
                            {
                                "name": "web:test:coverage",
                                "ph": "X",
                                "dur": 1000,
                                "args": {
                                    "target": {"project": "web", "target": "test:coverage"},
                                    "status": "failure",
                                },
                            }
                        ]
                    )
                )
                return distributed.CommandResult(
                    1, "Nx Cloud: HTTP 401 unauthorized\nweb:test:coverage failed"
                )
            return None

        with tempfile.TemporaryDirectory() as tmp:
            github_env = Path(tmp) / "github-env"
            github_env.write_text("")
            runner = FakeRunner(side_effects=[task_failure_effect])
            with mock.patch.dict(os.environ, {"GITHUB_ENV": str(github_env)}):
                meta, _, _ = self.run_validate(runner=runner, env=snapshot_env())
            self.assertEqual(meta["executionMode"], "local")
            self.assertEqual(meta["exitCode"], 1)
            self.assertEqual(meta["cloudState"], "auth-failed")
            self.assertTrue(meta["fallback"]["used"])
            self.assertFalse(meta["fallback"]["retriedLocally"])
            nx_calls = [
                call for call in runner.calls if call[0][:3] == ["pnpm", "exec", "nx"]
            ]
            self.assertEqual(len(nx_calls), 1)

    def test_distributed_success_starts_runs_and_stops_workers(self):
        runner = FakeRunner()
        meta, report_dir, _ = self.run_validate(
            runner=runner,
            distribute=True,
            worker_template="benchmark-2",
        )
        self.assertEqual(meta["executionMode"], "distributed")
        self.assertEqual(meta["cloudState"], "enabled")
        self.assertTrue(meta["distributedAttempted"])
        self.assertTrue(meta["workers"]["started"])
        self.assertTrue(meta["workers"]["cleanupAttempted"])
        self.assertTrue(meta["workers"]["cleanupSucceeded"])
        self.assertEqual(meta["workers"]["stopReason"], "completed")
        self.assertEqual(meta["workerCounts"]["maxWorkers"], 2)
        commands = [call[0] for call in runner.calls]
        self.assertEqual(
            commands[0][:6],
            ["pnpm", "exec", "nx-cloud", "start-workers", "--workers", "benchmark-2"],
        )
        self.assertNotIn("--forward-vars", commands[0])
        self.assertNotIn("WORKSPACE_IMAGE", commands[0])
        self.assertEqual(commands[1][:3], ["pnpm", "exec", "nx"])
        self.assertNotIn("--parallel=2", commands[1])
        self.assertEqual(commands[2], ["pnpm", "exec", "nx-cloud", "stop-all-workers"])
        self.assertIn("cleanup", commands[3])
        self.assertEqual(meta["exitCode"], 0)
        self.assertEqual(report_dir.joinpath("nx-exec.json").is_file(), True)

    def test_worker_start_quota_failure_falls_back_cleanly_and_preserves_fallback_failure(self):
        runner = FakeRunner(
            responses={"start-workers": distributed.CommandResult(1, "no credits left for workspace")}
        )
        meta, report_dir, cleaner_calls = self.run_validate(
            runner=runner,
            distribute=True,
            worker_template="pilot",
        )
        self.assertEqual(meta["executionMode"], "local-fallback")
        self.assertEqual(meta["cloudState"], "quota-exhausted")
        self.assertTrue(meta["fallback"]["used"])
        self.assertEqual(meta["fallback"]["classification"], "quota-exhausted")
        self.assertFalse(meta["workers"]["started"])
        self.assertTrue(meta["workers"]["cleanupAttempted"])
        self.assertEqual(len(cleaner_calls), 1)
        nx_calls = [call for call in runner.calls if call[0][:3] == ["pnpm", "exec", "nx"]]
        self.assertEqual(len(nx_calls), 1)
        args, env, _ = nx_calls[0]
        self.assertIn("--skip-nx-cache", args)
        self.assertEqual(env.get("NX_NO_CLOUD"), "true")
        self.assertEqual(meta["exitCode"], 0)
        attempt_modes = [item["mode"] for item in meta["attempts"]]
        self.assertEqual(attempt_modes, ["worker-start", "local-fallback"])

        # Fallback task failure must remain a failure.
        def failing_nx(args, env, cwd):
            if "nx-cloud" in " ".join(args):
                return distributed.CommandResult(1, "no credits left for workspace")
            return distributed.CommandResult(1, "task failed in fallback")

        meta_failed = distributed.run_nx_validate(
            mode="affected",
            base=BASE,
            head=SHA,
            targets=["lint"],
            parallel=2,
            report_dir=report_dir,
            root=Path(report_dir).parent,
            env=snapshot_env(),
            distribute=True,
            runtime=distributed.ValidationRuntime(
                runner=FakeRunner(side_effects=[failing_nx]),
                clean_outputs=lambda root: [],
            ),
        )
        self.assertEqual(meta_failed["executionMode"], "local-fallback")
        self.assertEqual(meta_failed["exitCode"], 1)

    def test_worker_start_auth_and_generic_start_failure_classification(self):
        auth = FakeRunner(
            responses={"start-workers": distributed.CommandResult(1, "HTTP 401 unauthorized")}
        )
        meta, _, _ = self.run_validate(runner=auth, distribute=True)
        self.assertEqual(meta["cloudState"], "auth-failed")
        self.assertTrue(meta["fallback"]["used"])
        generic = FakeRunner(
            responses={"start-workers": distributed.CommandResult(1, "unexpected startup error")}
        )
        meta_generic, _, _ = self.run_validate(runner=generic, distribute=True)
        self.assertEqual(meta_generic["cloudState"], "worker-startup-failed")
        self.assertTrue(meta_generic["fallback"]["used"])

    def test_distributed_task_failure_is_never_retried_locally(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_dir = root / ".nx" / "pipelines"
            config_dir.mkdir(parents=True)
            (config_dir / "ci.yaml").write_text(
                (ROOT / ".nx/pipelines/ci.yaml").read_text(encoding="utf-8")
            )
            report_dir = root / "ci-reports"
            report_dir.mkdir()

            def write_profile_effect(args, env, cwd):
                if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                    (report_dir / "nx-profile.json").write_text(
                        json.dumps(
                            [
                                {
                                    "name": "web:test:coverage",
                                    "ph": "X",
                                    "dur": 1000,
                                    "args": {
                                        "target": {"project": "web", "target": "test:coverage"},
                                        "status": "failure",
                                    },
                                }
                            ]
                        )
                    )
                    return distributed.CommandResult(1, "Running targets failed")
                return None

            runner = FakeRunner(side_effects=[write_profile_effect])
            cleaner_calls = []
            meta = distributed.run_nx_validate(
                mode="affected",
                base=BASE,
                head=SHA,
                targets=["lint", "build", "test:coverage"],
                parallel=2,
                report_dir=report_dir,
                root=root,
                env=snapshot_env(),
                distribute=True,
                runtime=distributed.ValidationRuntime(
                    runner=runner,
                    clean_outputs=lambda path: cleaner_calls.append(path) or [],
                ),
            )
            self.assertEqual(meta["executionMode"], "distributed")
            self.assertEqual(meta["exitCode"], 1)
            self.assertTrue(meta["fallback"]["used"] is False)
            self.assertEqual(meta["fallback"]["classification"], "task-failure")
            self.assertEqual(meta["fallback"]["failedTasks"], ["web:test:coverage"])
            self.assertEqual(cleaner_calls, [])
            nx_runs = [
                call
                for call in runner.calls
                if call[0][:3] == ["pnpm", "exec", "nx"] and "affected" in call[0]
            ]
            self.assertEqual(len(nx_runs), 1)
            self.assertTrue(meta["workers"]["cleanupAttempted"])

    def test_distributed_outage_falls_back_and_ambiguous_failure_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"

            def outage_effect(args, env, cwd):
                if args[:3] == ["pnpm", "exec", "nx"] and (
                    "affected" in args or "run-many" in args
                ):
                    return distributed.CommandResult(
                        1, "Nx Cloud encountered problems: connect ECONNREFUSED"
                    )
                return None

            cleaner_calls = []
            outage_runner = FakeRunner(side_effects=[outage_effect])
            meta = distributed.run_nx_validate(
                mode="full",
                base="",
                head=SHA,
                targets=["lint", "build", "test:coverage"],
                parallel=2,
                report_dir=report_dir,
                root=root,
                env=snapshot_env(),
                distribute=True,
                runtime=distributed.ValidationRuntime(
                    runner=outage_runner,
                    clean_outputs=lambda path: cleaner_calls.append(path) or [],
                ),
            )
            self.assertEqual(meta["executionMode"], "local-fallback")
            self.assertEqual(meta["cloudState"], "cloud-outage")
            self.assertEqual(len(cleaner_calls), 1)
            nx_runs = [
                call
                for call in outage_runner.calls
                if call[0][:3] == ["pnpm", "exec", "nx"] and "run-many" in call[0]
            ]
            self.assertEqual(len(nx_runs), 2)
            self.assertIn("--skip-nx-cache", nx_runs[1][0])
            self.assertEqual(nx_runs[1][1].get("NX_NO_CLOUD"), "true")

            def ambiguous_effect(args, env, cwd):
                if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                    return distributed.CommandResult(1, "some unknown failure without task records")
                return None

            cleaner_calls.clear()
            ambiguous = distributed.run_nx_validate(
                mode="affected",
                base=BASE,
                head=SHA,
                targets=["lint"],
                parallel=2,
                report_dir=report_dir,
                root=root,
                env=snapshot_env(),
                distribute=True,
                runtime=distributed.ValidationRuntime(
                    runner=FakeRunner(side_effects=[ambiguous_effect]),
                    clean_outputs=lambda path: cleaner_calls.append(path) or [],
                ),
            )
            self.assertEqual(ambiguous["executionMode"], "distributed")
            self.assertEqual(ambiguous["exitCode"], 1)
            self.assertFalse(ambiguous["fallback"]["used"])
            self.assertEqual(ambiguous["fallback"]["classification"], "unclassified-failure")
            self.assertEqual(cleaner_calls, [])

    def test_cancellation_stops_workers_and_cleanup_is_best_effort(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "ci-reports"
            calls = []

            def cancel_effect(args, env, cwd):
                calls.append(list(args))
                if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                    raise KeyboardInterrupt("cancelled")
                return None

            with self.assertRaises(KeyboardInterrupt):
                distributed.run_nx_validate(
                    mode="affected",
                    base=BASE,
                    head=SHA,
                    targets=["lint"],
                    parallel=2,
                    report_dir=report_dir,
                    root=root,
                    env=snapshot_env(),
                    distribute=True,
                    runtime=distributed.ValidationRuntime(
                        runner=FakeRunner(side_effects=[cancel_effect])
                    ),
                )
            self.assertTrue(any("stop-all-workers" in call for call in calls))
            meta = json.loads((report_dir / "nx-exec.json").read_text())
            self.assertEqual(meta["workers"]["stopReason"], "cancelled")
            self.assertEqual(meta["exitCode"], 130)

            # Stop helper skips already-cleaned runs and attempts cleanup when metadata is missing.
            runner = FakeRunner()
            self.assertTrue(
                distributed.stop_workers_best_effort(report_dir, root, snapshot_env(), runner)
            )
            self.assertEqual(runner.calls, [])
            missing_dir = root / "missing-report"
            self.assertTrue(
                distributed.stop_workers_best_effort(
                    missing_dir,
                    root,
                    snapshot_env(NX_DISTRIBUTE_WORKERS="true"),
                    runner,
                )
            )
            self.assertTrue(any("stop-all-workers" in call[0] for call in runner.calls))
            self.assertTrue(
                distributed.stop_workers_best_effort(
                    root / "fresh-missing",
                    root,
                    snapshot_env(NX_DISTRIBUTE_WORKERS="true", NX_NO_CLOUD="true"),
                    FakeRunner(),
                )
            )


    def test_cli_entry_points_and_error_paths(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "reports"
            args = type(
                "Args",
                (),
                {
                    "mode": "affected",
                    "base": BASE,
                    "head": SHA,
                    "targets": "lint",
                    "parallel": 2,
                    "report_dir": str(report_dir),
                    "distribute": "false",
                    "fresh": "false",
                    "no_cloud": "false",
                    "worker_template": "pilot",
                },
            )()
            meta = {"exitCode": 0}
            with mock.patch.object(distributed, "run_nx_validate", return_value=meta):
                self.assertEqual(distributed._validate_cli_result(args, {}, report_dir), 0)
            with mock.patch.object(
                distributed,
                "run_nx_validate",
                side_effect=distributed.ValidationError("bad", ),
            ):
                with mock.patch.object(distributed, "_emit") as emit:
                    self.assertEqual(
                        distributed._validate_cli_result(args, {}, report_dir), 2
                    )
                    emit.assert_called()
            with mock.patch.object(distributed, "_install_sigterm_handler", return_value=object()), \
                 mock.patch.object(distributed, "_restore_sigterm_handler") as restore, \
                 mock.patch.object(distributed, "_validate_cli_result", return_value=0):
                self.assertEqual(distributed._cmd_nx_validate(args), 0)
                restore.assert_called_once()
            with mock.patch.object(distributed, "_install_sigterm_handler", return_value=None), \
                 mock.patch.object(distributed, "_restore_sigterm_handler"), \
                 mock.patch.object(
                     distributed,
                     "_validate_cli_result",
                     side_effect=KeyboardInterrupt(),
                 ):
                self.assertEqual(distributed._cmd_nx_validate(args), 130)
            with mock.patch.object(
                distributed, "stop_workers_best_effort", return_value=False
            ):
                self.assertEqual(
                    distributed._cmd_nx_stop_workers(
                        type("Args", (), {"report_dir": str(report_dir)})()
                    ),
                    0,
                )
            with mock.patch.object(distributed.signal, "signal", side_effect=OSError("no signal")):
                self.assertIsNone(distributed._install_sigterm_handler())
                distributed._restore_sigterm_handler(object())
            with self.assertRaises(distributed.ValidationError):
                distributed.run_nx_validate(
                    mode="invalid",
                    base="",
                    head="",
                    targets=["lint"],
                    parallel=2,
                    report_dir=report_dir,
                    root=root,
                    env=snapshot_env(),
                )
            # Empty targets fall back to the default validation targets.
            runner = FakeRunner()
            meta_empty = distributed.run_nx_validate(
                mode="full",
                base="",
                head=SHA,
                targets=[" "],
                parallel=2,
                report_dir=report_dir,
                root=root,
                env=snapshot_env(),
                runtime=distributed.ValidationRuntime(runner=runner),
            )
            self.assertEqual(
                meta_empty["targets"], ["lint", "build", "format:check", "test:coverage"]
            )
            # Malformed meta is ignored by cleanup helper; stop failure is reported explicitly.
            (report_dir / "nx-exec.json").write_text("{bad json")
            self.assertIsNone(distributed._read_exec_meta(report_dir))
            failing_runner = FakeRunner(
                responses={
                    "stop-all-workers": distributed.CommandResult(1, "cleanup failed")
                }
            )
            self.assertTrue(
                distributed.stop_workers_best_effort(
                    root / "missing-report",
                    root,
                    snapshot_env(NX_DISTRIBUTE_WORKERS="true"),
                    FakeRunner(),
                )
            )
            self.assertFalse(
                distributed.stop_workers_best_effort(
                    report_dir,
                    root,
                    snapshot_env(NX_DISTRIBUTE_WORKERS="true"),
                    failing_runner,
                )
            )
            self.assertFalse(
                distributed.stop_workers_best_effort(
                    root / "missing-report",
                    root,
                    snapshot_env(NX_DISTRIBUTE_WORKERS="true"),
                    failing_runner,
                )
            )
            # Cancel before workers start leaves cleanup as a no-op.
            run = distributed._NxValidateRun(
                mode="affected",
                base=BASE,
                head=SHA,
                targets=["lint"],
                parallel=2,
                report_dir=report_dir,
                root=root,
                env=snapshot_env(),
                distribute=True,
                fresh=False,
                no_cloud=False,
                worker_template="pilot",
                runtime=distributed.ValidationRuntime(
                    runner=FakeRunner(),
                    now=distributed.utc_now,
                    clean_outputs=lambda path: [],
                ),
            )
            run._cleanup_after_cancel()
            self.assertFalse(run.meta["workers"]["started"])
    def test_report_builder_surfaces_fallback_workers_and_estimate(self):
        from memwell_ci import reports

        with tempfile.TemporaryDirectory() as tmp:
            report_dir = Path(tmp) / "ci-reports"
            report_dir.mkdir()
            (report_dir / "nx-exec.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "executionMode": "local-fallback",
                        "executionReason": "Distributed worker startup failed (quota-exhausted); ran bounded clean local fallback.",
                        "cloudState": "quota-exhausted",
                        "distributedAttempted": True,
                        "workerCounts": {
                            "template": "pilot",
                            "kind": "dynamic",
                            "counts": {"small": 1, "medium": 2, "large": 3},
                            "maxWorkers": 3,
                        },
                        "workers": {
                            "template": "pilot",
                            "requested": True,
                            "started": False,
                            "cleanupAttempted": True,
                            "cleanupSucceeded": True,
                            "stopReason": "quota-exhausted",
                        },
                        "fallback": {
                            "used": True,
                            "classification": "quota-exhausted",
                            "reason": "no credits left",
                        },
                        "exitCode": 0,
                    }
                )
            )
            (report_dir / "nx-exit-code.txt").write_text("0\n")
            (report_dir / "nx-profile.json").write_text("[]")
            env = {
                "RUN_REPOSITORY": "peterjokumsen/memorywell",
                "RUN_ID": "100",
                "RUN_ATTEMPT": "1",
                "RUN_EVENT": "pull_request",
                "RUN_URL": "https://github.com/peterjokumsen/memorywell/actions/runs/100",
                "CANDIDATE_SHA": SHA,
                "CANDIDATE_REF": "feat/349-nx-cloud-workers",
                "BASE_SHA": BASE,
                "BASE_REF": "main",
                "PR_NUMBER": "349",
                "SCOPE_MODE": "affected",
                "SCOPE_REASON": "pr-cumulative",
                "SCOPE_BASE": BASE,
                "SCOPE_HEAD": SHA,
                "SCOPE_INCREMENTAL_BASE": BASE,
                "SCOPE_CUMULATIVE_BASE": BASE,
                "VALIDATION_MODE": "affected",
                "VALIDATION_REASON": "pr-cumulative",
                "NX_OUTCOME": "success",
                "VERIFY_COVERAGE_OUTCOME": "success",
                "JOB_STATUS": "success",
            }
            report = reports.build_validate_report(report_dir, env, auto_discover_nx=False)
            self.assertEqual(reports.validate_producer_report(report), [])
            nx = report["evidence"]["nx"]
            self.assertEqual(nx["executionMode"], "local-fallback")
            self.assertEqual(nx["cloud"]["state"], "quota-exhausted")
            self.assertTrue(nx["fallback"]["used"])
            self.assertEqual(nx["workers"]["stopReason"], "quota-exhausted")
            self.assertEqual(nx["resourceUsage"]["status"], "unavailable")
            self.assertIn("without Nx Cloud", nx["resourceUsage"]["reason"])
            self.assertIsNone(nx["resourceUsage"]["credits"]["estimate"])
            self.assertIn("nx-local-fallback", [d["code"] for d in report["diagnostics"]])

    def test_report_builder_surfaces_distributed_worker_estimate_and_children(self):
        from memwell_ci import reports

        with tempfile.TemporaryDirectory() as tmp:
            report_dir = Path(tmp) / "ci-reports"
            report_dir.mkdir()
            (report_dir / "nx-exec.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "executionMode": "distributed",
                        "executionReason": "Distributed lint,build,format:check,test:coverage via Nx Cloud Workers template 'pilot'.",
                        "cloudState": "enabled",
                        "distributedAttempted": True,
                        "workerCounts": {
                            "template": "pilot",
                            "kind": "dynamic",
                            "counts": {"small": 1, "medium": 2, "large": 3},
                            "maxWorkers": 3,
                        },
                        "workers": {
                            "template": "pilot",
                            "requested": True,
                            "started": True,
                            "cleanupAttempted": True,
                            "cleanupSucceeded": True,
                            "stopReason": "completed",
                        },
                        "fallback": {"used": False},
                        "exitCode": 0,
                    }
                )
            )
            (report_dir / "nx-exit-code.txt").write_text("0\n")
            (report_dir / "nx-run.json").write_text(
                json.dumps(
                    {
                        "run": {
                            "command": "nx affected -t lint build format:check test:coverage",
                            "startTime": "2026-01-01T00:00:00Z",
                            "endTime": "2026-01-01T00:01:00Z",
                        },
                        "tasks": [
                            {
                                "taskId": "web:build",
                                "target": "build",
                                "projectName": "web",
                                "hash": "a",
                                "startTime": "2026-01-01T00:00:01Z",
                                "endTime": "2026-01-01T00:00:20Z",
                                "cacheStatus": "cache-miss",
                                "status": 0,
                            }
                        ],
                    }
                )
            )
            (report_dir / "nx-output.log").write_text(
                "See more details at: https://cloud.nx.app/cipes/abc123\n"
            )
            env = {
                "RUN_REPOSITORY": "peterjokumsen/memorywell",
                "RUN_ID": "100",
                "RUN_ATTEMPT": "1",
                "RUN_EVENT": "pull_request",
                "RUN_URL": "https://github.com/peterjokumsen/memorywell/actions/runs/100",
                "CANDIDATE_SHA": SHA,
                "CANDIDATE_REF": "feat/349-nx-cloud-workers",
                "BASE_SHA": BASE,
                "BASE_REF": "main",
                "PR_NUMBER": "349",
                "SCOPE_MODE": "affected",
                "SCOPE_REASON": "pr-cumulative",
                "SCOPE_BASE": BASE,
                "SCOPE_HEAD": SHA,
                "VALIDATION_MODE": "affected",
                "VALIDATION_REASON": "pr-cumulative",
                "NX_CLOUD_ACCESS_TOKEN": "token",
                "NX_OUTCOME": "success",
                "VERIFY_COVERAGE_OUTCOME": "success",
                "JOB_STATUS": "success",
            }
            report = reports.build_validate_report(report_dir, env, auto_discover_nx=False)
            self.assertEqual(reports.validate_producer_report(report), [])
            nx = report["evidence"]["nx"]
            self.assertEqual(nx["executionMode"], "distributed")
            self.assertEqual(nx["cloud"]["state"], "enabled")
            self.assertEqual(nx["cloud"]["runUrl"], "https://cloud.nx.app/cipes/abc123")
            self.assertEqual(nx["workers"]["stopReason"], "completed")
            self.assertEqual(nx["workers"]["counts"]["maxWorkers"], 3)
            resource = nx["resourceUsage"]
            self.assertEqual(resource["mode"], "distributed")
            self.assertEqual(resource["status"], "unavailable")
            self.assertIn("Resource usage reports", resource["reason"])
            estimate = resource["credits"]["estimate"]
            self.assertEqual(estimate["kind"], "estimate")
            self.assertEqual(estimate["credits"], 560)
            self.assertEqual(estimate["components"][0]["credits"], 500)
            self.assertEqual(estimate["components"][1]["credits"], 30)
            self.assertEqual(estimate["components"][1]["workerMinutes"], 3.0)
            self.assertEqual(estimate["components"][1]["billedWorkerMinutes"], 3)
            self.assertEqual(estimate["components"][1]["maxWorkers"], 3)
            self.assertIn("Not a billed amount", estimate["basis"])
            self.assertIsNone(resource["credits"]["measured"])

    def test_distributed_credit_estimate_counts_worker_minutes_once(self):
        from memwell_ci import reports

        resource: dict = {"credits": {"status": "unavailable"}}
        reports._apply_distributed_estimate(
            resource, {"durationSeconds": 60.0}, 3, "distributed"
        )
        estimate = resource["credits"]["estimate"]
        worker = estimate["components"][1]
        self.assertEqual(worker["credits"], 30)
        self.assertEqual(worker["billedWorkerMinutes"], 3)
        self.assertEqual(estimate["credits"], 560)

        fractional: dict = {"credits": {"status": "unavailable"}}
        reports._apply_distributed_estimate(
            fractional, {"durationSeconds": 61.0}, 3, "distributed"
        )
        estimate = fractional["credits"]["estimate"]
        worker = estimate["components"][1]
        self.assertEqual(worker["workerMinutes"], 3.05)
        self.assertEqual(worker["billedWorkerMinutes"], 4)
        self.assertEqual(worker["credits"], 40)
        self.assertEqual(estimate["credits"], 570)

        local: dict = {"credits": {"status": "unavailable"}}
        reports._apply_distributed_estimate(
            local, {"durationSeconds": 60.0}, 3, "local"
        )
        self.assertNotIn("estimate", local["credits"])

    def test_distributed_task_metadata_ambiguity_fails_closed(self):
        def task_failure_with_cloud_markers(args, env, cwd):
            if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                report_dir = Path(cwd) / "ci-reports"
                report_dir.mkdir(parents=True, exist_ok=True)
                (report_dir / "nx-profile.json").write_text(
                    json.dumps(
                        [
                            {
                                "name": "web:test:coverage",
                                "ph": "X",
                                "dur": 1000,
                                "args": {
                                    "target": {"project": "web", "target": "test:coverage"},
                                    "status": "failure",
                                },
                            }
                        ]
                    )
                )
                return distributed.CommandResult(
                    1, "Nx Cloud encountered problems: no credits left for workspace"
                )
            return None

        runner = FakeRunner(side_effects=[task_failure_with_cloud_markers])
        meta, _, cleaner_calls = self.run_validate(runner=runner, distribute=True)
        self.assertEqual(meta["executionMode"], "distributed")
        self.assertEqual(meta["exitCode"], 1)
        self.assertFalse(meta["fallback"]["used"])
        self.assertEqual(meta["fallback"]["classification"], "task-failure")
        self.assertEqual(meta["fallback"]["failedTasks"], ["web:test:coverage"])
        self.assertEqual(cleaner_calls, [])

        def malformed_metadata_with_outage(args, env, cwd):
            if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                report_dir = Path(cwd) / "ci-reports"
                report_dir.mkdir(parents=True, exist_ok=True)
                (report_dir / "nx-profile.json").write_text("{bad json")
                return distributed.CommandResult(
                    1, "Nx Cloud encountered problems: connect ECONNREFUSED"
                )
            return None

        malformed_runner = FakeRunner(side_effects=[malformed_metadata_with_outage])
        malformed, _, malformed_cleaner = self.run_validate(
            runner=malformed_runner, distribute=True
        )
        self.assertEqual(malformed["executionMode"], "distributed")
        self.assertFalse(malformed["fallback"]["used"])
        self.assertEqual(malformed["fallback"]["classification"], "unclassified-failure")
        self.assertIn("metadata", malformed["fallback"]["reason"])
        self.assertEqual(malformed_cleaner, [])

    def test_task_log_markers_without_task_metadata_fail_closed(self):
        def marker_effect(args, env, cwd):
            if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                return distributed.CommandResult(
                    1, "task log: credit quota 403 network error\nRunning targets failed"
                )
            return None

        meta, _, cleaner_calls = self.run_validate(
            runner=FakeRunner(side_effects=[marker_effect]), distribute=True
        )
        self.assertEqual(meta["executionMode"], "distributed")
        self.assertEqual(meta["exitCode"], 1)
        self.assertFalse(meta["fallback"]["used"])
        self.assertEqual(meta["fallback"]["classification"], "unclassified-failure")
        self.assertEqual(cleaner_calls, [])

    def test_distributed_quota_and_auth_failures_fall_back_cleanly(self):
        for label, marker, state in (
            ("quota", "Nx Cloud: no credits left for workspace", "quota-exhausted"),
            ("auth", "Nx Cloud: HTTP 401 unauthorized", "auth-failed"),
        ):
            with self.subTest(case=label):
                def failure_effect(args, env, cwd, marker=marker):
                    if args[:3] == ["pnpm", "exec", "nx"] and "affected" in args:
                        return distributed.CommandResult(1, marker)
                    return None

                meta, _, cleaner_calls = self.run_validate(
                    runner=FakeRunner(side_effects=[failure_effect]), distribute=True
                )
                self.assertEqual(meta["executionMode"], "local-fallback")
                self.assertEqual(meta["cloudState"], state)
                self.assertTrue(meta["fallback"]["used"])
                self.assertEqual(len(cleaner_calls), 1)


if __name__ == "__main__":
    unittest.main()
