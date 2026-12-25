"""Nx Cloud Workers orchestration with safe local fallback.

GitHub Actions remains the orchestrator. ``nx-validate`` runs the unified Nx
validation graph locally or (when explicitly enabled) distributes its cacheable
``lint build format:check test:coverage`` tasks through Nx Cloud Workers using
``.nx/pipelines/ci.yaml``. Distribution is off by default. Worker lifecycle,
fallback classification, cleanup and the observable metadata written to
``nx-exec.json`` are deterministic and tested without Cloud access.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from . import evidence
from .validation import ValidationError, sanitize_text

CLOUD_FAILURE_CLASSIFICATIONS = {
    "quota-exhausted",
    "auth-failed",
    "cloud-outage",
    "worker-startup-failed",
}
CLOUD_STATE_BY_CLASSIFICATION = {
    "quota-exhausted": "quota-exhausted",
    "auth-failed": "auth-failed",
    "cloud-outage": "cloud-outage",
    "worker-startup-failed": "worker-startup-failed",
}
DEFAULT_TARGETS = "lint,build,format:check,test:coverage"
DEFAULT_WORKER_TEMPLATE = "pilot"
MAX_LOG_CHARS = 2_000_000


@dataclasses.dataclass(frozen=True)
class CommandResult:
    returncode: int
    output: str = ""


Runner = Callable[[list[str], dict[str, str], Path], CommandResult]


def utc_now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _bounded_log(text: str, max_chars: int = MAX_LOG_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    marker = "\n...[output truncated]...\n"
    remaining = max_chars - len(marker)
    head = remaining * 2 // 3
    tail = remaining - head
    return f"{text[:head]}{marker}{text[-tail:] if tail else ''}"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _default_runner(args: list[str], env: dict[str, str], cwd: Path) -> CommandResult:
    try:
        completed = subprocess.run(
            args,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as error:
        return CommandResult(127, str(error))
    output = (completed.stdout or "") + (completed.stderr or "")
    return CommandResult(completed.returncode, output)


def _emit(text: str) -> None:
    if not text:
        return
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def _remove_relative_tree(root: Path, relative: str, removed: list[str]) -> None:
    target = root / relative
    if not target.exists():
        return
    shutil.rmtree(target, ignore_errors=True)
    removed.append(relative)


def _remove_python_cache_in_dir(directory: Path, root: Path, removed: list[str]) -> None:
    target = Path(directory)
    shutil.rmtree(target, ignore_errors=True)
    try:
        removed.append(target.relative_to(root).as_posix())
    except ValueError:
        removed.append(str(target))


def _python_cache_dirs(base: Path) -> list[Path]:
    outputs: list[Path] = []
    skipped = {"node_modules", ".venv", ".git"}
    cache_names = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
    for dirpath, dirnames, _ in os.walk(base):
        outputs.extend(
            Path(dirpath) / name for name in dirnames if name in cache_names
        )
        dirnames[:] = [name for name in dirnames if name not in skipped]
    return outputs


def _remove_python_caches(root: Path, removed: list[str]) -> None:
    base = root / "backends"
    if not base.is_dir():
        return
    for target in _python_cache_dirs(base):
        _remove_python_cache_in_dir(target, root, removed)


def clean_generated_outputs(root: Path) -> list[str]:
    """Remove generated outputs before a clean coordinator-local fallback."""
    removed: list[str] = []
    for relative in ("coverage", "dist", ".cache/native-federation"):
        _remove_relative_tree(root, relative, removed)
    _remove_python_caches(root, removed)
    return sorted(removed)


def _worker_section_lines(lines: list[str]) -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []
    in_section = False
    section_indent = 0
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if not in_section:
            if stripped == "worker-templates:":
                in_section = True
                section_indent = indent
            continue
        if indent <= section_indent:
            break
        result.append((indent, stripped))
    return result


def _template_block(section_lines: list[tuple[int, str]], template: str) -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []
    in_template = False
    template_indent = 0
    for indent, stripped in section_lines:
        if not in_template:
            if stripped == f"{template}:":
                in_template = True
                template_indent = indent
            continue
        if indent <= template_indent:
            break
        result.append((indent, stripped))
    return result


def _template_counts(block: list[tuple[int, str]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for _, stripped in block:
        if ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        key = key.strip()
        tokens = value.strip().split()
        if key not in {"small", "medium", "large", "workers"} or not tokens:
            continue
        if tokens[0].isdigit():
            counts[key] = int(tokens[0])
    return counts


def _classify_worker_counts(counts: dict[str, int]) -> tuple[str, int | None]:
    if "workers" in counts:
        return "fixed", counts["workers"]
    dynamic = [value for key, value in counts.items() if key in {"small", "medium", "large"}]
    if dynamic:
        return "dynamic", max(dynamic)
    return "unknown", None


def parse_worker_template_counts(config_path: Path, template: str) -> dict[str, Any]:
    """Read bounded worker counts for a worker-templates entry without PyYAML."""
    result: dict[str, Any] = {
        "template": template,
        "kind": "unknown",
        "counts": {},
        "maxWorkers": None,
    }
    if not config_path.is_file():
        return result
    raw_lines = config_path.read_text(encoding="utf-8", errors="replace").splitlines()
    block = _template_block(_worker_section_lines(raw_lines), template)
    counts = _template_counts(block)
    kind, max_workers = _classify_worker_counts(counts)
    result.update({"kind": kind, "counts": counts, "maxWorkers": max_workers})
    return result


def _reset_attempt_artifacts(report_dir: Path) -> None:
    for name in (
        "nx-profile.json",
        "nx-run.json",
        "nx-task-graph.json",
        "nx-output.log",
        "nx-exit-code.txt",
    ):
        target = report_dir / name
        try:
            target.unlink()
        except FileNotFoundError:
            pass
    metrics = report_dir / "nx-metrics"
    if metrics.exists():
        shutil.rmtree(metrics, ignore_errors=True)


def _build_nx_command(
    mode: str,
    base: str,
    head: str,
    targets: list[str],
    parallel: int,
    *,
    skip_cache: bool,
    distributed: bool,
) -> list[str]:
    command = ["pnpm", "exec", "nx"]
    if mode == "full":
        command.extend(["run-many", "-t", *targets])
    else:
        command.extend(
            ["affected", "-t", *targets, f"--base={base}", f"--head={head}"]
        )
    if not distributed:
        command.append(f"--parallel={parallel}")
    if skip_cache:
        command.append("--skip-nx-cache")
    return command


def _run_nx(
    report_dir: Path,
    root: Path,
    env: dict[str, str],
    command: list[str],
    runner: Runner,
) -> CommandResult:
    child_env = dict(env)
    child_env["NX_PROFILE"] = str((report_dir / "nx-profile.json").resolve())
    child_env["NX_CLOUD_METRICS_DIRECTORY"] = str((report_dir / "nx-metrics").resolve())
    result = runner(command, child_env, root)
    output = result.output or ""
    _emit(output)
    _write_text(report_dir / "nx-output.log", _bounded_log(output))
    _write_text(report_dir / "nx-exit-code.txt", f"{result.returncode}\n")
    return result


def _start_workers(
    root: Path, env: dict[str, str], template: str, runner: Runner
) -> CommandResult:
    child_env = {key: value for key, value in env.items() if key != "NX_NO_CLOUD"}
    command = ["pnpm", "exec", "nx-cloud", "start-workers", "--workers", template]
    result = runner(command, child_env, root)
    if result.output:
        _emit(result.output)
    return result


def _stop_workers(root: Path, env: dict[str, str], runner: Runner) -> CommandResult:
    child_env = {key: value for key, value in env.items() if key != "NX_NO_CLOUD"}
    result = runner(["pnpm", "exec", "nx-cloud", "stop-all-workers"], child_env, root)
    # Clear local marker files left by start-workers so subsequent Nx commands
    # (and any local fallback) cannot re-enter distributed mode. Best-effort.
    runner(["pnpm", "exec", "nx-cloud", "cleanup"], child_env, root)
    return result


def _now() -> str:
    return utc_now()


@dataclasses.dataclass(frozen=True)
class ValidationRuntime:
    runner: Runner = _default_runner
    now: Callable[[], str] = _now
    clean_outputs: Callable[[Path], list[str]] = clean_generated_outputs


class _NxValidateRun:
    def __init__(
        self,
        *,
        mode: str,
        base: str,
        head: str,
        targets: list[str],
        parallel: int,
        report_dir: Path,
        root: Path,
        env: Mapping[str, str],
        distribute: bool,
        fresh: bool,
        no_cloud: bool,
        worker_template: str,
        runtime: ValidationRuntime,
    ) -> None:
        self.mode = mode
        self.base = base
        self.head = head
        self.targets = targets
        self.parallel = parallel
        self.report_dir = report_dir
        self.root = root
        self.env = dict(env)
        self.distribute = distribute
        self.fresh = fresh
        self.no_cloud = no_cloud
        self.worker_template = worker_template
        self.runner = runtime.runner
        self.now = runtime.now
        self.clean_outputs = runtime.clean_outputs
        self.template_counts = parse_worker_template_counts(
            root / ".nx" / "pipelines" / "ci.yaml", worker_template
        )
        self.token_present = bool(
            self.env.get("NX_CLOUD_ACCESS_TOKEN") or self.env.get("NX_CLOUD_AUTH_TOKEN")
        )
        self.env_no_cloud = _truthy(self.env.get("NX_NO_CLOUD"))
        self.meta: dict[str, Any] = {
            "schemaVersion": 1,
            "requestedAt": self.now(),
            "finishedAt": None,
            "mode": mode,
            "base": base,
            "head": head,
            "targets": targets,
            "executionMode": "unknown",
            "executionReason": "",
            "distributedRequested": bool(distribute),
            "distributedAttempted": False,
            "workerTemplate": worker_template,
            "workerCounts": self.template_counts,
            "workers": {
                "template": worker_template,
                "counts": self.template_counts,
                "requested": bool(distribute),
                "started": False,
                "cleanupAttempted": False,
                "cleanupSucceeded": False,
                "stopReason": None,
            },
            "fallback": {"used": False},
            "cloudState": "unknown",
            "attempts": [],
            "exitCode": None,
        }

    def write_meta(self) -> None:
        self.meta["finishedAt"] = self.now()
        _write_text(
            self.report_dir / "nx-exec.json",
            json.dumps(self.meta, indent=2, sort_keys=True) + "\n",
        )

    def _nx_command(self, *, skip_cache: bool, distributed: bool) -> list[str]:
        return _build_nx_command(
            self.mode,
            self.base,
            self.head,
            self.targets,
            self.parallel,
            skip_cache=skip_cache,
            distributed=distributed,
        )

    def _record_attempt(
        self,
        mode: str,
        label: str,
        command: str,
        started: str,
        finished: str,
        exit_code: int,
        classification: str | None = None,
    ) -> None:
        self.meta["attempts"].append(
            {
                "mode": mode,
                "label": label,
                "command": command,
                "startedAt": started,
                "finishedAt": finished,
                "exitCode": exit_code,
                "classification": classification,
            }
        )

    def _run_local(
        self,
        execution_mode: str,
        reason: str,
        *,
        skip_cache: bool,
        no_cloud_child: bool,
        cloud_state: str,
        attempt_label: str,
    ) -> CommandResult:
        _reset_attempt_artifacts(self.report_dir)
        child_env = dict(self.env)
        if no_cloud_child or skip_cache:
            child_env["NX_NO_CLOUD"] = "true"
        command = self._nx_command(skip_cache=skip_cache, distributed=False)
        attempt_started = self.now()
        result = _run_nx(self.report_dir, self.root, child_env, command, self.runner)
        self._record_attempt(
            execution_mode,
            attempt_label,
            " ".join(command),
            attempt_started,
            self.now(),
            result.returncode,
        )
        self.meta["executionMode"] = execution_mode
        self.meta["executionReason"] = reason
        self.meta["cloudState"] = cloud_state
        self.meta["exitCode"] = result.returncode
        return result

    def _record_worker_cleanup(self, result: CommandResult) -> None:
        self.meta["workers"]["cleanupAttempted"] = True
        self.meta["workers"]["cleanupSucceeded"] = result.returncode == 0

    def _start_workers_attempt(self) -> CommandResult:
        started = self.now()
        result = _start_workers(self.root, self.env, self.worker_template, self.runner)
        self._record_attempt(
            "worker-start",
            "start-workers",
            "pnpm exec nx-cloud start-workers --workers " + self.worker_template,
            started,
            self.now(),
            result.returncode,
        )
        return result

    def _clean_and_fallback(
        self, classification: str, output: str, stop_reason: str | None = None
    ) -> None:
        cleaned = self.clean_outputs(self.root)
        self.meta["workers"]["stopReason"] = stop_reason or classification
        reason = sanitize_text(output, 500)
        if not reason:
            reason = f"Worker startup failed ({classification})."
        self.meta["fallback"] = {
            "used": True,
            "classification": classification,
            "reason": reason,
            "cleanedOutputs": cleaned,
        }
        cloud_state = CLOUD_STATE_BY_CLASSIFICATION.get(
            classification, "worker-startup-failed"
        )
        self._run_local(
            "local-fallback",
            f"Distributed worker startup failed ({classification}); ran bounded clean local fallback with NX_NO_CLOUD=true and --skip-nx-cache.",
            skip_cache=True,
            no_cloud_child=True,
            cloud_state=cloud_state,
            attempt_label="local-fallback",
        )
        self.write_meta()

    def _handle_start_failure(self, start_output: str) -> None:
        classification = (
            evidence.classify_cloud_error(start_output, trusted_source=True)
            or "worker-startup-failed"
        )
        stop_result = _stop_workers(self.root, self.env, self.runner)
        self._record_worker_cleanup(stop_result)
        self._clean_and_fallback(classification, start_output)

    def _execute_distributed(self) -> CommandResult:
        distributed_env = {
            key: value for key, value in self.env.items() if key != "NX_NO_CLOUD"
        }
        command = self._nx_command(skip_cache=False, distributed=True)
        attempt_started = self.now()
        result = _run_nx(self.report_dir, self.root, distributed_env, command, self.runner)
        self._record_attempt(
            "distributed",
            "distributed-nx",
            " ".join(command),
            attempt_started,
            self.now(),
            result.returncode,
        )
        stop_result = _stop_workers(self.root, self.env, self.runner)
        self._record_worker_cleanup(stop_result)
        return result

    def _record_task_failure(self, failed_tasks: list[str], exit_code: int) -> None:
        self.meta["executionMode"] = "distributed"
        self.meta["executionReason"] = (
            "Distributed Nx invocation recorded task failure(s); task failures are authoritative and no local fallback was executed."
        )
        self.meta["cloudState"] = "enabled"
        self.meta["workers"]["stopReason"] = "task-failure"
        self.meta["exitCode"] = exit_code
        self.meta["fallback"] = {
            "used": False,
            "classification": "task-failure",
            "failedTasks": failed_tasks[:20],
        }

    def _record_unclassified_failure(self, exit_code: int, reason: str | None = None) -> None:
        self.meta["executionMode"] = "distributed"
        self.meta["cloudState"] = "enabled"
        self.meta["executionReason"] = reason or (
            "Distributed Nx invocation failed without a confirmed infrastructure/auth/quota classification or recorded task failure; failed closed without local fallback."
        )
        self.meta["workers"]["stopReason"] = "failure"
        self.meta["exitCode"] = exit_code
        self.meta["fallback"] = {
            "used": False,
            "classification": "unclassified-failure",
            "reason": sanitize_text(reason, 500) if reason else None,
        }

    def _handle_distributed_failure(self, result: CommandResult) -> dict[str, Any]:
        task_evidence = evidence.nx_task_failure_evidence(self.report_dir)
        if task_evidence["failedTaskIds"]:
            self._record_task_failure(task_evidence["failedTaskIds"], result.returncode)
            self.write_meta()
            return self.meta
        if task_evidence["taskMetadataAmbiguous"]:
            self._record_unclassified_failure(
                result.returncode,
                "Nx task metadata was malformed, truncated or had unknown task status; failed closed without local fallback.",
            )
            self.write_meta()
            return self.meta
        classification = evidence.classify_cloud_error(result.output)
        if classification in CLOUD_FAILURE_CLASSIFICATIONS:
            fallback = self._fallback_from_distributed(classification, result.output)
            self.write_meta()
            return fallback
        self._record_unclassified_failure(result.returncode)
        self.write_meta()
        return self.meta

    def _fallback_from_distributed(
        self, classification: str, output: str
    ) -> dict[str, Any]:
        cleaned = self.clean_outputs(self.root)
        self.meta["workers"]["stopReason"] = classification
        self.meta["fallback"] = {
            "used": True,
            "classification": classification,
            "reason": sanitize_text(output, 500) or f"Distributed execution failed ({classification}).",
            "cleanedOutputs": cleaned,
        }
        self._run_local(
            "local-fallback",
            f"Distributed execution failed ({classification}); ran bounded clean local fallback with NX_NO_CLOUD=true and --skip-nx-cache.",
            skip_cache=True,
            no_cloud_child=True,
            cloud_state=CLOUD_STATE_BY_CLASSIFICATION.get(classification, "cloud-outage"),
            attempt_label="local-fallback",
        )
        return self.meta

    def _run_distributed(self) -> dict[str, Any]:
        self.meta["distributedAttempted"] = True
        self.meta["workers"]["started"] = False
        _reset_attempt_artifacts(self.report_dir)
        start_result = self._start_workers_attempt()
        if start_result.returncode != 0:
            self._handle_start_failure(start_result.output)
            return self.meta
        self.meta["workers"]["started"] = True
        result = self._execute_distributed()
        if result.returncode == 0:
            self.meta["executionMode"] = "distributed"
            self.meta["executionReason"] = (
                f"Distributed {','.join(self.targets)} via Nx Cloud Workers template '{self.worker_template}'."
            )
            self.meta["cloudState"] = "enabled"
            self.meta["workers"]["stopReason"] = "completed"
            self.meta["exitCode"] = 0
            self.write_meta()
            return self.meta
        return self._handle_distributed_failure(result)

    def _select_local_mode(self) -> dict[str, Any] | None:
        if self.fresh:
            return {
                "execution_mode": "local",
                "reason": "Fresh validation requested; Nx cache and distributed workers bypassed.",
                "skip_cache": True,
                "no_cloud_child": True,
                "cloud_state": "bypassed",
                "attempt_label": "fresh-local",
            }
        if self.no_cloud or self.env_no_cloud:
            return {
                "execution_mode": "no-cloud",
                "reason": "No-cloud mode requested; remote cache, workers and Cloud resource reports skipped.",
                "skip_cache": False,
                "no_cloud_child": True,
                "cloud_state": "disabled",
                "attempt_label": "no-cloud-local",
            }
        if self.distribute and not self.token_present:
            return {
                "execution_mode": "no-cloud",
                "reason": "Nx Cloud access token unavailable; distributed workers skipped and local no-cloud validation used.",
                "skip_cache": False,
                "no_cloud_child": True,
                "cloud_state": "unavailable",
                "attempt_label": "missing-token-local",
            }
        if not self.distribute:
            return {
                "execution_mode": "local",
                "reason": "Non-distributed local Nx execution (distribution not enabled).",
                "skip_cache": False,
                "no_cloud_child": False,
                "cloud_state": "enabled" if self.token_present else "unavailable",
                "attempt_label": "local",
            }
        return None

    def _append_no_cloud_env(self) -> None:
        self.env["NX_NO_CLOUD"] = "true"
        env_path = os.environ.get("GITHUB_ENV")
        if not env_path:
            return
        try:
            with open(env_path, "a", encoding="utf-8") as handle:
                handle.write("NX_NO_CLOUD=true\n")
        except OSError:
            return

    def _mark_cloud_failure(self, classification: str, output: str) -> None:
        self.meta["fallback"] = {
            "used": True,
            "classification": classification,
            "reason": sanitize_text(output, 500)
            or f"Nx Cloud failure classified as {classification}.",
            "circuitBreaker": True,
            "retriedLocally": False,
        }
        self.meta["cloudState"] = CLOUD_STATE_BY_CLASSIFICATION.get(
            classification, "cloud-outage"
        )
        self._append_no_cloud_env()

    def _retry_local_no_cloud(self, classification: str) -> CommandResult:
        _reset_attempt_artifacts(self.report_dir)
        child_env = dict(self.env)
        child_env["NX_NO_CLOUD"] = "true"
        command = self._nx_command(skip_cache=False, distributed=False)
        started = self.now()
        result = _run_nx(self.report_dir, self.root, child_env, command, self.runner)
        self._record_attempt(
            "local-fallback",
            "cloud-circuit-breaker-local-retry",
            " ".join(command),
            started,
            self.now(),
            result.returncode,
            classification,
        )
        self.meta["executionMode"] = "local-fallback"
        self.meta["executionReason"] = (
            f"Nx Cloud failure classified as {classification}; retried once locally "
            "with NX_NO_CLOUD=true and preserved task results."
        )
        self.meta["exitCode"] = result.returncode
        self.meta["fallback"]["retriedLocally"] = True
        return result

    def _handle_local_cloud_failure(
        self, result: CommandResult, local: dict[str, Any]
    ) -> CommandResult:
        if (
            local.get("no_cloud_child")
            or not self.token_present
            or self.fresh
            or self.no_cloud
            or self.env_no_cloud
        ):
            return result
        classification = evidence.classify_cloud_error(result.output)
        if classification is None:
            return result
        self._mark_cloud_failure(classification, result.output)
        if result.returncode == 0:
            self.meta["executionReason"] = (
                f"Nx Cloud failure classified as {classification}; local task "
                "execution completed and Nx Cloud was disabled for remaining commands."
            )
            return result
        task_evidence = evidence.nx_task_failure_evidence(self.report_dir)
        if task_evidence["failedTaskIds"] or task_evidence["taskMetadataAmbiguous"]:
            self.meta["executionReason"] = (
                f"Nx Cloud failure classified as {classification}; retained "
                "authoritative task failure without local retry."
            )
            return result
        return self._retry_local_no_cloud(classification)

    def _dispatch(self) -> dict[str, Any]:
        local = self._select_local_mode()
        if local is not None:
            result = self._run_local(**local)
            if local["execution_mode"] == "local":
                result = self._handle_local_cloud_failure(result, local)
                self.meta["exitCode"] = result.returncode
            self.write_meta()
            return self.meta
        return self._run_distributed()

    def _cleanup_after_cancel(self) -> None:
        if not self.meta["workers"]["started"] or self.meta["workers"]["cleanupAttempted"]:
            return
        stop_result = _stop_workers(self.root, self.env, self.runner)
        self._record_worker_cleanup(stop_result)
        self.meta["workers"]["stopReason"] = "cancelled"

    def run(self) -> dict[str, Any]:
        try:
            return self._dispatch()
        except KeyboardInterrupt:
            self._cleanup_after_cancel()
            self.meta["executionMode"] = self.meta.get("executionMode") or "distributed"
            self.meta["executionReason"] = "Validation cancelled; workers requested to stop."
            self.meta["exitCode"] = 130
            self.write_meta()
            raise


def run_nx_validate(
    *,
    mode: str,
    base: str,
    head: str,
    targets: list[str],
    parallel: int,
    report_dir: Path,
    root: Path,
    env: Mapping[str, str],
    distribute: bool = False,
    fresh: bool = False,
    no_cloud: bool = False,
    worker_template: str = DEFAULT_WORKER_TEMPLATE,
    runtime: ValidationRuntime | None = None,
) -> dict[str, Any]:
    if mode not in {"affected", "full"}:
        raise ValidationError(f"Unsupported validation mode: {mode}")
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    normalized_targets = [item.strip() for item in targets if item.strip()]
    if not normalized_targets:
        normalized_targets = DEFAULT_TARGETS.split(",")
    run = _NxValidateRun(
        mode=mode,
        base=base,
        head=head,
        targets=normalized_targets,
        parallel=parallel,
        report_dir=report_dir,
        root=Path(root),
        env=env,
        distribute=distribute,
        fresh=fresh,
        no_cloud=no_cloud,
        worker_template=worker_template,
        runtime=runtime or ValidationRuntime(),
    )
    return run.run()


def _read_exec_meta(report_dir: Path) -> dict[str, Any] | None:
    exec_path = report_dir / "nx-exec.json"
    if not exec_path.is_file():
        return None
    try:
        payload = json.loads(exec_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _skip_worker_cleanup(
    meta: dict[str, Any] | None, env: dict[str, str]
) -> bool:
    if meta is not None:
        workers = meta.get("workers") if isinstance(meta.get("workers"), dict) else {}
        if not meta.get("distributedAttempted") and not workers.get("started"):
            _emit("No Nx Cloud worker run was attempted; nothing to stop.")
            return True
        if workers.get("cleanupSucceeded") is True:
            _emit("Nx Cloud workers already cleaned up by the validation step.")
            return True
        return False
    if _truthy(env.get("NX_NO_CLOUD")) or not _truthy(env.get("NX_DISTRIBUTE_WORKERS")):
        _emit("No distributed run metadata and distribution not enabled; nothing to stop.")
        return True
    return False


def stop_workers_best_effort(
    report_dir: Path,
    root: Path,
    env: Mapping[str, str],
    runner: Runner = _default_runner,
) -> bool:
    report_dir = Path(report_dir)
    env_dict = dict(env)
    meta = _read_exec_meta(report_dir)
    if _skip_worker_cleanup(meta, env_dict):
        return True
    result = _stop_workers(Path(root), env_dict, runner)
    if result.returncode != 0:
        _emit(
            "::warning::nx-cloud stop-all-workers cleanup returned a non-zero status: "
            + sanitize_text(result.output, 300)
        )
        return False
    _emit("Nx Cloud workers stopped.")
    return True


def _install_sigterm_handler() -> Any:
    def handle_term(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt("terminated")

    try:
        return signal.signal(signal.SIGTERM, handle_term)
    except (ValueError, OSError):
        return None


def _restore_sigterm_handler(previous: Any) -> None:
    if previous is None:
        return
    try:
        signal.signal(signal.SIGTERM, previous)
    except (ValueError, OSError):
        return


def _validate_cli_result(args: argparse.Namespace, env: dict[str, str], report_dir: Path) -> int:
    try:
        meta = run_nx_validate(
            mode=args.mode,
            base=args.base or "",
            head=args.head or "",
            targets=[item.strip() for item in (args.targets or DEFAULT_TARGETS).split(",")],
            parallel=args.parallel,
            report_dir=report_dir,
            root=Path.cwd(),
            env=env,
            distribute=_truthy(args.distribute),
            fresh=_truthy(args.fresh),
            no_cloud=_truthy(args.no_cloud),
            worker_template=args.worker_template or DEFAULT_WORKER_TEMPLATE,
        )
    except ValidationError as error:
        _emit(f"::error::{error}")
        return error.exit_code
    return int(meta.get("exitCode") or 0)


def _cmd_nx_validate(args: argparse.Namespace) -> int:
    env = dict(os.environ)
    report_dir = Path(args.report_dir or env.get("CI_REPORT_DIR", "ci-reports"))
    previous_term = _install_sigterm_handler()
    try:
        return _validate_cli_result(args, env, report_dir)
    except KeyboardInterrupt:
        _emit("::error::Nx validation cancelled.")
        return 130
    finally:
        _restore_sigterm_handler(previous_term)


def _cmd_nx_stop_workers(args: argparse.Namespace) -> int:
    env = dict(os.environ)
    report_dir = Path(args.report_dir or env.get("CI_REPORT_DIR", "ci-reports"))
    stop_workers_best_effort(report_dir, Path.cwd(), env)
    return 0


def configure_parser(subparsers: Any) -> None:
    validate = subparsers.add_parser(
        "nx-validate",
        help="Run unified Nx validation locally or via bounded Nx Cloud Workers with safe fallback",
    )
    validate.add_argument("--mode", choices=("affected", "full"), required=True)
    validate.add_argument("--base", default="")
    validate.add_argument("--head", default="")
    validate.add_argument("--targets", default=DEFAULT_TARGETS)
    validate.add_argument("--parallel", type=int, default=4)
    validate.add_argument("--report-dir", default="")
    validate.add_argument("--distribute", default="false")
    validate.add_argument("--fresh", default="false")
    validate.add_argument("--no-cloud", default="false")
    validate.add_argument("--worker-template", default=DEFAULT_WORKER_TEMPLATE)
    validate.set_defaults(func=_cmd_nx_validate)

    stop = subparsers.add_parser(
        "nx-stop-workers",
        help="Best-effort Nx Cloud workers cleanup for cancellation/failure paths",
    )
    stop.add_argument("--report-dir", default="")
    stop.set_defaults(func=_cmd_nx_stop_workers)
