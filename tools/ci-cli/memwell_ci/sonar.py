"""Explicit SonarCloud quality gate verification."""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable


class SonarGateError(RuntimeError):
    """Raised when the SonarCloud gate cannot be verified as passing."""


def _http_get_json(url: str, token: str) -> dict[str, Any]:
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


def _append_summary(path: str | None, lines: list[str]) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _task_status(task: dict[str, Any], ce_task_id: str) -> str:
    status = str(task.get("status") or "")
    if status == "SUCCESS":
        return status
    if status in {"FAILED", "CANCELED"}:
        message = task.get("errorMessage") or ""
        raise SonarGateError(
            f"SonarCloud task {ce_task_id} ended with status {status}. {message}".strip()
        )
    if status not in {"PENDING", "IN_PROGRESS"}:
        raise SonarGateError(
            f"SonarCloud task {ce_task_id} response did not contain a valid status."
        )
    return status


def _wait_for_analysis_id(
    server_url: str,
    ce_task_id: str,
    token: str,
    timeout_seconds: int,
    poll_seconds: int,
    http_get: Callable[[str, str], dict[str, Any]],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> str:
    deadline = clock() + timeout_seconds
    while True:
        task_json = http_get(f"{server_url}/api/ce/task?id={ce_task_id}", token)
        task = task_json.get("task") if isinstance(task_json.get("task"), dict) else {}
        if _task_status(task, ce_task_id) == "SUCCESS":
            return str(task.get("analysisId") or "")
        if clock() >= deadline:
            raise SonarGateError(
                f"Timed out waiting for SonarCloud task {ce_task_id} (timeout {timeout_seconds}s)."
            )
        sleep(poll_seconds)


def _gate_conditions(project_status: dict[str, Any]) -> list[Any]:
    conditions = project_status.get("conditions", []) or []
    return conditions if isinstance(conditions, list) else []


def _summary_lines(
    project_key: str,
    analysis_id: str,
    gate_status: str,
    conditions: list[Any],
) -> list[str]:
    lines = [
        "### SonarCloud quality gate",
        f"- Project: `{project_key}`",
        f"- Analysis: `{analysis_id}`",
        f"- Status: **{gate_status or 'unknown'}**",
    ]
    for condition in conditions:
        if isinstance(condition, dict):
            lines.append(
                f"- {condition.get('metric')}: {condition.get('actualValue', '?')} "
                f"(threshold {condition.get('comparator', '?')}: "
                f"{condition.get('errorThreshold', '?')}) — {condition.get('status', '?')}"
            )
    return lines


def _failed_conditions(conditions: list[Any]) -> str:
    failed = [
        f"{item.get('metric')}: actual={item.get('actualValue', '?')} "
        f"threshold {item.get('comparator', '?')} {item.get('errorThreshold', '?')} "
        f"status={item.get('status', '?')}"
        for item in conditions
        if isinstance(item, dict) and item.get("status") != "OK"
    ]
    return "; ".join(failed) if failed else "unknown"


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


def verify_sonar_gate(
    metadata_path: Path,
    token: str,
    timeout_seconds: int = 600,
    poll_seconds: int = 5,
    http_get: Callable[[str, str], dict[str, Any]] = _http_get_json,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    summary_path: str | None = None,
    report_path: Path | None = None,
) -> str:
    payload: dict[str, Any] = {
        "schemaVersion": 1,
        "status": "failure",
        "projectKey": None,
        "ceTaskId": None,
        "analysisId": None,
        "gateStatus": "unknown",
        "conditions": [],
        "error": None,
    }
    try:
        if not token:
            raise SonarGateError("SONAR_TOKEN is required to verify the SonarCloud quality gate.")
        project_key, server_url, ce_task_id = parse_metadata(metadata_path)
        payload["projectKey"] = project_key
        payload["ceTaskId"] = ce_task_id
        analysis_id = _wait_for_analysis_id(
            server_url,
            ce_task_id,
            token,
            timeout_seconds,
            poll_seconds,
            http_get,
            sleep,
            clock,
        )
        payload["analysisId"] = analysis_id
        if not analysis_id or analysis_id == "null":
            raise SonarGateError(f"SonarCloud task {ce_task_id} succeeded without an analysisId.")
        gate_json = http_get(
            f"{server_url}/api/qualitygates/project_status?analysisId={analysis_id}", token
        )
        project_status = (
            gate_json.get("projectStatus") if isinstance(gate_json.get("projectStatus"), dict) else {}
        )
        gate_status = str(project_status.get("status") or "")
        conditions = _gate_conditions(project_status)
        payload["gateStatus"] = gate_status or "unknown"
        payload["conditions"] = conditions
        _append_summary(
            summary_path, _summary_lines(project_key, analysis_id, gate_status, conditions)
        )
        if gate_status != "OK":
            message = (
                f"SonarCloud quality gate did not pass for analysis {analysis_id} "
                f"(status: {gate_status or 'unknown'}). {_failed_conditions(conditions)}"
            )
            payload["error"] = message
            _write_report(report_path, payload)
            raise SonarGateError(message)
        payload["status"] = "success"
        _write_report(report_path, payload)
        return f"SonarCloud quality gate passed for analysis {analysis_id} (project {project_key})."
    except SonarGateError as error:
        payload["status"] = "failure"
        payload["error"] = str(error)
        _write_report(report_path, payload)
        raise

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
            summary_path=os.environ.get("GITHUB_STEP_SUMMARY"),
            report_path=Path(report_path) if report_path else None,
        )
    except SonarGateError as error:
        print(f"::error::{error}", flush=True)
        return 1
    print(message)
    return 0
