"""Explicit SonarCloud quality gate verification and shared API primitives."""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

GATE_PASSED = "passed"
GATE_FAILED = "failed"
GATE_WARNING = "warning"
GATE_UNKNOWN = "unknown"


class SonarGateError(RuntimeError):
    """Raised when the SonarCloud gate cannot be verified as passing."""


def http_get_json(url: str, token: str) -> dict[str, Any]:
    credentials = base64.b64encode(f"{token}:".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Basic {credentials}",
            "Accept": "application/json",
            "User-Agent": "memorywell-ci-cli",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise SonarGateError(f"SonarCloud request failed with HTTP {error.code}: {url}") from error
    except (urllib.error.URLError, json.JSONDecodeError) as error:
        raise SonarGateError(f"SonarCloud request failed: {error}") from error
    if not isinstance(payload, dict):
        raise SonarGateError(f"Unexpected SonarCloud response from {url}")
    return payload


def _http_get_json(url: str, token: str) -> dict[str, Any]:
    return http_get_json(url, token)


def parse_metadata(path: Path) -> tuple[str, str, str]:
    if not path.is_file():
        raise SonarGateError(f"SonarScanner metadata file not found: {path}")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key] = value
    project_key = values.get("projectKey", "")
    server_url = values.get("serverUrl", "").rstrip("/")
    ce_task_id = values.get("ceTaskId", "")
    if not project_key or not server_url or not ce_task_id:
        raise SonarGateError(
            f"Incomplete SonarScanner metadata in {path} (need projectKey, serverUrl, ceTaskId)."
        )
    return project_key, server_url, ce_task_id


def _task_status(task: dict[str, Any], ce_task_id: str) -> str:
    status = str(task.get("status") or "")
    if status == "SUCCESS":
        return status
    if status in {"FAILED", "CANCELED"}:
        message = task.get("errorMessage") or ""
        raise SonarGateError(
            f"SonarCloud task {ce_task_id} ended with status {status}. {message}".strip()
        )
    if status not in {"PENDING", "IN_PROGRESS", "QUEUED"}:
        raise SonarGateError(
            f"SonarCloud task {ce_task_id} response did not contain a valid status."
        )
    return status


def poll_task(
    server_url: str,
    ce_task_id: str,
    token: str,
    timeout_seconds: int = 600,
    poll_seconds: int = 5,
    http_get: Callable[[str, str], dict[str, Any]] = http_get_json,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    timings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Poll one exact Compute Engine task until SUCCESS with a bounded timeout."""
    deadline = clock() + timeout_seconds
    while True:
        task_json = http_get(f"{server_url}/api/ce/task?id={ce_task_id}", token)
        if timings is not None:
            timings["pollCount"] = int(timings.get("pollCount") or 0) + 1
        task = task_json.get("task") if isinstance(task_json.get("task"), dict) else {}
        if _task_status(task, ce_task_id) == "SUCCESS":
            return task
        if clock() >= deadline:
            raise SonarGateError(
                f"Timed out waiting for SonarCloud task {ce_task_id} (timeout {timeout_seconds}s)."
            )
        sleep(poll_seconds)


def _wait_for_analysis_id(
    server_url: str,
    ce_task_id: str,
    token: str,
    timeout_seconds: int,
    poll_seconds: int,
    http_get: Callable[[str, str], dict[str, Any]],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    timings: dict[str, Any] | None = None,
) -> str:
    task = poll_task(
        server_url,
        ce_task_id,
        token,
        timeout_seconds,
        poll_seconds,
        http_get,
        sleep,
        clock,
        timings,
    )
    return str(task.get("analysisId") or "")


def _elapsed_seconds(started: float, clock: Callable[[], float]) -> float:
    return round(max(0.0, clock() - started), 3)


def _gate_conditions(project_status: dict[str, Any]) -> list[Any]:
    conditions = project_status.get("conditions", []) or []
    return conditions if isinstance(conditions, list) else []


def _failed_conditions(conditions: list[Any]) -> str:
    failed = [
        f"{item.get('metric')}: actual={item.get('actualValue', '?')} "
        f"threshold {item.get('comparator', '?')} {item.get('errorThreshold', '?')} "
        f"status={item.get('status', '?')}"
        for item in conditions
        if isinstance(item, dict) and item.get("status") != "OK"
    ]
    return "; ".join(failed) if failed else "unknown"


def normalize_gate_status(raw_status: str) -> str:
    """Map SonarCloud quality gate raw status to the shared contract status."""
    normalized = str(raw_status or "").strip().upper()
    if normalized == "OK":
        return GATE_PASSED
    if normalized == "ERROR":
        return GATE_FAILED
    if normalized == "WARN":
        return GATE_WARNING
    return GATE_UNKNOWN


def normalize_gate_conditions(conditions: Any) -> list[dict[str, str]]:
    """Normalize Sonar gate conditions into bounded contract fields."""
    normalized: list[dict[str, str]] = []
    if not isinstance(conditions, list):
        return normalized
    for item in conditions:
        if not isinstance(item, dict):
            continue
        normalized.append(
            {
                "metricKey": str(item.get("metricKey") or item.get("metric") or ""),
                "status": str(item.get("status") or ""),
                "actualValue": str(item.get("actualValue") or ""),
                "errorThreshold": str(item.get("errorThreshold") or ""),
                "comparator": str(item.get("comparator") or ""),
            }
        )
    return normalized


def fetch_quality_gate(
    server_url: str,
    analysis_id: str,
    token: str,
    http_get: Callable[[str, str], dict[str, Any]] = http_get_json,
) -> tuple[str, list[Any]]:
    gate_json = http_get(
        f"{server_url}/api/qualitygates/project_status?analysisId={analysis_id}", token
    )
    project_status = (
        gate_json.get("projectStatus") if isinstance(gate_json.get("projectStatus"), dict) else {}
    )
    return str(project_status.get("status") or ""), _gate_conditions(project_status)


def _write_report(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def _gate_payload(timings: dict[str, Any]) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "status": "failure",
        "projectKey": None,
        "ceTaskId": None,
        "analysisId": None,
        "gateStatus": "unknown",
        "conditions": [],
        "error": None,
        "timings": timings,
    }


def _check_gate_status(
    server_url: str,
    analysis_id: str,
    token: str,
    http_get: Callable[[str, str], dict[str, Any]],
    payload: dict[str, Any],
    clock: Callable[[], float],
    timings: dict[str, Any],
) -> str:
    gate_started = clock()
    gate_status, conditions = fetch_quality_gate(
        server_url, analysis_id, token, http_get
    )
    timings["gateQuerySeconds"] = _elapsed_seconds(gate_started, clock)
    payload["gateStatus"] = gate_status or "unknown"
    payload["conditions"] = conditions
    if gate_status == "OK":
        return gate_status
    raise SonarGateError(
        f"SonarCloud quality gate did not pass for analysis {analysis_id} "
        f"(status: {gate_status or 'unknown'}). {_failed_conditions(conditions)}"
    )


def _verify_gate_session(
    metadata_path: Path,
    token: str,
    timeout_seconds: int,
    poll_seconds: int,
    http_get: Callable[[str, str], dict[str, Any]],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    payload: dict[str, Any],
    timings: dict[str, Any],
) -> str:
    if not token:
        raise SonarGateError("SONAR_TOKEN is required to verify the SonarCloud quality gate.")
    project_key, server_url, ce_task_id = parse_metadata(metadata_path)
    payload["projectKey"] = project_key
    payload["ceTaskId"] = ce_task_id
    wait_started = clock()
    try:
        analysis_id = _wait_for_analysis_id(
            server_url, ce_task_id, token, timeout_seconds, poll_seconds,
            http_get, sleep, clock, timings,
        )
    finally:
        timings["ceTaskWaitSeconds"] = _elapsed_seconds(wait_started, clock)
    payload["analysisId"] = analysis_id
    if not analysis_id or analysis_id == "null":
        raise SonarGateError(f"SonarCloud task {ce_task_id} succeeded without an analysisId.")
    _check_gate_status(
        server_url, analysis_id, token, http_get, payload, clock, timings
    )
    return f"SonarCloud quality gate passed for analysis {analysis_id} (project {project_key})."


def verify_sonar_gate(
    metadata_path: Path,
    token: str,
    timeout_seconds: int = 600,
    poll_seconds: int = 5,
    http_get: Callable[[str, str], dict[str, Any]] = _http_get_json,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    report_path: Path | None = None,
) -> str:
    started = clock()
    timings: dict[str, Any] = {
        "ceTaskWaitSeconds": None,
        "pollCount": 0,
        "gateQuerySeconds": None,
        "totalSeconds": None,
    }
    payload = _gate_payload(timings)
    try:
        message = _verify_gate_session(
            metadata_path, token, timeout_seconds, poll_seconds,
            http_get, sleep, clock, payload, timings,
        )
    except SonarGateError as error:
        payload["status"] = "failure"
        payload["error"] = str(error)
        timings["totalSeconds"] = _elapsed_seconds(started, clock)
        _write_report(report_path, payload)
        raise
    payload["status"] = "success"
    timings["totalSeconds"] = _elapsed_seconds(started, clock)
    _write_report(report_path, payload)
    return message


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser("verify-sonar-gate", help="Verify SonarCloud quality gate")
    parser.add_argument("--metadata", default=".sonarqube/report-task.txt")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--poll", type=int, default=5)
    parser.add_argument("--report", default="")
    parser.set_defaults(func=_cmd_verify)


def _cmd_verify(args: object) -> int:
    report_path = getattr(args, "report", "")
    try:
        message = verify_sonar_gate(
            Path(getattr(args, "metadata")),
            os.environ.get("SONAR_TOKEN", ""),
            int(getattr(args, "timeout")),
            int(getattr(args, "poll")),
            report_path=Path(report_path) if report_path else None,
        )
    except SonarGateError as error:
        print(f"::error::{error}", flush=True)
        return 1
    print(message)
    return 0
