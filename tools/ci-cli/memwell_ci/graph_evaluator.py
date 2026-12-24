"""Invoke the single-process Nx graph evaluator and validate its response."""

from __future__ import annotations

import dataclasses
import json
import tempfile
from pathlib import Path
from typing import Any, Callable

from .command_runner import CommandResult, Runner, nx_env, run_process
from .validation import sanitize_text

EVALUATOR_TS = Path(__file__).with_name("affected_graph_evaluator.ts")
PROTOCOL_VERSION = 1
DEFAULT_EVALUATOR_TIMEOUT = 120
MAX_ERROR_CHARS = 800


@dataclasses.dataclass(frozen=True)
class EvaluationResponse:
    payload: dict[str, Any] | None
    duration_seconds: float
    error: str = ""
    command: str = ""
    graph_initialization_count: int = 0
    nx_subprocess_count: int = 0
    nx_version: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and isinstance(self.payload, dict)

    def operation_results(self, kind: str) -> list[dict[str, Any]]:
        if not isinstance(self.payload, dict):
            return []
        for operation in self.payload.get("operations", []):
            if isinstance(operation, dict) and operation.get("kind") == kind:
                results = operation.get("results")
                if isinstance(results, list):
                    return [item for item in results if isinstance(item, dict)]
        return []


Evaluator = Callable[..., EvaluationResponse]


def evaluator_command(input_path: Path, output_path: Path) -> list[str]:
    return [
        "node",
        "--experimental-strip-types",
        str(EVALUATOR_TS),
        "--input",
        str(input_path),
        "--output",
        str(output_path),
    ]


def _display_command() -> str:
    return (
        "NX_DAEMON=false NX_NO_CLOUD=true "
        f"node --experimental-strip-types {EVALUATOR_TS} --input <request.json> --output <response.json>"
    )


def _error_text(result: CommandResult, output_path: Path) -> tuple[str, dict[str, Any] | None]:
    payload: dict[str, Any] | None = None
    if output_path.is_file():
        try:
            candidate = json.loads(output_path.read_text(encoding="utf-8"))
            if isinstance(candidate, dict):
                payload = candidate
        except (OSError, json.JSONDecodeError):
            payload = None
    if result.timed_out:
        return f"Nx graph evaluator timed out: {sanitize_text(result.stderr, MAX_ERROR_CHARS)}", payload
    if payload is not None and isinstance(payload.get("fatalError"), str):
        return sanitize_text(payload["fatalError"], MAX_ERROR_CHARS), payload
    detail = result.stderr.strip() or result.stdout.strip()
    if not detail:
        detail = f"node process exited with {result.returncode}"
    return sanitize_text(detail, MAX_ERROR_CHARS), payload


def _validate_payload(
    payload: Any,
) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(payload, dict):
        return None, "Nx graph evaluator response must be a JSON object."
    if payload.get("schemaVersion") != 1:
        return None, "Nx graph evaluator response has an unsupported schemaVersion."
    if isinstance(payload.get("fatalError"), str) and payload["fatalError"]:
        return None, sanitize_text(payload["fatalError"], MAX_ERROR_CHARS)
    metrics = payload.get("metrics")
    evaluator = payload.get("evaluator")
    if not isinstance(metrics, dict) or not isinstance(evaluator, dict):
        return None, "Nx graph evaluator response is missing metrics/evaluator provenance."
    if metrics.get("graphInitializationCount") != 1:
        return None, "Nx graph evaluator must initialize exactly one project graph."
    if metrics.get("nxSubprocessCount") != 0:
        return None, "Nx graph evaluator must not spawn Nx subprocesses."
    if not isinstance(evaluator.get("nxVersion"), str) or not evaluator["nxVersion"]:
        return None, "Nx graph evaluator response is missing the Nx version."
    if not isinstance(payload.get("operations"), list) or not payload["operations"]:
        return None, "Nx graph evaluator response has no operations."
    return payload, ""


def run_operations(
    operations: list[dict[str, Any]],
    *,
    root: Path | None = None,
    timeout: int = DEFAULT_EVALUATOR_TIMEOUT,
    env: dict[str, str] | None = None,
    runner: Runner = run_process,
    workspace_root: str | None = None,
) -> EvaluationResponse:
    """Run all operations with one evaluator process and one Nx graph init."""
    if not operations:
        return EvaluationResponse(
            payload=None,
            duration_seconds=0.0,
            error="Nx graph evaluator requires at least one operation.",
            command=_display_command(),
        )
    request = {
        "protocolVersion": PROTOCOL_VERSION,
        "workspaceRoot": workspace_root or str((root or Path.cwd()).resolve()),
        "operations": operations,
    }
    command_env = nx_env(env)
    command_env["NX_DAEMON"] = "false"
    command_env["NX_NO_CLOUD"] = "true"
    with tempfile.TemporaryDirectory(prefix="memwell-graph-evaluator-") as tmp:
        temp_dir = Path(tmp)
        input_path = temp_dir / "request.json"
        output_path = temp_dir / "response.json"
        input_path.write_text(json.dumps(request), encoding="utf-8")
        command = evaluator_command(input_path, output_path)
        result = runner(command, command_env, timeout, root or Path.cwd())
        if result.timed_out or result.returncode != 0:
            error, raw_payload = _error_text(result, output_path)
            return EvaluationResponse(
                payload=None,
                duration_seconds=result.duration_seconds,
                error=error,
                command=_display_command(),
                graph_initialization_count=_metric_int(
                    raw_payload, "graphInitializationCount"
                ),
                nx_subprocess_count=_metric_int(raw_payload, "nxSubprocessCount"),
                nx_version=_nested_text(raw_payload, "evaluator", "nxVersion"),
            )
        if not output_path.is_file():
            return EvaluationResponse(
                payload=None,
                duration_seconds=result.duration_seconds,
                error="Nx graph evaluator did not write a response file.",
                command=_display_command(),
            )
        try:
            payload = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            return EvaluationResponse(
                payload=None,
                duration_seconds=result.duration_seconds,
                error=f"Nx graph evaluator response is not valid JSON: {error}",
                command=_display_command(),
            )
        validated, validation_error = _validate_payload(payload)
        if validated is None:
            return EvaluationResponse(
                payload=None,
                duration_seconds=result.duration_seconds,
                error=validation_error,
                command=_display_command(),
                graph_initialization_count=_metric_int(
                    payload, "graphInitializationCount"
                ),
                nx_subprocess_count=_metric_int(payload, "nxSubprocessCount"),
                nx_version=_nested_text(payload, "evaluator", "nxVersion"),
            )
        metrics = validated["metrics"]
        evaluator = validated["evaluator"]
        return EvaluationResponse(
            payload=validated,
            duration_seconds=result.duration_seconds,
            command=_display_command(),
            graph_initialization_count=int(metrics["graphInitializationCount"]),
            nx_subprocess_count=int(metrics["nxSubprocessCount"]),
            nx_version=str(evaluator["nxVersion"]),
        )


def _metric_int(payload: Any, key: str) -> int:
    if not isinstance(payload, dict):
        return 0
    metrics = payload.get("metrics")
    if not isinstance(metrics, dict):
        return 0
    value = metrics.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return 0


def _nested_text(payload: Any, parent: str, key: str) -> str:
    if not isinstance(payload, dict):
        return ""
    section = payload.get(parent)
    if not isinstance(section, dict):
        return ""
    value = section.get(key)
    return value if isinstance(value, str) else ""
