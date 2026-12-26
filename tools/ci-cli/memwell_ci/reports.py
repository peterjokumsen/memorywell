"""Versioned, machine-readable CI reporting contract and aggregation.

Contract v1 has two kinds:
- ``ci-producer-report``: written by each CI job from real step/tool evidence.
- ``ci-workflow-report``: aggregated from validated producer reports by the
  always-evaluated ``required`` job.

Reporting is informational for optional metrics and never changes a task,
job or gate result. The ``required`` job remains the authoritative merge gate;
SonarCloud's exact quality-gate verification is unchanged. See
``docs/CI_REPORTING.md`` for fields, units, provenance and unavailable states.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import math
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

from . import dashboard, diagnostics, evidence, sonar_scanner
from .validation import ValidationError, sanitize_text

SCHEMA_VERSION = 1
PRODUCER_KIND = "ci-producer-report"
WORKFLOW_KIND = "ci-workflow-report"

PRODUCERS = (
    "preflight",
    "validate",
    "web-e2e",
    "bff-e2e",
    "sonar",
    "ci-image",
    "required",
)
# ci-image is retained only to read historical report artifacts; live CI no
# longer produces or requires it.
CURRENT_PRODUCERS = (
    "preflight",
    "validate",
    "web-e2e",
    "bff-e2e",
    "sonar",
    "required",
)
PRODUCER_LABELS = {
    "preflight": "Validate Nx affected dependencies",
    "validate": "Validate Nx workspace",
    "web-e2e": "E2E (web)",
    "bff-e2e": "E2E (BFF)",
    "sonar": "SonarCloud analysis",
    "ci-image": "CI image validation",
    "required": "Required",
}

GLOBAL_STATUSES = {
    "success",
    "failure",
    "cancelled",
    "skipped",
    "not-run",
    "not-applicable",
    "blocked",
    "unavailable",
    "unknown",
}
CHECK_STATUSES = {
    "success",
    "failure",
    "cancelled",
    "skipped",
    "not-run",
    "not-applicable",
    "blocked",
    "unavailable",
    "unknown",
}
TASK_STATUSES = {"success", "failure", "skipped", "cancelled", "unknown"}
CACHE_STATES = {
    "local-hit",
    "remote-hit",
    "miss",
    "non-cacheable",
    "none",
    "unknown",
}
EXECUTION_MODES = {
    "local",
    "distributed",
    "local-fallback",
    "no-cloud",
    "cache-only",
    "no-op",
    "unknown",
}
TEST_STATUSES = {
    "passed",
    "failed",
    "empty",
    "not-run",
    "not-collected",
    "unavailable",
    "invalid",
    "unknown",
}
COVERAGE_GROUP_STATUSES = {"available", "unavailable", "invalid", "not-applicable"}
BASELINE_STATUSES = {
    "valid",
    "available",
    "unavailable",
    "awaiting-baseline",
    "incompatible",
    "invalid",
    "unknown",
}
COMPARISON_STATUSES = {
    "compared",
    "failed",
    "not-run",
    "awaiting-baseline",
    "unavailable",
    "invalid",
    "unknown",
}
CAPTURE_STATUSES = {"succeeded", "failed", "not-run", "invalid", "unknown"}
CLOUD_STATES = {
    "enabled",
    "disabled",
    "bypassed",
    "auth-failed",
    "quota-exhausted",
    "cloud-outage",
    "outage",
    "worker-startup-failed",
    "unavailable",
    "unknown",
}
EVENTS = {
    "push",
    "pull_request",
    "merge_group",
    "workflow_dispatch",
    "schedule",
    "unknown",
}
SEVERITIES = {"error", "warning", "info"}
LINK_KINDS = {"run", "job", "artifact", "cloud", "report", "docs", "check", "pages"}
MAX_CHECKS = 100
MAX_LINKS = 100
MAX_DIAGNOSTICS = 100
MAX_TESTS = 100
MAX_INVOCATIONS = 20
MAX_PRODUCERS = 20
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
URL_RE = re.compile(r"^https?://[^\s<>\"']+$")
DURATION_RE = re.compile(r"^\d+(?:\.\d+)?$")
MAX_TEXT = 20000
COLLECTED_BY = "tools/ci-cli memwell_ci.reports v1"
WORKFLOW_RUN_LABEL = "Workflow run"
SCOPE_UNAVAILABLE = "scope unavailable"
NX_OUTPUT_LOG = "nx-output.log"


def utc_now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _s(value: Any, max_chars: int = 500) -> str:
    return sanitize_text(str(value if value is not None else ""), max_chars)


def _env(env: dict[str, str], name: str, default: str = "") -> str:
    return str(env.get(name, default) or "").strip()


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _parse_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text or not DURATION_RE.match(text):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _outcome_status(value: str) -> str:
    mapping = {
        "success": "success",
        "failure": "failure",
        "cancelled": "cancelled",
        "skipped": "skipped",
        "neutral": "not-applicable",
    }
    return mapping.get((value or "").strip().lower(), "unknown")


def _result_status(value: str) -> str:
    mapping = {
        "success": "success",
        "failure": "failure",
        "cancelled": "cancelled",
        "skipped": "skipped",
        "timed_out": "failure",
    }
    return mapping.get((value or "").strip().lower(), "unknown")


def _valid_url(value: str) -> bool:
    if not value or len(value) > 2000 or not URL_RE.match(value):
        return False
    parsed = urllib.parse.urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _link(label: str, url: str, kind: str) -> dict[str, str] | None:
    cleaned = _s(url, 2000)
    if not _valid_url(cleaned):
        return None
    clean_kind = kind if kind in LINK_KINDS else "report"
    return {"label": _s(label, 200), "url": cleaned, "kind": clean_kind}


def _safe_links(links: Iterable[dict[str, str] | None]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in links:
        if not item:
            continue
        key = (item["label"], item["url"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= MAX_LINKS:
            break
    return result


def _diagnostic(
    severity: str, code: str, message: str, *, check_id: str | None = None, url: str | None = None
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "severity": severity if severity in SEVERITIES else "info",
        "code": _s(code, 100),
        "message": _s(message, 1000),
    }
    if check_id:
        record["checkId"] = _s(check_id, 100)
    if url and _valid_url(_s(url, 2000)):
        record["url"] = _s(url, 2000)
    return record


def _clean_diagnostic_item(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    cleaned = _diagnostic(
        str(item.get("severity") or "info"),
        str(item.get("code") or "diagnostic"),
        str(item.get("message") or ""),
        check_id=str(item.get("checkId") or "") or None,
        url=str(item.get("url") or "") or None,
    )
    if not cleaned["message"]:
        return None
    return cleaned


def _dedupe_diagnostics(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {"error": 0, "warning": 1, "info": 2}
    sorted_items = sorted(
        items, key=lambda value: order.get(str(value.get("severity")), 9)
    )
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in sorted_items:
        cleaned = _clean_diagnostic_item(item)
        if cleaned is None:
            continue
        key = (cleaned["severity"], cleaned["code"], cleaned["message"])
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) >= MAX_DIAGNOSTICS:
            break
    return result


def _check(
    check_id: str,
    label: str,
    required: bool,
    outcome: str,
    *,
    reason: str | None = None,
    duration_seconds: float | None = None,
) -> dict[str, Any]:
    return {
        "id": _s(check_id, 100),
        "label": _s(label, 200),
        "required": bool(required),
        "status": _outcome_status(outcome),
        "durationSeconds": duration_seconds,
        "reason": _s(reason, 500) if reason else None,
    }


def _env_check(
    env: dict[str, str],
    check_id: str,
    label: str,
    env_name: str,
    *,
    required: bool = True,
    not_applicable_reason_env: str | None = None,
) -> dict[str, Any] | None:
    if env_name not in env:
        return None
    outcome = _env(env, env_name)
    reason = None
    if outcome == "skipped" and not_applicable_reason_env:
        reason = _env(env, not_applicable_reason_env)
    item = _check(check_id, label, required, outcome, reason=reason)
    if outcome == "skipped" and reason:
        item["status"] = "not-applicable"
    elif outcome == "skipped":
        item["reason"] = "Skipped before completion (condition or upstream step failure)."
    return item


def _event_name(env: dict[str, str]) -> str:
    event = _env(env, "RUN_EVENT") or _env(env, "GITHUB_EVENT_NAME") or "unknown"
    return event if event in EVENTS else "unknown"


def _run_candidate(env: dict[str, str]) -> dict[str, Any]:
    sha = _env(env, "CANDIDATE_SHA") or _env(env, "GITHUB_SHA")
    ref = (
        _env(env, "CANDIDATE_REF")
        or _env(env, "GITHUB_HEAD_REF")
        or _env(env, "GITHUB_REF_NAME")
    )
    base_ref = _env(env, "BASE_REF") or _env(env, "GITHUB_BASE_REF")
    base_sha = _env(env, "BASE_SHA")
    pr_number = _parse_int(_env(env, "PR_NUMBER"))
    return {
        "sha": sha,
        "ref": _s(ref, 200),
        "baseRef": _s(base_ref, 200),
        "baseSha": _s(base_sha, 40),
        "pullRequest": pr_number if pr_number > 0 else None,
    }


def _run_context(env: dict[str, str]) -> dict[str, Any]:
    repository = _env(env, "RUN_REPOSITORY") or _env(env, "GITHUB_REPOSITORY") or "unknown/unknown"
    run_id = _parse_int(_env(env, "RUN_ID") or _env(env, "GITHUB_RUN_ID"))
    run_attempt = _parse_int(_env(env, "RUN_ATTEMPT") or _env(env, "GITHUB_RUN_ATTEMPT"), 1)
    server = _env(env, "GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_url = _env(env, "RUN_URL")
    if not run_url and run_id:
        run_url = f"{server}/{repository}/actions/runs/{run_id}"
    return {
        "repository": _s(repository, 200),
        "workflow": _s(_env(env, "RUN_WORKFLOW") or "ci", 100),
        "runId": run_id,
        "runAttempt": run_attempt if run_attempt >= 1 else 1,
        "event": _event_name(env),
        "url": _s(run_url, 2000),
        "candidate": _run_candidate(env),
    }


def _first_env(env: dict[str, str], *keys: str) -> str:
    for key in keys:
        value = _env(env, key)
        if value:
            return value
    return ""


def _norm_scope_mode(value: str) -> str:
    return value if value in {"affected", "full", "unknown"} else "unknown"


def _norm_scope_status(value: str) -> str:
    return (
        value
        if value in {"planned", "empty", "full", "conservative", "unknown"}
        else "unknown"
    )


def _scope_from_env(env: dict[str, str]) -> dict[str, Any] | None:
    keys = (
        "HEAD",
        "SCOPE_HEAD",
        "SCOPE_MODE",
        "INCREMENTAL_MODE",
        "CUMULATIVE_MODE",
        "SCOPE_INCREMENTAL_BASE",
        "INCREMENTAL_BASE",
        "SCOPE_CUMULATIVE_BASE",
        "CUMULATIVE_BASE",
    )
    if not any(key in env for key in keys):
        return None
    legacy_mode = _norm_scope_mode(_env(env, "SCOPE_MODE") or "unknown")
    incremental_mode = _norm_scope_mode(
        _first_env(env, "INCREMENTAL_MODE", "SCOPE_MODE") or "unknown"
    )
    cumulative_mode = _norm_scope_mode(
        _first_env(env, "CUMULATIVE_MODE", "VALIDATION_MODE", "SCOPE_MODE")
        or incremental_mode
    )
    incremental_reason = _s(
        _first_env(env, "INCREMENTAL_REASON", "SCOPE_REASON"), 200
    )
    cumulative_reason = _s(
        _first_env(
            env, "CUMULATIVE_REASON", "VALIDATION_REASON", "SCOPE_REASON"
        ),
        200,
    )
    head = _s(_first_env(env, "HEAD", "SCOPE_HEAD"), 40)
    incremental_base = _s(
        _first_env(env, "INCREMENTAL_BASE", "SCOPE_INCREMENTAL_BASE"), 40
    )
    cumulative_base = _s(
        _first_env(
            env, "CUMULATIVE_BASE", "SCOPE_CUMULATIVE_BASE", "SCOPE_BASE"
        ),
        40,
    )
    incremental_status = _norm_scope_status(_env(env, "INCREMENTAL_STATUS"))
    cumulative_status = _norm_scope_status(_env(env, "CUMULATIVE_STATUS"))
    return {
        # Compatibility fields retained for existing consumers/fixtures.
        "mode": cumulative_mode or legacy_mode,
        "reason": cumulative_reason or incremental_reason,
        "validationMode": cumulative_mode,
        "validationReason": cumulative_reason,
        "base": cumulative_base,
        "head": head,
        "incrementalBase": incremental_base,
        "cumulativeBase": cumulative_base,
        "incremental": {
            "mode": incremental_mode,
            "base": incremental_base,
            "head": head,
            "reason": incremental_reason,
            "status": incremental_status,
        },
        "cumulative": {
            "mode": cumulative_mode,
            "base": cumulative_base,
            "head": head,
            "reason": cumulative_reason,
            "status": cumulative_status,
        },
    }


def _derive_producer_status(statuses: list[str]) -> str:
    for state in ("failure", "cancelled", "blocked"):
        if state in statuses:
            return state
    for item in statuses:
        if item in {"unknown", "unavailable"}:
            return "unknown"
    return "success" if statuses else "unknown"


def _producer_status(env: dict[str, str], checks: list[dict[str, Any]]) -> str:
    direct = {
        "success": "success",
        "failure": "failure",
        "cancelled": "cancelled",
        "skipped": "skipped",
    }
    job_status = _env(env, "JOB_STATUS").lower()
    if job_status in direct:
        return direct[job_status]
    statuses = [item["status"] for item in checks if item.get("required")]
    return _derive_producer_status(statuses)


def _check_outcome(env: dict[str, str], key: str, exit_file: Path | None = None) -> int | None:
    if exit_file is not None and exit_file.is_file():
        value = _parse_int(exit_file.read_text(encoding="utf-8", errors="replace").strip(), -1)
        if value >= 0:
            return value
    outcome = _env(env, key)
    if outcome == "success":
        return 0
    if outcome == "failure":
        return 1
    return None


def _credits_evidence(
    cloud_state: str, execution_mode: str, resource_status: str
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "unavailable",
        "measured": None,
        "reason": "Nx Cloud credit usage is owner billing data; CI tokens do not expose a reliable measured balance.",
        "estimate": None,
    }
    if cloud_state == "enabled" and execution_mode not in {"no-cloud", "local-fallback"}:
        if execution_mode == "distributed":
            estimate = None
            basis = "Published BYO CI pricing (2026-12-23) includes 500 per CIPE plus worker-minute and resource-report rates; worker minutes are measured separately when available."
        else:
            estimate = {
                "credits": 510,
                "kind": "estimate",
                "basis": "Published BYO CI pricing (2026-12-23): 500 credits per CI pipeline execution + 10 credits per non-distributed resource report on the same machine.",
                "components": [
                    {"name": "ci-pipeline-execution", "credits": 500},
                    {"name": "non-distributed-resource-report", "credits": 10},
                ],
                "excludes": "Other CI runs, provisioning/idle/shutdown and any unmeasured usage.",
            }
            basis = estimate["basis"]
        if estimate is not None:
            result["estimate"] = estimate
        result["estimateBasis"] = basis
    else:
        result["estimateBasis"] = "No credit estimate issued because Cloud execution/resource reporting is disabled, bypassed or unavailable for this invocation."
    if resource_status == "available":
        result["resourceReportCharged"] = (
            "estimated" if cloud_state == "enabled" else "unknown"
        )
    return result


TASK_STATUS_AGG_KEYS = {
    "success": "passed",
    "failure": "failed",
    "skipped": "skipped",
    "cancelled": "cancelled",
}
TASK_CACHE_AGG_KEYS = {
    "local-hit": "localCacheHits",
    "remote-hit": "remoteCacheHits",
    "miss": "cacheMisses",
    "non-cacheable": "nonCacheable",
    "unknown": "unknownCache",
}


def _empty_nx_totals() -> dict[str, Any]:
    return {
        "invocations": 0,
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "cancelled": 0,
        "unknown": 0,
        "localCacheHits": 0,
        "remoteCacheHits": 0,
        "cacheMisses": 0,
        "nonCacheable": 0,
        "unknownCache": 0,
        "cacheableObserved": 0,
        "cacheHitRatePercent": None,
        "cacheHitRateDenominator": "cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)",
        "tasksTruncated": False,
        "incompatibleData": False,
        "availableInvocations": 0,
        "unavailableInvocations": 0,
        "incompleteInvocations": 0,
        "tasksAvailable": False,
    }


def _unique_invocations(invocations: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], int]:
    unique: dict[str, dict[str, Any]] = {}
    invalid = 0
    for index, invocation in enumerate(invocations):
        if not isinstance(invocation, dict):
            invalid += 1
            continue
        invocation_id = str(invocation.get("id") or f"invocation-{index}")
        if invocation_id in unique:
            if unique[invocation_id] != invocation:
                invalid += 1
            continue
        unique[invocation_id] = invocation
    return unique, invalid


def _new_breakdown(key_name: str, key: str) -> dict[str, Any]:
    return {
        key_name: key,
        "tasks": 0,
        "failed": 0,
        "cacheHits": 0,
        "cacheMisses": 0,
    }


def _breakdown_entry(
    mapping: dict[str, dict[str, Any]], key_name: str, key: str
) -> dict[str, Any]:
    entry = mapping.get(key)
    if entry is None:
        entry = _new_breakdown(key_name, key)
        mapping[key] = entry
    return entry


def _update_breakdown_entry(
    entry: dict[str, Any], status: str, cache: str
) -> None:
    entry["tasks"] += 1
    if status == "failure":
        entry["failed"] += 1
    if cache in {"local-hit", "remote-hit"}:
        entry["cacheHits"] += 1
    elif cache == "miss":
        entry["cacheMisses"] += 1


def _record_task_breakdowns(
    state: dict[str, Any], project: str, target: str, status: str, cache: str
) -> None:
    project_entry = _breakdown_entry(state["byProject"], "project", project)
    target_entry = _breakdown_entry(state["byTarget"], "target", target)
    _update_breakdown_entry(project_entry, status, cache)
    _update_breakdown_entry(target_entry, status, cache)


def _record_task_detail(
    state: dict[str, Any],
    task: dict[str, Any],
    project: str,
    target: str,
    status: str,
    duration: float | None,
) -> None:
    task_id = str(task.get("id") or "")
    details = {
        "id": task_id,
        "project": project,
        "target": target,
        "status": status,
        "cache": str(task.get("cache") or "unknown"),
        "durationSeconds": duration,
    }
    started = task.get("startedAt")
    finished = task.get("finishedAt")
    if isinstance(started, str) and started:
        details["startedAt"] = started
    if isinstance(finished, str) and finished:
        details["finishedAt"] = finished
    if status == "failure":
        state["failed"].append(details)
    if duration is not None:
        state["slowest"].append(details)


def _record_aggregate_task(state: dict[str, Any], task: Any) -> None:
    if not isinstance(task, dict):
        state["invalid"] += 1
        return
    project = str(task.get("project") or "unknown")
    target = str(task.get("target") or "unknown")
    status = str(task.get("status") or "unknown")
    cache = str(task.get("cache") or "unknown")
    duration = _parse_float(task.get("durationSeconds"))
    totals = state["totals"]
    totals["total"] += 1
    totals[TASK_STATUS_AGG_KEYS.get(status, "unknown")] += 1
    cache_key = TASK_CACHE_AGG_KEYS.get(cache)
    if cache_key:
        totals[cache_key] += 1
    _record_task_breakdowns(state, project, target, status, cache)
    _record_task_detail(state, task, project, target, status, duration)


def _aggregate_invocation(state: dict[str, Any], invocation: dict[str, Any]) -> None:
    totals = state["totals"]
    tasks = invocation.get("tasks")
    if invocation.get("available") is False or not isinstance(tasks, list):
        totals["unavailableInvocations"] += 1
        totals["incompatibleData"] = True
        return
    totals["availableInvocations"] += 1
    if invocation.get("metadataComplete") is False:
        totals["incompleteInvocations"] += 1
        totals["incompatibleData"] = True
    summary = invocation.get("summary")
    if isinstance(summary, dict) and summary.get("tasksTruncated"):
        totals["tasksTruncated"] = True
    for task in tasks:
        _record_aggregate_task(state, task)


def _finalize_nx_aggregate(state: dict[str, Any]) -> dict[str, Any]:
    totals = state["totals"]
    denominator = totals["localCacheHits"] + totals["remoteCacheHits"] + totals["cacheMisses"]
    totals["cacheableObserved"] = denominator
    if denominator > 0:
        hits = totals["localCacheHits"] + totals["remoteCacheHits"]
        totals["cacheHitRatePercent"] = round(hits / denominator * 100, 2)
    slowest = sorted(
        state["slowest"], key=lambda item: item["durationSeconds"], reverse=True
    )[:10]
    by_project = sorted(
        state["byProject"].values(), key=lambda item: (-item["tasks"], item["project"])
    )[:100]
    by_target = sorted(
        state["byTarget"].values(), key=lambda item: (-item["tasks"], item["target"])
    )[:50]
    aggregate = {
        **totals,
        "tasksAvailable": totals["availableInvocations"] > 0,
        "invalidTaskEntries": state["invalid"],
        "slowestTasks": slowest,
        "failedTasks": state["failed"][:50],
        "byProject": by_project,
        "byTarget": by_target,
    }
    if totals["availableInvocations"] == 0 and totals["unavailableInvocations"] > 0:
        for key in NX_COUNT_FIELDS:
            aggregate[key] = None
        aggregate["cacheHitRatePercent"] = None
    return aggregate


def aggregate_nx_invocations(invocations: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate compatible invocations without double-counting invocation IDs."""
    unique, invalid = _unique_invocations(invocations)
    totals = _empty_nx_totals()
    totals["invocations"] = len(unique)
    state: dict[str, Any] = {
        "totals": totals,
        "byProject": {},
        "byTarget": {},
        "slowest": [],
        "failed": [],
        "invalid": invalid,
    }
    for invocation in unique.values():
        _aggregate_invocation(state, invocation)
    return _finalize_nx_aggregate(state)


def _nx_cloud_state(
    env: dict[str, str], log_text: str
) -> dict[str, Any]:
    if _env(env, "NX_NO_CLOUD").lower() == "true":
        return {
            "state": "disabled",
            "reason": "NX_NO_CLOUD=true (fork, no-cloud mode or local fallback).",
        }
    if _env(env, "FRESH_VALIDATION").lower() == "true":
        return {
            "state": "bypassed",
            "reason": "Fresh validation uses --skip-nx-cache, which bypasses Nx Cloud for the invocation.",
        }
    token_present = bool(_env(env, "NX_CLOUD_ACCESS_TOKEN") or _env(env, "NX_CLOUD_AUTH_TOKEN"))
    if not token_present:
        return {
            "state": "unavailable",
            "reason": "No Nx Cloud access token was available to this job.",
        }
    error_state = evidence.classify_cloud_error(log_text)
    if error_state:
        return {
            "state": error_state,
            "reason": {
                "auth-failed": "Nx Cloud rejected authentication/authorization.",
                "quota-exhausted": "Nx Cloud reported quota/credit exhaustion.",
                "cloud-outage": "Nx Cloud was unreachable or returned an infrastructure error.",
                "worker-startup-failed": "Nx Cloud worker startup failed.",
            }.get(error_state, "Nx Cloud returned an error."),
        }
    match = re.search(r"https?://cloud\.nx\.app/cipes/[A-Za-z0-9-]+", log_text or "")
    result: dict[str, Any] = {
        "state": "enabled",
        "reason": "Nx Cloud invocation used workspace credentials.",
    }
    if match:
        result["runUrl"] = match.group(0)
    else:
        result["reason"] = "Nx Cloud invocation used workspace credentials; CIPE link was not captured."
    return result


def _default_execution_reason(env: dict[str, str]) -> str:
    if _env(env, "FRESH_VALIDATION").lower() == "true":
        return "Fresh validation bypasses Nx cache."
    if _env(env, "NX_NO_CLOUD").lower() == "true":
        return "No-cloud local execution."
    return "Non-distributed local Nx execution."


def _read_report_text(path: Path, limit: int) -> str:
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _scope_or_default(env: dict[str, str]) -> dict[str, Any]:
    scope = _scope_from_env(env)
    if scope is not None:
        return scope
    head = _env(env, "CANDIDATE_SHA")
    return {
        "mode": "unknown",
        "reason": SCOPE_UNAVAILABLE,
        "validationMode": "unknown",
        "validationReason": SCOPE_UNAVAILABLE,
        "base": "",
        "head": head,
        "incrementalBase": "",
        "cumulativeBase": "",
        "incremental": {
            "mode": "unknown",
            "base": "",
            "head": head,
            "reason": SCOPE_UNAVAILABLE,
            "status": "unknown",
        },
        "cumulative": {
            "mode": "unknown",
            "base": "",
            "head": head,
            "reason": SCOPE_UNAVAILABLE,
            "status": "unknown",
        },
    }


def _load_exec_meta(report_dir: Path) -> dict[str, Any] | None:
    meta, _ = _load_json_object(report_dir / "nx-exec.json")
    if isinstance(meta, dict) and meta.get("schemaVersion") == 1:
        return meta
    return None


def _exec_info(meta: dict[str, Any] | None) -> dict[str, Any]:
    info: dict[str, Any] = {
        "mode": None,
        "reason": None,
        "cloudState": None,
        "fallback": None,
        "workers": None,
        "workerCounts": None,
    }
    if meta is None:
        return info
    if meta.get("executionMode") in EXECUTION_MODES:
        info["mode"] = meta["executionMode"]
    if meta.get("executionReason"):
        info["reason"] = str(meta["executionReason"])
    if meta.get("cloudState") in CLOUD_STATES:
        info["cloudState"] = meta["cloudState"]
    for key in ("fallback", "workers", "workerCounts"):
        if isinstance(meta.get(key), dict):
            info[key] = meta[key]
    return info


def _validate_execution(env: dict[str, str], exec_info: dict[str, Any]) -> tuple[str, str]:
    execution_mode = _env(env, "NX_EXECUTION_MODE") or exec_info.get("mode") or "local"
    if execution_mode not in EXECUTION_MODES:
        execution_mode = "unknown"
    reason = (
        _env(env, "NX_EXECUTION_REASON")
        or exec_info.get("reason")
        or _default_execution_reason(env)
    )
    return execution_mode, reason


def _validate_invocation_command(env: dict[str, str], scope: dict[str, Any]) -> str:
    command = _env(env, "NX_COMMAND")
    if command:
        return command
    mode = "run-many" if scope["validationMode"] == "full" else "affected"
    parallel = _env(env, "NX_PARALLEL", "2")
    return f"nx {mode} -t lint build format:check test:coverage --parallel={parallel}"


def _validate_invocation(
    report_dir: Path,
    env: dict[str, str],
    scope: dict[str, Any],
    auto_discover_nx: bool,
    execution_mode: str,
    *,
    invocation_id: str = "nx-validation",
    command: str | None = None,
    scope_mode: str | None = None,
) -> dict[str, Any]:
    log_path = report_dir / NX_OUTPUT_LOG
    return evidence.collect_nx_invocation(
        report_dir,
        evidence.load_cacheability(Path.cwd()),
        invocation_id=invocation_id,
        command=command if command is not None else _validate_invocation_command(env, scope),
        exit_code=_check_outcome(env, "NX_OUTCOME", report_dir / "nx-exit-code.txt"),
        scope=scope_mode if scope_mode is not None else scope["validationMode"],
        mode=execution_mode,
        log_path=log_path,
        auto_discover=auto_discover_nx,
    )


def _combined_nx_outcome(env: dict[str, str]) -> str:
    incremental = _env(env, "NX_INCREMENTAL_OUTCOME").lower()
    cumulative = _env(env, "NX_CUMULATIVE_OUTCOME").lower()
    if incremental or cumulative:
        if not incremental or not cumulative:
            return "unknown"
        values = (incremental, cumulative)
        if "failure" in values:
            return "failure"
        if "cancelled" in values:
            return "cancelled"
        if "skipped" in values:
            return "skipped"
        if all(value == "success" for value in values):
            return "success"
        return "unknown"
    return _env(env, "NX_OUTCOME")


def _meta_text(meta: Any, key: str) -> str:
    if not isinstance(meta, dict):
        return ""
    value = meta.get(key)
    return value if isinstance(value, str) else ""


def _meta_attempt_command(meta: Any) -> str:
    attempts = meta.get("attempts") if isinstance(meta, dict) else None
    if not isinstance(attempts, list):
        return ""
    for attempt in reversed(attempts):
        if not isinstance(attempt, dict):
            continue
        value = attempt.get("command")
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _meta_targets(meta: Any, default_targets: tuple[str, ...]) -> list[str]:
    raw_targets = meta.get("targets") if isinstance(meta, dict) else None
    if isinstance(raw_targets, list) and raw_targets:
        return [str(item) for item in raw_targets if isinstance(item, str)]
    return list(default_targets)


def _phase_command(
    env: dict[str, str],
    phase_name: str,
    side: dict[str, Any],
    meta: dict[str, Any] | None,
    default_targets: tuple[str, ...],
) -> str:
    explicit = _env(env, f"NX_{phase_name.upper()}_COMMAND")
    if explicit:
        return explicit
    attempt_command = _meta_attempt_command(meta)
    if attempt_command:
        return attempt_command
    mode = _meta_text(meta, "mode") or str(side.get("mode") or "affected")
    base = _meta_text(meta, "base") or str(side.get("base") or "")
    head = _meta_text(meta, "head") or str(side.get("head") or "")
    target_text = " ".join(_meta_targets(meta, default_targets))
    parallel = _env(env, "NX_PARALLEL", "2")
    if mode == "full":
        return f"nx run-many -t {target_text} --parallel={parallel}"
    if mode == "affected" and base and head:
        return (
            f"nx affected -t {target_text} --base={base} --head={head} "
            f"--parallel={parallel}"
        )
    return f"nx {mode} -t {target_text} --parallel={parallel}"


DUAL_VALIDATION_PHASES = (
    ("incremental", "NX_INCREMENTAL_OUTCOME", ("lint", "build", "format:check")),
    ("cumulative", "NX_CUMULATIVE_OUTCOME", ("test:coverage",)),
)


def _phase_env(env: dict[str, str], outcome_key: str) -> dict[str, str]:
    phase_env = dict(env)
    outcome = _env(env, outcome_key)
    if outcome:
        phase_env["NX_OUTCOME"] = outcome
    return phase_env


def _phase_metadata(phase_dir: Path) -> dict[str, Any] | None:
    meta_raw, _ = _load_json_object(phase_dir / "nx-exec.json")
    return meta_raw if isinstance(meta_raw, dict) else None


def _phase_scope_values(
    scope: dict[str, Any], phase_name: str
) -> tuple[dict[str, Any], str, str, str]:
    side = scope.get(phase_name)
    side_dict = side if isinstance(side, dict) else {}
    mode = str(side_dict.get("mode") or scope.get("mode") or "affected")
    base = str(side_dict.get("base") or "")
    head = str(side_dict.get("head") or scope.get("head") or "")
    return side_dict, mode, base, head


def _phase_entry(
    *,
    phase_name: str,
    mode: str,
    base: str,
    head: str,
    targets: list[str],
    invocation: dict[str, Any],
    execution_mode: str,
    execution_reason: str,
    cloud: dict[str, Any],
    resource: dict[str, Any],
    exec_info: dict[str, Any],
    phase_env: dict[str, str],
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": phase_name,
        "scopeMode": mode,
        "base": base,
        "head": head,
        "targets": targets,
        "invocationId": invocation["id"],
        "executionMode": execution_mode,
        "executionReason": _s(execution_reason, 500),
        "cloud": cloud,
        "resourceUsage": resource,
    }
    workers = _workers_evidence(exec_info)
    if workers is not None:
        entry["workers"] = workers
    fallback = _fallback_evidence(
        phase_env, execution_mode, execution_reason, exec_info
    )
    if fallback is not None:
        entry["fallback"] = fallback
    return entry


def _collect_dual_phase(
    report_dir: Path,
    env: dict[str, str],
    scope: dict[str, Any],
    auto_discover_nx: bool,
    phase_name: str,
    outcome_key: str,
    default_targets: tuple[str, ...],
) -> tuple[dict[str, Any], dict[str, Any], str, dict[str, Any]]:
    phase_dir = report_dir / phase_name
    side, mode, base, head = _phase_scope_values(scope, phase_name)
    phase_env = _phase_env(env, outcome_key)
    meta = _phase_metadata(phase_dir)
    exec_info = _exec_info(_load_exec_meta(phase_dir))
    execution_mode, execution_reason = _validate_execution(phase_env, exec_info)
    invocation = _validate_invocation(
        phase_dir,
        phase_env,
        scope,
        auto_discover_nx,
        execution_mode,
        invocation_id=f"nx-{phase_name}",
        command=_phase_command(env, phase_name, side, meta, default_targets),
        scope_mode=mode,
    )
    phase_log = _read_report_text(phase_dir / NX_OUTPUT_LOG, 200000)
    cloud, resource = _validate_resource(
        phase_env,
        phase_dir,
        phase_log,
        execution_mode,
        execution_reason,
        exec_info,
        invocation,
    )
    entry = _phase_entry(
        phase_name=phase_name,
        mode=mode,
        base=base,
        head=head,
        targets=_meta_targets(meta, default_targets),
        invocation=invocation,
        execution_mode=execution_mode,
        execution_reason=execution_reason,
        cloud=cloud,
        resource=resource,
        exec_info=exec_info,
        phase_env=phase_env,
    )
    return invocation, entry, phase_log, exec_info


def _combined_phase_execution_mode(phases: list[dict[str, Any]]) -> str:
    modes = [str(item.get("executionMode") or "") for item in phases]
    for candidate in ("distributed", "local-fallback"):
        if candidate in modes:
            return candidate
    return modes[0] if modes else "unknown"


def _primary_phase_payload(primary: dict[str, Any] | None) -> dict[str, Any]:
    if primary is not None:
        return primary
    return {
        "cloud": {"state": "unavailable", "reason": "No validation phase metadata."},
        "resourceUsage": {
            "status": "unavailable",
            "reason": "No validation phase metadata.",
        },
    }


def _collect_dual_validation_phases(
    report_dir: Path,
    env: dict[str, str],
    scope: dict[str, Any],
    auto_discover_nx: bool,
) -> dict[str, Any]:
    invocations: list[dict[str, Any]] = []
    phases: list[dict[str, Any]] = []
    logs: list[str] = []
    primary: dict[str, Any] | None = None
    primary_exec_info: dict[str, Any] = _exec_info(None)
    for phase_name, outcome_key, default_targets in DUAL_VALIDATION_PHASES:
        invocation, entry, phase_log, exec_info = _collect_dual_phase(
            report_dir,
            env,
            scope,
            auto_discover_nx,
            phase_name,
            outcome_key,
            default_targets,
        )
        phases.append(entry)
        invocations.append(invocation)
        if phase_log:
            logs.append(phase_log)
        if primary is None:
            primary = entry
            primary_exec_info = exec_info
    safe_primary = _primary_phase_payload(primary)
    return {
        "invocations": invocations,
        "phases": phases,
        "logText": "\n".join(logs),
        "executionMode": _combined_phase_execution_mode(phases),
        "executionReason": "; ".join(
            f"{item['name']}: {item['executionReason']}" for item in phases
        ),
        "cloud": safe_primary["cloud"],
        "resourceUsage": safe_primary["resourceUsage"],
        "execInfo": primary_exec_info,
    }


def _resource_unavailable(execution_mode: str, cloud_state: str) -> bool:
    if execution_mode in {"no-cloud", "local-fallback"}:
        return True
    unavailable_states = {
        "disabled",
        "bypassed",
        "unavailable",
        "auth-failed",
        "quota-exhausted",
        "cloud-outage",
        "outage",
        "worker-startup-failed",
    }
    return cloud_state in unavailable_states


def _cloud_with_exec_override(
    env: dict[str, str],
    log_text: str,
    execution_reason: str,
    exec_info: dict[str, Any],
) -> dict[str, Any]:
    cloud = _nx_cloud_state(env, log_text)
    override = exec_info.get("cloudState")
    if override in CLOUD_STATES:
        cloud = {
            "state": override,
            "reason": f"Recorded by nx-validate: {execution_reason}",
        }
        match = re.search(r"https?://cloud\.nx\.app/cipes/[A-Za-z0-9-]+", log_text or "")
        if match:
            cloud["runUrl"] = match.group(0)
    return cloud


def _max_workers(exec_info: dict[str, Any]) -> int | None:
    workers = exec_info.get("workers")
    if isinstance(workers, dict):
        counts = workers.get("counts")
        if isinstance(counts, dict) and isinstance(counts.get("maxWorkers"), int):
            return counts["maxWorkers"]
    counts = exec_info.get("workerCounts")
    if isinstance(counts, dict) and isinstance(counts.get("maxWorkers"), int):
        return counts["maxWorkers"]
    return None


def _apply_distributed_estimate(
    resource: dict[str, Any],
    invocation: dict[str, Any],
    max_workers: int | None,
    execution_mode: str,
) -> None:
    duration = invocation.get("durationSeconds")
    if execution_mode != "distributed" or not max_workers or duration is None:
        return
    worker_minutes = max_workers * float(duration) / 60.0
    billed_minutes = math.ceil(worker_minutes) if worker_minutes > 0 else 0
    worker_credits = billed_minutes * 10
    report_credits = 10 * max_workers
    basis = (
        "Estimate using published BYO CI rates (2026-12-23): 500 credits per "
        "CIPE, 10 credits per medium Linux AMD64 worker-minute, and 10 credits "
        "per worker resource report; worker minutes use max worker count x "
        "distributed Nx wall time rounded up to whole minutes once. Excludes "
        "worker startup/idle/shutdown, fewer workers than the template maximum, "
        "other runs and unmeasured usage. Not a billed amount."
    )
    resource["credits"]["estimate"] = {
        "credits": 500 + worker_credits + report_credits,
        "kind": "estimate",
        "basis": basis,
        "components": [
            {"name": "ci-pipeline-execution", "credits": 500},
            {
                "name": "worker-minutes-estimate",
                "credits": worker_credits,
                "workerMinutes": round(worker_minutes, 2),
                "billedWorkerMinutes": billed_minutes,
                "maxWorkers": max_workers,
            },
            {"name": "worker-resource-reports-estimate", "credits": report_credits},
        ],
        "excludes": (
            "Worker startup/idle/shutdown, fewer workers than the template "
            "maximum, other runs and unmeasured usage. Not a billed amount."
        ),
    }
    resource["credits"]["estimateBasis"] = basis


def _validate_resource(
    env: dict[str, str],
    report_dir: Path,
    log_text: str,
    execution_mode: str,
    execution_reason: str,
    exec_info: dict[str, Any],
    invocation: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    cloud = _cloud_with_exec_override(env, log_text, execution_reason, exec_info)
    resource = evidence.parse_resource_metrics(report_dir / "nx-metrics")
    if _resource_unavailable(execution_mode, cloud["state"]):
        resource = {
            "status": "unavailable",
            "source": "nx-cloud-local-metrics",
            "reason": (
                "Resource usage collection is unavailable because this invocation ran without Nx Cloud "
                f"({cloud['state']})."
            ),
        }
    resource["mode"] = "distributed" if execution_mode == "distributed" else "non-distributed"
    if execution_mode == "distributed" and resource.get("status") != "available":
        resource["status"] = "unavailable"
        resource["source"] = "nx-cloud-local-metrics"
        resource["reason"] = (
            "Worker CPU/memory timelines are collected in Nx Cloud's Resource usage reports; "
            "no coordinator-local metrics were captured. Open the Nx Cloud run's Resource usage tab."
        )
    if cloud.get("runUrl"):
        resource["runUrl"] = cloud["runUrl"]
    resource["credits"] = _credits_evidence(cloud["state"], execution_mode, resource["status"])
    _apply_distributed_estimate(
        resource, invocation, _max_workers(exec_info), execution_mode
    )
    return cloud, resource


def _workers_evidence(exec_info: dict[str, Any]) -> dict[str, Any] | None:
    workers = exec_info.get("workers")
    if not isinstance(workers, dict):
        return None
    result = dict(workers)
    counts = exec_info.get("workerCounts")
    if isinstance(counts, dict):
        result["counts"] = counts
    return result


def _fallback_evidence(
    env: dict[str, str],
    execution_mode: str,
    execution_reason: str,
    exec_info: dict[str, Any],
) -> dict[str, Any] | None:
    fallback = exec_info.get("fallback")
    if isinstance(fallback, dict) and fallback:
        return dict(fallback)
    if execution_mode != "local-fallback":
        return None
    return {
        "attempted": True,
        "used": True,
        "reason": _s(_env(env, "NX_FALLBACK_REASON") or execution_reason, 500),
    }


def _validate_nx_evidence(
    env: dict[str, str],
    execution_mode: str,
    execution_reason: str,
    cloud: dict[str, Any],
    invocation: dict[str, Any],
    aggregate: dict[str, Any],
    resource: dict[str, Any],
    exec_info: dict[str, Any],
) -> dict[str, Any]:
    nx_evidence: dict[str, Any] = {
        "executionMode": execution_mode,
        "executionReason": _s(execution_reason, 500),
        "cloud": cloud,
        "invocations": [invocation],
        "aggregate": aggregate,
        "resourceUsage": resource,
    }
    workers = _workers_evidence(exec_info)
    if workers is not None:
        nx_evidence["workers"] = workers
    fallback = _fallback_evidence(env, execution_mode, execution_reason, exec_info)
    if fallback is not None:
        nx_evidence["fallback"] = fallback
    return nx_evidence


def _validate_dual_nx_evidence(
    collection: dict[str, Any],
    aggregate: dict[str, Any],
) -> dict[str, Any]:
    nx_evidence: dict[str, Any] = {
        "executionMode": collection["executionMode"],
        "executionReason": _s(collection["executionReason"], 500),
        "cloud": collection["cloud"],
        "invocations": collection["invocations"],
        "aggregate": aggregate,
        "resourceUsage": collection["resourceUsage"],
        "phases": collection["phases"],
    }
    primary_phase = collection["phases"][0] if collection["phases"] else {}
    if isinstance(primary_phase.get("workers"), dict):
        nx_evidence["workers"] = primary_phase["workers"]
    if isinstance(primary_phase.get("fallback"), dict):
        nx_evidence["fallback"] = primary_phase["fallback"]
    return nx_evidence


VALIDATE_CHECK_SPECS = (
    ("pre-commit", "Fast pre-commit hooks", "PRE_COMMIT_OUTCOME", None),
    ("format-nx", "Nx formatting", "FORMAT_NX_OUTCOME", None),
    ("format-go", "Go formatting", "FORMAT_GO_OUTCOME", None),
    ("shell-logging", "Shell syntax, ShellCheck and logging", "SHELL_OUTCOME", None),
    ("conformance", "Nx conformance checks", "CONFORMANCE_OUTCOME", None),
    ("docs-duplication", "Documentation duplication", "DOCS_DUP_OUTCOME", None),
    (
        "nx-validation",
        "Unified Nx lint, build, format:check and test:coverage",
        "NX_OUTCOME",
        None,
    ),
    (
        "test-only-targets",
        "Test-only Nx test targets",
        "TEST_ONLY_OUTCOME",
        None,
    ),
    ("coverage-verification", "Mandatory coverage outputs", "VERIFY_COVERAGE_OUTCOME", None),
)
COVERAGE_SUMMARY_SPECS = (
    (
        "coverage-summary-python-backend",
        "Python backend coverage summary",
        "COVERAGE_PYTHON_BACKEND_OUTCOME",
    ),
    ("coverage-summary-web", "Web and agnostic coverage summary", "COVERAGE_WEB_OUTCOME"),
    ("coverage-summary-tools", "Tools coverage summary", "COVERAGE_TOOLS_OUTCOME"),
)


def _required_check(env: dict[str, str], spec: tuple[str, str, str, str | None]) -> dict[str, Any] | None:
    check_id, label, env_name, not_applicable_env = spec
    return _env_check(
        env,
        check_id,
        label,
        env_name,
        required=True,
        not_applicable_reason_env=not_applicable_env,
    )


def _validate_checks(env: dict[str, str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for spec in VALIDATE_CHECK_SPECS:
        item = _required_check(env, spec)
        if item is not None:
            checks.append(item)
    for check_id, label, env_name in COVERAGE_SUMMARY_SPECS:
        item = _env_check(env, check_id, label, env_name, required=False)
        if item is not None:
            checks.append(item)
    return checks


def _coverage_verification(report_dir: Path, env: dict[str, str]) -> tuple[str, list[str], bool, str]:
    outcome = _env(env, "VERIFY_COVERAGE_OUTCOME", "skipped")
    log_text = _read_report_text(report_dir / "coverage-verify.log", 50000)
    messages = [_s(line.strip(), 300) for line in log_text.splitlines() if line.strip()][:50]
    no_projects = "No test:coverage projects in scope" in log_text
    verification_status = _outcome_status(outcome)
    if outcome == "skipped" and not messages:
        verification_status = "not-run"
    return verification_status, messages, no_projects, log_text


def _go_coverage_group(report_dir: Path, env: dict[str, str]) -> dict[str, Any]:
    go_percent = _parse_float(_env(env, "GO_COVERAGE_PERCENT"))
    if go_percent is None:
        go_percent = _parse_float(_read_report_text(report_dir / "go-coverage-percent.txt", 200).strip())
    if go_percent is None:
        return {
            "id": "go-cli",
            "label": "Go CLI",
            "status": "unavailable",
            "reason": "Go statement coverage total was not captured.",
            "source": "go tool cover -func",
            "reports": [],
            "totals": None,
        }
    return {
        "id": "go-cli",
        "label": "Go CLI",
        "status": "available",
        "source": "go tool cover -func",
        "reports": [],
        "totals": {"linePercent": go_percent},
    }


def _coverage_groups(report_dir: Path, env: dict[str, str]) -> list[dict[str, Any]]:
    groups = [
        evidence.load_coverage_group(
            report_dir / "coverage-python-backend.json",
            "python-backend",
            "Python backend",
        ),
        evidence.load_coverage_group(
            report_dir / "coverage-web.json", "web-agnostic", "Web and agnostic libs"
        ),
        evidence.load_coverage_group(report_dir / "coverage-ci-cli.json", "ci-cli", "CI CLI"),
    ]
    groups.append(_go_coverage_group(report_dir, env))
    return groups


def _coverage_outcome(
    verification_status: str, no_projects: bool
) -> tuple[str, str | None]:
    if verification_status == "success" and no_projects:
        return "not-applicable", "No test:coverage projects were in scope; no coverage reports were required."
    if verification_status == "success":
        return "success", None
    if verification_status == "failure":
        return "failure", "Mandatory coverage output verification failed."
    return verification_status, "Coverage verification did not complete."


WORKSPACE_TEST_JUNIT_GLOBS = ("coverage/**/junit.xml", "TestResults/**/junit.xml")
MAX_WORKSPACE_TEST_FILES = 20
WORKSPACE_TEST_STATUSES = {"passed", "failed", "empty", "invalid", "unavailable"}
NX_COUNT_FIELDS = (
    "total",
    "passed",
    "failed",
    "skipped",
    "cancelled",
    "unknown",
    "localCacheHits",
    "remoteCacheHits",
    "cacheMisses",
    "nonCacheable",
    "unknownCache",
    "cacheableObserved",
)


def _workspace_junit_files() -> list[Path]:
    files: set[Path] = set()
    for pattern in WORKSPACE_TEST_JUNIT_GLOBS:
        for raw in glob.glob(pattern, recursive=True):
            candidate = Path(raw)
            if candidate.is_file():
                files.add(candidate)
    return sorted(files)[:MAX_WORKSPACE_TEST_FILES]


def _workspace_test_status(status: Any) -> str:
    if isinstance(status, str) and status in WORKSPACE_TEST_STATUSES:
        return status
    return "unknown"


def _workspace_test_record() -> dict[str, Any]:
    files = _workspace_junit_files()
    record: dict[str, Any] = {
        "id": "workspace-tests",
        "label": "Workspace tests",
        "platform": "workspace",
        "status": "not-collected",
        "total": None,
        "passed": None,
        "failed": None,
        "skipped": None,
        "durationSeconds": None,
        "suites": None,
        "source": "workspace-test-reports",
        "reason": "No structured workspace JUnit report was produced; existing coverage artifacts do not contain test counts.",
    }
    if not files:
        return record
    parsed = evidence.parse_junit(files)
    record.update(
        {
            "status": _workspace_test_status(parsed.get("status")),
            "total": parsed.get("tests"),
            "passed": parsed.get("passed"),
            "failed": parsed.get("failed"),
            "skipped": parsed.get("skipped"),
            "durationSeconds": parsed.get("durationSeconds"),
            "suites": parsed.get("suites"),
            "source": "junit-xml",
        }
    )
    reason = parsed.get("reason")
    record["reason"] = _s(reason, 500) if isinstance(reason, str) and reason else None
    return record


def _apply_coverage_group_applicability(
    groups: list[dict[str, Any]], status: str
) -> None:
    if status != "not-applicable":
        return
    for group in groups:
        if group.get("status") == "unavailable" and not group.get("reports"):
            group["status"] = "not-applicable"
            group["reason"] = "No test:coverage projects were in scope."


def _validate_coverage_evidence(report_dir: Path, env: dict[str, str]) -> dict[str, Any]:
    verification_status, messages, no_projects, _ = _coverage_verification(report_dir, env)
    status, reason = _coverage_outcome(verification_status, no_projects)
    groups = _coverage_groups(report_dir, env)
    _apply_coverage_group_applicability(groups, status)
    return {
        "status": status,
        "reason": reason,
        "verification": {
            "status": verification_status,
            "messages": messages,
            "required": not no_projects,
        },
        "groups": groups,
    }


def _nx_failure_diagnostics(
    diagnostics: list[dict[str, Any]], aggregate: dict[str, Any], log_text: str
) -> None:
    failed_tasks = aggregate.get("failedTasks") or []
    failed_ids = [item["id"] for item in failed_tasks[:10]]
    suffix = f" for tasks: {', '.join(failed_ids)}" if failed_ids else ""
    diagnostics.append(
        _diagnostic("error", "nx-task-failure", "Unified Nx validation failed" + suffix, check_id="nx-validation")
    )
    for line in evidence.extract_nx_errors(log_text)[:5]:
        diagnostics.append(_diagnostic("error", "nx-error-excerpt", line, check_id="nx-validation"))


def _failed_check_diagnostic(
    diagnostics: list[dict[str, Any]],
    check: dict[str, Any],
    aggregate: dict[str, Any],
    log_text: str,
    verify_messages: list[str],
) -> None:
    if not check["required"] or check["status"] in {"success", "not-applicable"}:
        return
    if check["id"] == "nx-validation":
        _nx_failure_diagnostics(diagnostics, aggregate, log_text)
        return
    if check["id"] == "coverage-verification":
        detail = verify_messages[-1] if verify_messages else "coverage outputs missing"
        diagnostics.append(
            _diagnostic(
                "error",
                "coverage-verification-failed",
                f"Mandatory coverage verification failed: {detail}",
                check_id="coverage-verification",
            )
        )
        return
    diagnostics.append(
        _diagnostic(
            "error",
            f"{check['id']}-failed",
            f"{check['label']} did not succeed (status: {check['status']}).",
            check_id=check["id"],
        )
    )


def _fallback_warning(
    diagnostics: list[dict[str, Any]],
    execution_mode: str,
    exec_info: dict[str, Any],
) -> None:
    fallback = exec_info.get("fallback")
    used = isinstance(fallback, dict) and fallback.get("used")
    if execution_mode != "local-fallback" and not used:
        return
    classification = "cloud-failure"
    if isinstance(fallback, dict):
        classification = str(fallback.get("classification") or classification)
    diagnostics.append(
        _diagnostic(
            "warning",
            "nx-local-fallback",
            f"Distributed execution fell back to bounded clean local validation ({classification}); see Nx workflow logs and resource links.",
            check_id="nx-validation",
        )
    )


def _validation_report_diagnostics(
    checks: list[dict[str, Any]],
    aggregate: dict[str, Any],
    log_text: str,
    invocations: list[dict[str, Any]],
    coverage: dict[str, Any],
    execution_mode: str,
    exec_info: dict[str, Any],
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    verify_messages = coverage["verification"]["messages"]
    for check in checks:
        _failed_check_diagnostic(diagnostics, check, aggregate, log_text, verify_messages)
    for invocation in invocations:
        if not invocation.get("available") and invocation.get("unavailableReason"):
            diagnostics.append(
                _diagnostic(
                    "warning",
                    "nx-evidence-unavailable",
                    str(invocation["unavailableReason"]),
                    check_id="nx-validation",
                )
            )
        elif invocation.get("metadataComplete") is False:
            diagnostics.append(
                _diagnostic(
                    "warning",
                    "nx-evidence-partial",
                    "Nx profile/run metadata was partially available; task totals cover available metadata only.",
                    check_id="nx-validation",
                )
            )
    _fallback_warning(diagnostics, execution_mode, exec_info)
    return diagnostics


def _is_dual_validation_report(report_dir: Path, env: dict[str, str]) -> bool:
    if any((report_dir / name).is_dir() for name, _key, _targets in DUAL_VALIDATION_PHASES):
        return True
    return any(
        _env(env, key) for _name, key, _targets in DUAL_VALIDATION_PHASES
    )


def build_validate_report(
    report_dir: Path, env: dict[str, str], *, auto_discover_nx: bool = True
) -> dict[str, Any]:
    now = utc_now()
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    run = _run_context(env)
    scope = _scope_or_default(env)
    dual = _is_dual_validation_report(report_dir, env)
    if dual:
        collection = _collect_dual_validation_phases(
            report_dir, env, scope, auto_discover_nx
        )
        invocations = collection["invocations"]
        aggregate = aggregate_nx_invocations(invocations)
        log_text = collection["logText"][:200000]
        execution_mode = collection["executionMode"]
        exec_info = collection["execInfo"]
        cloud = collection["cloud"]
        nx_evidence = _validate_dual_nx_evidence(collection, aggregate)
        checks_env = dict(env)
        checks_env["NX_OUTCOME"] = _combined_nx_outcome(env)
    else:
        log_text = _read_report_text(report_dir / NX_OUTPUT_LOG, 200000)
        exec_info = _exec_info(_load_exec_meta(report_dir))
        execution_mode, execution_reason = _validate_execution(env, exec_info)
        invocation = _validate_invocation(
            report_dir, env, scope, auto_discover_nx, execution_mode
        )
        invocations = [invocation]
        aggregate = aggregate_nx_invocations(invocations)
        cloud, resource = _validate_resource(
            env,
            report_dir,
            log_text,
            execution_mode,
            execution_reason,
            exec_info,
            invocation,
        )
        nx_evidence = _validate_nx_evidence(
            env,
            execution_mode,
            execution_reason,
            cloud,
            invocation,
            aggregate,
            resource,
            exec_info,
        )
        checks_env = env
    checks = _validate_checks(checks_env)
    coverage = _validate_coverage_evidence(report_dir, env)
    workspace_tests = [_workspace_test_record()]
    diagnostics = _validation_report_diagnostics(
        checks, aggregate, log_text, invocations, coverage, execution_mode, exec_info
    )
    links = _safe_links(
        [
            _link(WORKFLOW_RUN_LABEL, run["url"], "run"),
            _link("Nx Cloud run", cloud.get("runUrl", ""), "cloud"),
        ]
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "validate",
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": _producer_status(env, checks),
        "checks": checks[:MAX_CHECKS],
        "evidence": {"nx": nx_evidence, "coverage": coverage, "tests": workspace_tests},
        "links": links,
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": "validate",
            "job": "validate",
            "collectedBy": COLLECTED_BY,
            "fixture": False,
        },
    }


def _load_json_object(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, "missing"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "invalid-json"
    if not isinstance(payload, dict):
        return None, "invalid-shape"
    return payload, None


def _metadata_field(metadata: dict[str, Any] | None, key: str) -> dict[str, Any]:
    if not isinstance(metadata, dict):
        return {}
    value = metadata.get(key)
    return value if isinstance(value, dict) else {}


def _visual_scope(env: dict[str, str], capture_info: dict[str, Any]) -> str:
    value = _env(env, "VISUAL_SCOPE") or str(capture_info.get("scope") or "")
    if value in {"affected", "full"}:
        return value
    return "unknown"


def _not_applicable_visual(env: dict[str, str], reason: str | None = None) -> dict[str, Any]:
    scope_value = _visual_scope(env, {})
    comparison_reason = reason or "Screenshot comparison is not applicable to this event."
    baseline_reason = (
        reason
        or "Screenshot capture and comparison run only on pull_request events in ci.yml."
    )
    comparison = {
        "status": "not-run",
        "complete": False,
        "comparable": False,
        "reason": comparison_reason,
        "counts": None,
    }
    return {
        "status": "not-applicable",
        "scope": scope_value,
        "baseline": {
            "status": "unavailable",
            "reason": baseline_reason,
            "label": "not captured",
            "provenance": None,
        },
        "comparison": comparison,
        "capture": {"status": "not-run", "scope": scope_value},
        "counts": None,
        "provenance": {
            "current": {
                "runId": _parse_int(_env(env, "RUN_ID") or _env(env, "GITHUB_RUN_ID")) or None,
                "runUrl": _env(env, "RUN_URL") or None,
                "commit": _env(env, "CANDIDATE_SHA") or None,
                "branch": _env(env, "CANDIDATE_REF") or None,
                "pullRequest": None,
                "capturedAt": None,
                "status": "not-run",
                "scope": scope_value,
            },
            "capture": {"status": "not-run", "scope": scope_value},
            "comparison": comparison,
        },
    }


def _baseline_provenance_from_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    baseline_run = _metadata_field(_metadata_field(metadata, "baseline"), "run")
    if not baseline_run:
        return {}
    return {
        "runId": baseline_run.get("runId"),
        "runUrl": _s(baseline_run.get("runUrl"), 2000) or None,
        "commit": _s(baseline_run.get("commit"), 40) or None,
        "branch": _s(baseline_run.get("branch"), 200) or None,
        "capturedAt": _s(baseline_run.get("capturedAt"), 64) or None,
        "status": _s(baseline_run.get("status"), 100) or None,
    }


def _baseline_provenance_from_env(
    env: dict[str, str], raw_baseline_status: str
) -> dict[str, Any]:
    env_run_id = _parse_int(_env(env, "BASELINE_RUN_ID"))
    env_commit = _env(env, "BASELINE_COMMIT")
    if not env_run_id and not env_commit:
        return {}
    return {
        "runId": env_run_id if env_run_id > 0 else None,
        "runUrl": _s(_env(env, "BASELINE_RUN_URL"), 2000) or None,
        "commit": _s(env_commit, 40) or None,
        "branch": _s(_env(env, "BASELINE_BRANCH"), 200) or None,
        "capturedAt": _s(_env(env, "BASELINE_CAPTURED_AT"), 64) or None,
        "status": raw_baseline_status,
    }


def _baseline_label(env: dict[str, str], metadata: dict[str, Any] | None) -> str:
    value = _env(env, "BASELINE_LABEL")
    if not value:
        value = str(_metadata_field(metadata, "baseline").get("label") or "")
    return _s(value or "unavailable", 500)


def _default_baseline_reason(status: str) -> str:
    if status == "awaiting-baseline":
        return "No prior baseline screenshots were available."
    if status == "unavailable":
        return "No usable baseline screenshots were available."
    return f"Baseline was {status}."


def _available_baseline_state(
    raw_reason: str,
    metadata: dict[str, Any] | None,
    metadata_error: str | None,
    provenance: dict[str, Any],
) -> tuple[str, str | None]:
    commit = str(provenance.get("commit") or "")
    if not provenance.get("runId") or len(commit) != 40:
        return "invalid", "Baseline artifact was reported available but its provenance is missing."
    if metadata is None:
        return "invalid", f"Visual provenance metadata unavailable ({metadata_error})."
    return "valid", raw_reason or None


def _baseline_state(
    raw_status: str,
    raw_reason: str,
    metadata: dict[str, Any] | None,
    metadata_error: str | None,
    provenance: dict[str, Any],
) -> tuple[str, str | None]:
    if raw_status == "available":
        return _available_baseline_state(raw_reason, metadata, metadata_error, provenance)
    known = {"awaiting-baseline", "unavailable", "invalid", "incompatible"}
    if raw_status in known:
        return raw_status, raw_reason or _default_baseline_reason(raw_status)
    return "unknown", raw_reason or "Baseline selection status was unavailable."


def _capture_status(capture_info: dict[str, Any], capture_outcome: str) -> str:
    status = str(capture_info.get("status") or "").strip()
    if status in CAPTURE_STATUSES:
        return status
    return {
        "success": "succeeded",
        "failure": "failed",
        "skipped": "not-run",
        "cancelled": "not-run",
    }.get(capture_outcome, "unknown")


def _comparison_status(comparison_info: dict[str, Any], comparison_outcome: str) -> str:
    status = str(comparison_info.get("status") or "").strip()
    if status in COMPARISON_STATUSES:
        return status
    return {
        "success": "compared",
        "failure": "failed",
        "skipped": "not-run",
        "cancelled": "not-run",
    }.get(comparison_outcome, "unknown")


def _extract_visual_counts(
    results: dict[str, Any]
) -> tuple[bool, dict[str, int] | None, str, str | None]:
    summary = results.get("summary")
    if not isinstance(summary, dict):
        return False, None, "invalid", "Visual comparison summary was malformed."
    cleaned: dict[str, int] = {}
    for key in ("changed", "new", "removed", "unchanged"):
        value = summary.get(key)
        valid = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        if not valid:
            return False, None, "invalid", "Visual comparison summary was malformed."
        cleaned[key] = value
    return True, cleaned, "compared", None


def _noncomparable_reason(
    baseline_status: str,
    comparison_status: str,
    comparison_complete: bool,
    results_error: str | None,
) -> str:
    if baseline_status != "valid":
        return f"Baseline is {baseline_status}; no comparable diff counts are reported."
    if comparison_status != "compared":
        return f"Visual comparison status is {comparison_status}."
    if not comparison_complete:
        return "Visual comparison provenance is incomplete."
    return f"Visual comparison results unavailable ({results_error})."


def _visual_counts(
    results: dict[str, Any] | None,
    results_error: str | None,
    baseline_status: str,
    comparison_status: str,
    comparison_complete: bool,
) -> tuple[bool, dict[str, int] | None, str, str | None]:
    can_compare = (
        baseline_status == "valid"
        and comparison_status == "compared"
        and comparison_complete
    )
    if not can_compare:
        reason = _noncomparable_reason(
            baseline_status, comparison_status, comparison_complete, results_error
        )
        return False, None, comparison_status, reason
    if results is None:
        return (
            False,
            None,
            "unavailable",
            f"Visual comparison results unavailable ({results_error}).",
        )
    return _extract_visual_counts(results)


def _visual_status(comparable: bool, comparison_status: str) -> str:
    if comparable:
        return "compared"
    if comparison_status == "unknown":
        return "unavailable"
    return comparison_status


def _current_visual_provenance(
    env: dict[str, str],
    current_run: dict[str, Any],
    capture_status: str,
    scope_value: str,
) -> dict[str, Any]:
    pull_request = current_run.get("pullRequest")
    if pull_request is None:
        pull_request = _parse_int(_env(env, "PR_NUMBER")) or None
    return {
        "runId": current_run.get("runId") or _parse_int(_env(env, "RUN_ID")) or None,
        "runUrl": _s(current_run.get("runUrl"), 2000)
        or _s(_env(env, "RUN_URL"), 2000)
        or None,
        "commit": _s(current_run.get("commit"), 40)
        or _s(_env(env, "CANDIDATE_SHA"), 40)
        or None,
        "branch": _s(current_run.get("branch"), 200)
        or _s(_env(env, "CANDIDATE_REF"), 200)
        or None,
        "pullRequest": pull_request,
        "capturedAt": _s(current_run.get("capturedAt"), 64)
        or _s(_env(env, "CAPTURED_AT"), 64)
        or None,
        "status": capture_status,
        "scope": scope_value,
    }


def _visual_evidence(env: dict[str, str], *, applicable: bool = True) -> dict[str, Any]:
    if not applicable:
        return _not_applicable_visual(env)
    metadata_path = Path(
        _env(env, "VISUAL_METADATA_PATH", "dist/.playwright/visual-diff/report-metadata.json")
    )
    results_path = Path(
        _env(env, "VISUAL_RESULTS_PATH", "dist/.playwright/visual-diff/results.json")
    )
    metadata, metadata_error = _load_json_object(metadata_path)
    results, results_error = _load_json_object(results_path)
    raw_baseline_status = _env(env, "BASELINE_STATUS") or "unknown"
    raw_baseline_reason = _env(env, "BASELINE_REASON")
    baseline_provenance = _baseline_provenance_from_metadata(metadata)
    if not baseline_provenance:
        baseline_provenance = _baseline_provenance_from_env(env, raw_baseline_status)
    baseline_status, baseline_reason = _baseline_state(
        raw_baseline_status,
        raw_baseline_reason,
        metadata,
        metadata_error,
        baseline_provenance,
    )
    capture_info = _metadata_field(metadata, "capture")
    comparison_info = _metadata_field(metadata, "comparison")
    capture_status = _capture_status(capture_info, _env(env, "CAPTURE_OUTCOME"))
    comparison_status = _comparison_status(
        comparison_info, _env(env, "COMPARISON_OUTCOME")
    )
    comparison_complete = bool(comparison_info.get("complete"))
    comparable, counts, comparison_status, comparison_reason = _visual_counts(
        results,
        results_error,
        baseline_status,
        comparison_status,
        comparison_complete,
    )
    scope_value = _visual_scope(env, capture_info)
    comparison = {
        "status": comparison_status,
        "complete": comparison_complete,
        "comparable": comparable,
        "reason": comparison_reason,
        "counts": counts,
    }
    provenance = {
        "current": _current_visual_provenance(
            env, _metadata_field(metadata, "current"), capture_status, scope_value
        ),
        "capture": {"status": capture_status, "scope": scope_value},
        "comparison": comparison,
    }
    return {
        "status": _visual_status(comparable, comparison_status),
        "scope": scope_value,
        "baseline": {
            "status": baseline_status,
            "reason": _s(baseline_reason, 500) if baseline_reason else None,
            "label": _baseline_label(env, metadata),
            "provenance": baseline_provenance or None,
        },
        "comparison": comparison,
        "capture": provenance["capture"],
        "counts": counts,
        "provenance": provenance,
    }


def _e2e_platform(producer: str) -> str:
    return "angular" if producer == "web-e2e" else "python"


def _e2e_junit_pattern(producer: str) -> str:
    subdir = "apps" if producer == "web-e2e" else "backends"
    return f"dist/.playwright/{subdir}/*/junit.xml"


def _e2e_test_status(
    junit: dict[str, Any], outcome: str, reason: str | None
) -> tuple[str, str | None]:
    test_status = junit.get("status", "unknown")
    if outcome in {"skipped", "cancelled"}:
        return "not-run", f"E2E step outcome was {outcome}."
    if outcome == "failure" and test_status != "failed":
        if test_status == "invalid":
            return "invalid", reason or "E2E test results were malformed."
        status = "failed" if test_status == "passed" else "unavailable"
        return status, reason or "E2E step failed before publishing complete test results."
    if test_status == "unavailable" and outcome == "success":
        return (
            "not-collected",
            "No JUnit XML reports were produced for this scope (no tests selected or reporter produced no file).",
        )
    if test_status == "passed" and outcome != "success":
        return "unknown", "Test results exist but the E2E step outcome was not success."
    return test_status, reason


def _e2e_project_breakdown(producer: str) -> list[dict[str, Any]]:
    subdir = "apps" if producer == "web-e2e" else "backends"
    records: list[dict[str, Any]] = []
    pattern = f"dist/.playwright/{subdir}/*/junit.xml"
    for raw_path in sorted(glob.glob(pattern))[:50]:
        path = Path(raw_path)
        junit = evidence.parse_junit([path])
        records.append(
            {
                "project": _s(path.parent.name, 100),
                "status": _s(junit.get("status", "unknown"), 50),
                "total": junit.get("tests"),
                "passed": junit.get("passed"),
                "failed": junit.get("failed"),
                "skipped": junit.get("skipped"),
                "durationSeconds": junit.get("durationSeconds"),
            }
        )
    return records


def _e2e_test_record(
    producer: str,
    junit: dict[str, Any],
    outcome: str,
    report_url: str,
) -> dict[str, Any]:
    test_status, reason = _e2e_test_status(junit, outcome, junit.get("reason"))
    record: dict[str, Any] = {
        "id": producer,
        "label": "Web E2E tests" if producer == "web-e2e" else "BFF E2E tests",
        "platform": _e2e_platform(producer),
        "status": test_status,
        "total": junit.get("tests"),
        "passed": junit.get("passed"),
        "failed": junit.get("failed"),
        "skipped": junit.get("skipped"),
        "durationSeconds": junit.get("durationSeconds"),
        "suites": junit.get("suites"),
        "source": "junit-xml",
        "reason": _s(reason, 500) if reason else None,
        "projects": _e2e_project_breakdown(producer),
    }
    link = _link("Test report", report_url, "report")
    if link:
        record["reportUrl"] = link["url"]
    return record


def _apply_visual_check(
    item: dict[str, Any], visual: dict[str, Any], check_id: str
) -> None:
    if visual["status"] == "not-applicable":
        item["status"] = "not-applicable"
        comparison_reason = (visual.get("comparison") or {}).get("reason")
        default_reason = "Screenshot capture/comparison runs only on pull_request events in ci.yml."
        item["reason"] = (
            comparison_reason
            if comparison_reason and comparison_reason != "Screenshot comparison is not applicable to this event."
            else default_reason
        )
        return
    if check_id != "visual-baseline":
        return
    baseline_status = visual["baseline"]["status"]
    if baseline_status in {"valid", "available"}:
        item["status"] = "success"
    elif baseline_status in {"awaiting-baseline", "unavailable", "incompatible"}:
        item["status"] = "not-applicable"
    elif baseline_status == "unknown":
        item["status"] = "unknown"
    else:
        item["status"] = "unavailable"
    item["reason"] = visual["baseline"]["reason"]


def _web_e2e_checks(env: dict[str, str], visual: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    specs = [
        ("visual-baseline", "Screenshot baseline selection", "BASELINE_OUTCOME", False),
        ("visual-comparison", "Screenshot comparison", "COMPARISON_OUTCOME", True),
        ("visual-provenance", "Screenshot report provenance", "PROVENANCE_OUTCOME", True),
        ("visual-artifact", "Screenshot diff artifact", "VISUAL_ARTIFACT_OUTCOME", False),
        ("test-publisher", "Published E2E test results", "TEST_PUBLISH_OUTCOME", False),
    ]
    for check_id, label, env_name, required in specs:
        item = _env_check(env, check_id, label, env_name, required=required)
        if item is None:
            continue
        _apply_visual_check(item, visual, check_id)
        checks.append(item)
    return checks


def _bff_e2e_checks(env: dict[str, str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    publisher = _env_check(
        env,
        "test-publisher",
        "Published E2E test results",
        "TEST_PUBLISH_OUTCOME",
        required=False,
    )
    if publisher is not None:
        checks.append(publisher)
    return checks


def _web_e2e_links(
    run: dict[str, Any], test_link: dict[str, str] | None, env: dict[str, str]
) -> list[dict[str, str] | None]:
    return [
        _link(WORKFLOW_RUN_LABEL, run["url"], "run"),
        test_link,
        _link("Screenshot diff artifact", _env(env, "VISUAL_ARTIFACT_URL"), "artifact"),
        _link("Screenshot artifact", _env(env, "SCREENSHOTS_ARTIFACT_URL"), "artifact"),
        _link("Playwright report artifact", _env(env, "PLAYWRIGHT_REPORT_URL"), "artifact"),
        _link("Screenshot gallery", _env(env, "GALLERY_URL"), "pages"),
    ]


def _bff_e2e_links(
    run: dict[str, Any], test_link: dict[str, str] | None, env: dict[str, str]
) -> list[dict[str, str] | None]:
    return [
        _link(WORKFLOW_RUN_LABEL, run["url"], "run"),
        test_link,
        _link("Playwright report artifact", _env(env, "PLAYWRIGHT_REPORT_URL"), "artifact"),
        _link(
            "Playwright test output artifact",
            _env(env, "PLAYWRIGHT_OUTPUT_URL"),
            "artifact",
        ),
    ]


def _e2e_test_diagnostics(
    diagnostics: list[dict[str, Any]],
    test_record: dict[str, Any],
    report_url: str,
) -> None:
    status = test_record["status"]
    if status in {"failed", "invalid"}:
        diagnostics.append(
            _diagnostic(
                "error",
                "e2e-tests-not-passed",
                f"{test_record['label']} did not produce a passing, non-empty test result ({status}).",
                check_id="e2e-tests",
                url=report_url or None,
            )
        )
    elif status in {"empty", "unavailable", "not-collected"}:
        diagnostics.append(
            _diagnostic(
                "warning",
                "e2e-tests-no-valid-report",
                f"{test_record['label']} has no valid test count ({status}): {test_record.get('reason') or 'no report'}",
                check_id="e2e-tests",
                url=report_url or None,
            )
        )


def _e2e_diagnostics(
    producer: str,
    test_record: dict[str, Any],
    visual: dict[str, Any] | None,
    report_url: str,
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    _e2e_test_diagnostics(diagnostics, test_record, report_url)
    if producer != "web-e2e" or visual is None or visual["status"] == "not-applicable":
        return diagnostics
    if visual["comparison"]["comparable"]:
        return diagnostics
    if visual["baseline"]["status"] in {"valid", "awaiting-baseline"}:
        return diagnostics
    diagnostics.append(
        _diagnostic(
            "warning",
            "visual-baseline-not-comparable",
            str(visual["comparison"].get("reason") or "Visual baseline was not comparable."),
            check_id="visual-comparison",
        )
    )
    return diagnostics


def build_e2e_report(producer: str, env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env)
    scope = _scope_from_env(env)
    test_files = [Path(item) for item in sorted(glob.glob(_e2e_junit_pattern(producer)))]
    junit = evidence.parse_junit(test_files)
    outcome_key = "CAPTURE_OUTCOME" if producer == "web-e2e" else "E2E_OUTCOME"
    outcome = _env(env, outcome_key)
    report_url = _env(env, "TEST_REPORT_URL")
    not_applicable_reason = _env(env, "E2E_NOT_APPLICABLE_REASON")
    test_record = _e2e_test_record(producer, junit, outcome, report_url)
    if not_applicable_reason:
        test_record["status"] = "not-run"
        test_record["reason"] = not_applicable_reason
    checks: list[dict[str, Any]] = []
    capture = _env_check(
        env,
        "e2e-tests",
        "Playwright E2E tests",
        outcome_key,
        required=True,
        not_applicable_reason_env="E2E_NOT_APPLICABLE_REASON",
    )
    if capture is not None:
        checks.append(capture)
    test_link = _link("Test report", report_url, "report")
    evidence_sections: dict[str, Any] = {"tests": [test_record]}
    visual = None
    if producer == "web-e2e":
        visual = (
            _not_applicable_visual(env, reason=not_applicable_reason)
            if not_applicable_reason
            else _visual_evidence(
                env, applicable=_env(env, "VISUAL_APPLICABLE", "true").lower() != "false"
            )
        )
        evidence_sections["visual"] = visual
        checks.extend(_web_e2e_checks(env, visual))
        links = _web_e2e_links(run, test_link, env)
    else:
        checks.extend(_bff_e2e_checks(env))
        links = _bff_e2e_links(run, test_link, env)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": producer,
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": _producer_status(env, checks),
        "checks": checks[:MAX_CHECKS],
        "evidence": evidence_sections,
        "links": _safe_links(links),
        "diagnostics": _dedupe_diagnostics(
            _e2e_diagnostics(producer, test_record, visual, report_url)
        ),
        "provenance": {
            "producer": producer,
            "job": producer,
            "collectedBy": COLLECTED_BY,
            "fixture": False,
        },
    }


SONAR_PHASE_SPECS = (
    ("prepare", "Preparation (toolchain setup, caches/restore, coverage download)", "SONAR_PREPARE_MS"),
    ("scanner-install", "SonarScanner CLI install", "SONAR_SCANNER_INSTALL_MS"),
    ("scan", "SonarCloud analysis scan", "SONAR_SCAN_MS"),
    ("verify", "Exact gate verification", "SONAR_VERIFY_MS"),
)
SONAR_TOTAL_ENV = "SONAR_TOTAL_MS"
SONAR_PHASE_IDS = {phase_id for phase_id, _, _ in SONAR_PHASE_SPECS}
SONAR_CHECK_PHASES = {
    "sonar-install": "scanner-install",
    "sonar-scan": "scan",
    "sonar-gate": "verify",
}
MAX_SONAR_TIMING_SECONDS = 86400.0
MAX_SONAR_VERIFY_POLLS = 100000


def _timing_seconds(value: Any) -> float | None:
    number = _parse_float(value)
    if (
        number is None
        or not math.isfinite(number)
        or number < 0
        or number > MAX_SONAR_TIMING_SECONDS
    ):
        return None
    return round(number, 3)


def _parse_ms_seconds(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    if not text or len(text) > 32 or not DURATION_RE.fullmatch(text):
        return None
    return _timing_seconds(float(text) / 1000.0)


def _valid_poll_count(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= MAX_SONAR_VERIFY_POLLS else None
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if 0 <= parsed <= MAX_SONAR_VERIFY_POLLS else None
    return None


def _collect_sonar_phases(
    env: dict[str, str],
) -> tuple[list[dict[str, Any]], bool, bool, bool]:
    phases: list[dict[str, Any]] = []
    attempted = False
    invalid = False
    missing = False
    for phase_id, label, env_name in SONAR_PHASE_SPECS:
        raw = _env(env, env_name)
        if not raw:
            missing = True
            continue
        attempted = True
        seconds = _parse_ms_seconds(raw)
        if seconds is None:
            invalid = True
            continue
        phases.append({"id": phase_id, "label": label, "durationSeconds": seconds})
    return phases, attempted, invalid, missing


def _phase_timing_status(
    phase_count: int, total_present: bool, attempted: bool, problem: bool
) -> tuple[str, str | None]:
    if phase_count == 0 and not total_present:
        if attempted:
            return "not-collected", "Sonar phase timings were missing or invalid."
        return "not-collected", "Sonar phase timings were not recorded for this run."
    if problem:
        return "partial", "Some Sonar phase timings were missing or invalid."
    return "available", None


def _sonar_phase_timings(env: dict[str, str]) -> dict[str, Any]:
    phases, attempted, invalid, missing = _collect_sonar_phases(env)
    total_raw = _env(env, SONAR_TOTAL_ENV)
    total_seconds = _parse_ms_seconds(total_raw) if total_raw else None
    total_problem = bool(total_raw) and total_seconds is None
    attempted = attempted or bool(total_raw)
    problem = invalid or missing or total_problem or not total_raw
    status, reason = _phase_timing_status(
        len(phases), total_seconds is not None, attempted, problem
    )
    return {
        "status": status,
        "reason": reason,
        "phases": phases[:20],
        "totalSeconds": total_seconds,
    }


def _clean_verifier_timings(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    return {
        "ceTaskWaitSeconds": _timing_seconds(raw.get("ceTaskWaitSeconds")),
        "pollCount": _valid_poll_count(raw.get("pollCount")),
        "gateQuerySeconds": _timing_seconds(raw.get("gateQuerySeconds")),
        "totalSeconds": _timing_seconds(raw.get("totalSeconds")),
    }


def _sonar_checks(
    env: dict[str, str], phase_timings: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    specs = [
        (
            "sonar-install",
            "Pinned SonarScanner CLI installation",
            "SONAR_SCANNER_INSTALL_OUTCOME",
        ),
        ("sonar-scan", "SonarCloud analysis scan", "SONAR_SCAN_OUTCOME"),
        ("sonar-gate", "Exact SonarCloud quality gate verification", "SONAR_VERIFY_OUTCOME"),
    ]
    phase_durations = {
        item["id"]: item["durationSeconds"]
        for item in (phase_timings or {}).get("phases", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    for check_id, label, env_name in specs:
        item = _env_check(env, check_id, label, env_name, required=True)
        if item is not None:
            phase_id = SONAR_CHECK_PHASES.get(check_id)
            if phase_id in phase_durations:
                item["durationSeconds"] = phase_durations[phase_id]
            checks.append(item)
    return checks


def _clean_sonar_condition(condition: dict[str, Any]) -> dict[str, Any]:
    return {
        "metric": _s(condition.get("metric"), 120),
        "actualValue": _s(condition.get("actualValue"), 120),
        "comparator": _s(condition.get("comparator"), 40),
        "errorThreshold": _s(condition.get("errorThreshold"), 120),
        "status": _s(condition.get("status"), 40),
    }


def _sonar_unavailable_evidence(error: str | None) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "reason": f"Sonar verification report unavailable ({error or 'unknown'}).",
        "gateStatus": "unknown",
        "analysisId": None,
        "projectKey": None,
        "conditions": [],
        "verifierTimings": None,
    }


def _sonar_evidence(payload: dict[str, Any]) -> dict[str, Any]:
    raw_status = str(payload.get("status") or "unknown")
    success = raw_status == "success" and payload.get("gateStatus") == "OK"
    conditions = payload.get("conditions")
    cleaned = [
        _clean_sonar_condition(condition)
        for condition in (conditions if isinstance(conditions, list) else [])[:20]
        if isinstance(condition, dict)
    ]
    return {
        "status": "success" if success else "failure",
        "reason": _s(payload.get("error"), 1000) if payload.get("error") else None,
        "projectKey": _s(payload.get("projectKey"), 200) or None,
        "ceTaskId": _s(payload.get("ceTaskId"), 200) or None,
        "analysisId": _s(payload.get("analysisId"), 200) or None,
        "gateStatus": _s(payload.get("gateStatus"), 50) or "unknown",
        "conditions": cleaned,
        "verifierTimings": _clean_verifier_timings(payload.get("timings")),
    }


def _load_sonar_evidence(report_path: Path) -> dict[str, Any]:
    payload, error = _load_json_object(report_path)
    if payload is not None and payload.get("schemaVersion") != 1:
        payload, error = None, "unsupported-schema"
    if payload is None:
        return _sonar_unavailable_evidence(error)
    return _sonar_evidence(payload)


def _apply_sonar_gate_check(
    checks: list[dict[str, Any]], sonar_evidence: dict[str, Any]
) -> None:
    if sonar_evidence["status"] == "success":
        return
    for check in checks:
        if check["id"] != "sonar-gate":
            continue
        if check["status"] == "success":
            check["status"] = "failure"
        check["reason"] = (
            sonar_evidence["reason"]
            or f"Quality gate status: {sonar_evidence['gateStatus']}"
        )


def _sonar_dashboard_url(sonar_evidence: dict[str, Any]) -> str:
    project_key = sonar_evidence.get("projectKey")
    if not project_key:
        return ""
    url = f"https://sonarcloud.io/dashboard?id={urllib.parse.quote(str(project_key))}"
    analysis_id = sonar_evidence.get("analysisId")
    if analysis_id:
        url += f"&analysisId={urllib.parse.quote(str(analysis_id))}"
    return url


def _sonar_diagnostics(
    checks: list[dict[str, Any]], sonar_evidence: dict[str, Any], sonar_url: str
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    if sonar_evidence["status"] != "success":
        diagnostics.append(
            _diagnostic(
                "error",
                "sonar-gate-not-verified",
                sonar_evidence.get("reason")
                or f"SonarCloud quality gate was not verified OK (gateStatus: {sonar_evidence.get('gateStatus')}).",
                check_id="sonar-gate",
                url=sonar_url or None,
            )
        )
    for check in checks:
        not_passed = check["status"] in {"failure", "cancelled", "unknown"}
        if check["required"] and not_passed and check["id"] != "sonar-gate":
            diagnostics.append(
                _diagnostic(
                    "error",
                    f"{check['id']}-not-passed",
                    f"{check['label']} did not succeed (status: {check['status']}).",
                    check_id=check["id"],
                )
            )
    return diagnostics


def build_sonar_report(env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env)
    scope = _scope_from_env(env)
    report_path = Path(_env(env, "SONAR_REPORT_PATH", ".sonarqube/sonar-verify.json"))
    phase_timings = _sonar_phase_timings(env)
    checks = _sonar_checks(env, phase_timings)
    sonar_evidence = _load_sonar_evidence(report_path)
    sonar_evidence["phaseTimings"] = phase_timings
    sonar_evidence["scanner"] = sonar_scanner.scanner_evidence(env)
    _apply_sonar_gate_check(checks, sonar_evidence)
    sonar_url = _sonar_dashboard_url(sonar_evidence)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "sonar",
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": _producer_status(env, checks),
        "checks": checks[:MAX_CHECKS],
        "evidence": {"sonar": sonar_evidence},
        "links": _safe_links(
            [
                _link(WORKFLOW_RUN_LABEL, run["url"], "run"),
                _link("SonarCloud dashboard", sonar_url, "check"),
            ]
        ),
        "diagnostics": _dedupe_diagnostics(
            _sonar_diagnostics(checks, sonar_evidence, sonar_url)
        ),
        "provenance": {
            "producer": "sonar",
            "job": "sonar",
            "collectedBy": COLLECTED_BY,
            "fixture": False,
        },
    }


def _image_matched_inputs(env: dict[str, str]) -> list[str]:
    raw = _env(env, "IMAGE_MATCHED")
    return [item.strip() for item in raw.split(",") if item.strip()][:50]


def _image_scope_info(env: dict[str, str]) -> dict[str, str]:
    return {
        "mode": _env(env, "IMAGE_SCOPE_MODE") or "unknown",
        "base": _s(_env(env, "IMAGE_SCOPE_BASE"), 40),
        "head": _s(_env(env, "IMAGE_SCOPE_HEAD"), 40),
    }


def _skip_image_check(env: dict[str, str]) -> dict[str, Any]:
    noop_status = _env(env, "IMAGE_NOOP_OUTCOME")
    mapping = {"failure": "failure", "success": "not-applicable", "skipped": "not-applicable"}
    return {
        "id": "ci-image",
        "label": "CI image validation",
        "required": True,
        "status": mapping.get(noop_status, "unknown"),
        "durationSeconds": None,
        "reason": _s(_env(env, "IMAGE_REASON") or "image validation no-op", 500),
    }


def _image_build_checks(env: dict[str, str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    specs = [
        ("ci-image-build", "Build candidate workspace image", "IMAGE_BUILD_OUTCOME"),
        ("ci-image-smoke", "Smoke-test candidate workspace image", "IMAGE_SMOKE_OUTCOME"),
    ]
    for check_id, label, env_name in specs:
        item = _env_check(env, check_id, label, env_name, required=True)
        if item is not None:
            checks.append(item)
    return checks


def _image_status(mode: str, checks: list[dict[str, Any]]) -> str:
    if mode == "skip":
        if not checks:
            return "unknown"
        return checks[0]["status"]
    statuses = [item["status"] for item in checks]
    if statuses and all(item == "success" for item in statuses):
        return "success"
    if any(item in {"failure", "cancelled"} for item in statuses):
        return "failure"
    return "unknown"


def build_ci_image_report(env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env)
    scope = _scope_from_env(env)
    mode = _env(env, "IMAGE_MODE") or "unknown"
    if mode not in {"build", "skip"}:
        mode = "unknown"
    checks = [_skip_image_check(env)] if mode == "skip" else _image_build_checks(env)
    image_status = _image_status(mode, checks)
    image_evidence = {
        "status": image_status,
        "verificationStatus": image_status,
        "mode": mode,
        "reason": _s(_env(env, "IMAGE_REASON"), 300) or None,
        "scope": _image_scope_info(env),
        "matchedInputs": _image_matched_inputs(env),
        "candidateRef": _s(_env(env, "IMAGE_CANDIDATE_REF"), 500) or None,
        "imageId": _s(_env(env, "IMAGE_ID"), 200) or None,
    }
    diagnostics: list[dict[str, Any]] = []
    if image_status in {"failure", "unknown"}:
        diagnostics.append(
            _diagnostic(
                "error",
                "image-validation-not-passed",
                f"CI image validation did not pass (mode: {mode}, status: {image_status}).",
                check_id="ci-image",
            )
        )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "ci-image",
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": _producer_status(env, checks),
        "checks": checks[:MAX_CHECKS],
        "evidence": {"image": image_evidence},
        "links": _safe_links([_link(WORKFLOW_RUN_LABEL, run["url"], "run")]),
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": "ci-image",
            "job": "ci-image",
            "collectedBy": COLLECTED_BY,
            "fixture": False,
        },
    }


PREFLIGHT_CHECK_SPECS = (
    (
        "affected-contracts",
        "Affected dependency contracts",
        "CONTRACTS_OUTCOME",
        "preflight-contracts-failed",
        "Affected dependency contract suite failed; Validate, E2E and Sonar were not started.",
    ),
    (
        "candidate-scope",
        "Resolve candidate scope",
        "SCOPE_OUTCOME",
        "preflight-scope-failed",
        "Candidate scope resolution failed; Validate, E2E and Sonar were not started.",
    ),
    (
        "candidate-plan",
        "Plan candidate Nx tasks",
        "PLAN_OUTCOME",
        "preflight-plan-failed",
        "Central candidate planning failed; Validate, E2E and Sonar were not started.",
    ),
)


PLAN_SCOPE_MODES = {"affected", "full", "unknown"}
PLAN_SCOPE_STATUSES = {"planned", "empty", "full", "conservative", "unknown"}


def _unavailable_e2e_summary(reason: str) -> dict[str, Any]:
    return {
        "applicable": True,
        "status": "unknown",
        "reason": _s(reason, 500),
        "conservative": True,
        "taskCount": 0,
    }


def _unavailable_validation_summary(reason: str) -> dict[str, Any]:
    return {
        "status": "unknown",
        "reason": _s(reason, 500),
        "conservative": True,
        "hasTasks": True,
        "taskCount": 0,
        "hasPythonTasks": True,
        "hasBicepTasks": True,
        "needsPythonBackend": True,
        "needsPythonCoverage": True,
        "needsPythonLint": True,
        "targets": [],
    }


def _unavailable_scope_evidence(mode: str = "unknown") -> dict[str, Any]:
    return {
        "mode": mode if mode in PLAN_SCOPE_MODES else "unknown",
        "base": "",
        "head": "",
        "reason": "unavailable",
        "status": "unknown",
    }


def _unavailable_plan_evidence(reason: str) -> dict[str, Any]:
    return {
        "schemaVersion": 2,
        "status": "unavailable",
        "reason": _s(reason, 500),
        "policy": "unknown",
        "eventName": "",
        "eventRef": "",
        "scope": {
            "head": "",
            "incremental": _unavailable_scope_evidence(),
            "cumulative": _unavailable_scope_evidence(),
        },
        "incremental": {
            "affectedProjects": [],
            "affectedProjectCount": 0,
            "affectedProjectsKnown": False,
            "targets": [],
            "validation": _unavailable_validation_summary(reason),
            "e2e": {
                "web": _unavailable_e2e_summary(reason),
                "bff": _unavailable_e2e_summary(reason),
            },
        },
        "cumulative": {
            "affectedProjects": [],
            "affectedProjectCount": 0,
            "affectedProjectsKnown": False,
            "targets": [],
            "hasPythonTasks": True,
            "validation": _unavailable_validation_summary(reason),
        },
        "comparison": {
            "available": False,
            "overlapProjectCount": None,
            "cumulativeOnlyProjectCount": None,
            "incrementalOnlyProjectCount": None,
            "cumulativeOnlyProjects": [],
            "incrementalOnlyProjects": [],
        },
    }


def _plan_e2e_summary(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return _unavailable_e2e_summary("Plan artifact omitted an E2E applicability entry.")
    status = str(raw.get("status") or "unknown")
    if status not in PLAN_E2E_STATUSES:
        status = "unknown"
    applicable = raw.get("applicable")
    if not isinstance(applicable, bool):
        applicable = True
    conservative = raw.get("conservative")
    if not isinstance(conservative, bool):
        conservative = status in {"conservative-applicable", "unknown"}
    task_count = raw.get("taskCount")
    if not isinstance(task_count, int) or isinstance(task_count, bool) or task_count < 0:
        task_count = 0
    return {
        "applicable": applicable,
        "status": status,
        "reason": _s(raw.get("reason") or "", 500),
        "conservative": conservative,
        "taskCount": task_count,
    }


def _plan_projects(payload: dict[str, Any]) -> tuple[list[str], int, bool] | None:
    projects = payload.get("affectedProjects")
    if not isinstance(projects, list) or not all(isinstance(item, str) for item in projects):
        return None
    count = payload.get("affectedProjectCount")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        count = len(projects)
    known = payload.get("affectedProjectsKnown")
    if not isinstance(known, bool):
        return None
    return projects, count, known


def _plan_policy(payload: dict[str, Any]) -> str:
    policy_raw = payload.get("policy")
    if isinstance(policy_raw, dict) and policy_raw.get("mainCiE2eExcluded") is True:
        return "main-ci-e2e-excluded"
    return "default"


def _plan_validation_summary(payload: dict[str, Any]) -> dict[str, Any]:
    raw = payload.get("validation") if isinstance(payload.get("validation"), dict) else {}
    targets = raw.get("targets") if isinstance(raw.get("targets"), list) else []
    return {
        "status": _s(raw.get("status") or "unknown", 100),
        "reason": _s(raw.get("reason") or "", 200),
        "conservative": raw.get("conservative") is True,
        "hasTasks": raw.get("hasTasks") is not False,
        "taskCount": max(0, _parse_int(raw.get("taskCount"), 0)),
        "targets": [_s(item, 100) for item in targets[:50] if isinstance(item, str)],
        "hasPythonTasks": raw.get("hasPythonTasks") is True,
        "hasBicepTasks": raw.get("hasBicepTasks") is True,
        "needsPythonBackend": raw.get("needsPythonBackend") is True,
        "needsPythonCoverage": raw.get("needsPythonCoverage") is True,
        "needsPythonLint": raw.get("needsPythonLint") is True,
    }


def _plan_scope_summary(raw: Any, scope_head: str) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    mode = raw.get("mode")
    status = raw.get("status")
    if mode not in PLAN_SCOPE_MODES or status not in PLAN_SCOPE_STATUSES:
        return None
    for key in ("base", "head", "reason"):
        if not isinstance(raw.get(key, ""), str):
            return None
    head = str(raw.get("head") or scope_head or "")
    if scope_head and head and head != scope_head:
        return None
    return {
        "mode": mode,
        "base": _s(raw.get("base") or "", 40),
        "head": _s(head, 40),
        "reason": _s(raw.get("reason") or "", 200),
        "status": status,
    }


def _plan_scope_payload(raw: Any, *, include_e2e: bool) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    project_info = _plan_projects(raw)
    if project_info is None:
        return None
    projects, count, known = project_info
    validation = _plan_validation_summary(raw)
    if not isinstance(raw.get("validation"), dict):
        return None
    targets_raw = raw.get("targets")
    if targets_raw is not None and (
        not isinstance(targets_raw, list)
        or not all(isinstance(item, str) for item in targets_raw)
    ):
        return None
    targets = targets_raw if isinstance(targets_raw, list) else []
    payload: dict[str, Any] = {
        "affectedProjects": [_s(item, 200) for item in projects[:MAX_TESTS]],
        "affectedProjectCount": count,
        "affectedProjectsKnown": known,
        "targets": [_s(item, 100) for item in targets[:50]],
        "validation": validation,
    }
    if include_e2e:
        e2e = raw.get("e2e") if isinstance(raw.get("e2e"), dict) else {}
        payload["e2e"] = {
            "web": _plan_e2e_summary(e2e.get("web")),
            "bff": _plan_e2e_summary(e2e.get("bff")),
        }
    else:
        has_python = raw.get("hasPythonTasks")
        payload["hasPythonTasks"] = (
            has_python if isinstance(has_python, bool) else validation["hasPythonTasks"]
        )
    return payload


def _plan_comparison_summary(raw: Any) -> dict[str, Any]:
    unavailable = {
        "available": False,
        "overlapProjectCount": None,
        "cumulativeOnlyProjectCount": None,
        "incrementalOnlyProjectCount": None,
        "cumulativeOnlyProjects": [],
        "incrementalOnlyProjects": [],
    }
    if not isinstance(raw, dict):
        return unavailable
    projects = raw.get("cumulativeOnlyProjects")
    inverse = raw.get("incrementalOnlyProjects")
    if not isinstance(projects, list) or not isinstance(inverse, list):
        return unavailable
    return {
        "available": raw.get("available") is True,
        "overlapProjectCount": raw.get("overlapProjectCount"),
        "cumulativeOnlyProjectCount": raw.get("cumulativeOnlyProjectCount"),
        "incrementalOnlyProjectCount": raw.get("incrementalOnlyProjectCount"),
        "cumulativeOnlyProjects": [_s(item, 200) for item in projects[:MAX_TESTS]],
        "incrementalOnlyProjects": [_s(item, 200) for item in inverse[:MAX_TESTS]],
    }


def _legacy_scope_status(status: str) -> str:
    return {
        "conservative": "conservative",
        "full": "full",
        "empty": "empty",
    }.get(status, "planned")


def _legacy_plan_scope(
    payload: dict[str, Any], status: str, head: str
) -> dict[str, Any]:
    legacy_scope = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
    mode = legacy_scope.get("mode")
    mode = mode if mode in PLAN_SCOPE_MODES else "unknown"
    scope_status = _legacy_scope_status(status)
    incremental_status = "empty" if status == "empty" else scope_status
    return {
        "head": head,
        "incremental": {
            "mode": mode,
            "base": _s(
                legacy_scope.get("incrementalBase") or legacy_scope.get("base") or "",
                40,
            ),
            "head": head,
            "reason": "pr-incremental",
            "status": incremental_status,
        },
        "cumulative": {
            "mode": mode,
            "base": _s(
                legacy_scope.get("cumulativeBase") or legacy_scope.get("base") or "",
                40,
            ),
            "head": head,
            "reason": "pr-cumulative",
            "status": scope_status,
        },
    }


def _legacy_plan_event(payload: dict[str, Any]) -> tuple[str, str]:
    event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
    return _s(event.get("name") or "", 100), _s(event.get("ref") or "", 300)


def _legacy_plan_evidence(payload: dict[str, Any]) -> dict[str, Any] | None:
    status = payload.get("planStatus")
    if status not in PLAN_STATUSES - {"unavailable"}:
        return None
    project_info = _plan_projects(payload)
    if project_info is None:
        return None
    if not isinstance(payload.get("validation"), dict):
        return None
    projects, count, known = project_info
    validation = _plan_validation_summary(payload)
    legacy_scope = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
    head = _s(legacy_scope.get("head") or "", 40)
    projects_bounded = [_s(item, 200) for item in projects[:MAX_TESTS]]
    e2e_raw = payload.get("e2e") if isinstance(payload.get("e2e"), dict) else {}
    event_name, event_ref = _legacy_plan_event(payload)
    return {
        "schemaVersion": 1,
        "status": status,
        "reason": "",
        "policy": _plan_policy(payload),
        "eventName": event_name,
        "eventRef": event_ref,
        "scope": _legacy_plan_scope(payload, status, head),
        "incremental": {
            "affectedProjects": projects_bounded,
            "affectedProjectCount": count,
            "affectedProjectsKnown": known,
            "targets": validation["targets"],
            "validation": validation,
            "e2e": {
                "web": _plan_e2e_summary(e2e_raw.get("web")),
                "bff": _plan_e2e_summary(e2e_raw.get("bff")),
            },
        },
        "cumulative": {
            "affectedProjects": projects_bounded,
            "affectedProjectCount": count,
            "affectedProjectsKnown": known,
            "targets": validation["targets"],
            "validation": validation,
            "hasPythonTasks": validation["hasPythonTasks"],
        },
        "comparison": {
            "available": known,
            "overlapProjectCount": len(projects) if known else None,
            "cumulativeOnlyProjectCount": 0 if known else None,
            "incrementalOnlyProjectCount": 0 if known else None,
            "cumulativeOnlyProjects": [],
            "incrementalOnlyProjects": [],
        },
    }


def _plan_evidence_from_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return _unavailable_plan_evidence("Plan artifact root was not a JSON object.")
    version = payload.get("schemaVersion", 1)
    if version == 1:
        legacy = _legacy_plan_evidence(payload)
        if legacy is not None:
            return legacy
        return _unavailable_plan_evidence("Plan artifact had invalid legacy fields.")
    if version != 2:
        return _unavailable_plan_evidence(
            f"Plan artifact had unsupported schemaVersion {version!r}."
        )
    status = payload.get("planStatus")
    if status not in PLAN_STATUSES - {"unavailable"}:
        return _unavailable_plan_evidence(
            f"Plan artifact had unexpected plan status {status!r}."
        )
    scope = payload.get("scope")
    if not isinstance(scope, dict):
        return _unavailable_plan_evidence("Plan artifact scope was not an object.")
    scope_head = scope.get("head") if isinstance(scope.get("head"), str) else ""
    incremental_scope = _plan_scope_summary(scope.get("incremental"), scope_head)
    cumulative_scope = _plan_scope_summary(scope.get("cumulative"), scope_head)
    incremental = _plan_scope_payload(payload.get("incremental"), include_e2e=True)
    cumulative = _plan_scope_payload(payload.get("cumulative"), include_e2e=False)
    if (
        incremental_scope is None
        or cumulative_scope is None
        or incremental is None
        or cumulative is None
    ):
        return _unavailable_plan_evidence(
            "Plan artifact had invalid incremental/cumulative scope evidence."
        )
    event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
    return {
        "schemaVersion": 2,
        "status": status,
        "reason": "",
        "policy": _plan_policy(payload),
        "eventName": _s(event.get("name") or "", 100),
        "eventRef": _s(event.get("ref") or "", 300),
        "scope": {
            "head": _s(scope_head, 40),
            "incremental": incremental_scope,
            "cumulative": cumulative_scope,
        },
        "incremental": incremental,
        "cumulative": cumulative,
        "comparison": _plan_comparison_summary(payload.get("comparison")),
    }


def _load_plan_evidence(report_dir: Path, env: dict[str, str]) -> dict[str, Any]:
    raw_path = _env(env, "PLAN_FILE")
    candidates = []
    if raw_path:
        candidates.append(Path(raw_path))
        if not Path(raw_path).is_absolute():
            candidates.append(report_dir / Path(raw_path).name)
    candidates.append(report_dir / "ci-plan.json")
    path = next((candidate for candidate in candidates if candidate.is_file()), None)
    if path is None:
        return _unavailable_plan_evidence(
            "Detailed plan artifact was not available for preflight reporting."
        )
    payload, error = _load_json_object(path)
    if error or payload is None:
        return _unavailable_plan_evidence(f"Plan artifact could not be read ({error}).")
    evidence_plan = _plan_evidence_from_payload(payload)
    candidate = _env(env, "CANDIDATE_SHA").lower()
    plan_head = (
        str(evidence_plan.get("scope", {}).get("head") or "").lower()
        if isinstance(evidence_plan.get("scope"), dict)
        else ""
    )
    if (
        evidence_plan.get("status") != "unavailable"
        and candidate
        and plan_head
        and candidate != plan_head
    ):
        return _unavailable_plan_evidence(
            "Plan artifact head did not match the current candidate SHA."
        )
    return evidence_plan


def _preflight_checks(env: dict[str, str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    root_reported = False
    for check_id, label, env_name, code, message in PREFLIGHT_CHECK_SPECS:
        outcome = _env(env, env_name) or "unknown"
        item = _check(check_id, label, True, outcome)
        if outcome == "skipped":
            item["reason"] = "Not run because an earlier mandatory preflight step did not succeed."
        elif outcome == "failure":
            item["reason"] = message
            if not root_reported:
                diagnostics.append(_diagnostic("error", code, message, check_id=check_id))
                root_reported = True
        elif outcome not in {"success"}:
            item["reason"] = "Preflight step outcome was missing or unknown."
            if not root_reported:
                diagnostics.append(_diagnostic("error", code, item["reason"], check_id=check_id))
                root_reported = True
        checks.append(item)
    return checks, diagnostics


def build_preflight_report(report_dir: Path, env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env)
    scope = _scope_from_env(env)
    checks, diagnostics = _preflight_checks(env)
    plan_evidence = _load_plan_evidence(report_dir, env)
    if (
        _env(env, "PLAN_OUTCOME") == "success"
        and plan_evidence["status"] == "unavailable"
    ):
        diagnostics.append(
            _diagnostic(
                "warning",
                "plan-artifact-unavailable",
                str(plan_evidence.get("reason") or "Detailed plan artifact was unavailable."),
                check_id="candidate-plan",
            )
        )
    if plan_evidence["status"] == "conservative":
        diagnostics.append(
            _diagnostic(
                "warning",
                "candidate-plan-conservative",
                "Candidate planning used conservative fallback; dependent jobs must not treat unknown scope as no tasks.",
                check_id="candidate-plan",
            )
        )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "preflight",
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": _producer_status(env, checks),
        "checks": checks[:MAX_CHECKS],
        "evidence": {"plan": plan_evidence},
        "links": _safe_links([_link(WORKFLOW_RUN_LABEL, run["url"], "run")]),
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": "preflight",
            "job": "preflight",
            "collectedBy": COLLECTED_BY,
            "fixture": False,
        },
    }


REQUIRED_DEPENDENCIES = (
    ("preflight", "PREFLIGHT_RESULT"),
    ("validate", "VALIDATE_RESULT"),
    ("web-e2e", "WEB_E2E_RESULT"),
    ("bff-e2e", "BFF_E2E_RESULT"),
    ("sonar", "SONAR_RESULT"),
)
E2E_APPLICABILITY_ENV = {
    "web-e2e": ("WEB_E2E", "Angular"),
    "bff-e2e": ("BFF_E2E", "Python"),
}


def _required_dependency_result(
    job: str, raw: str, fork_pr: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    status = _result_status(raw) if raw != "missing" else "unknown"
    reason = None
    if status == "cancelled":
        reason = "Dependency was cancelled before completion; cancellation is non-passing."
    elif job == "preflight" and raw != "success":
        if raw == "missing":
            reason = "Preflight dependency result was missing; validation cannot be trusted."
        elif status != "success":
            reason = f"Preflight dependency did not succeed (result: {raw})."
    elif job == "sonar" and raw == "skipped" and fork_pr:
        reason = (
            "SonarCloud is unavailable for fork pull requests (OIDC is not granted); "
            "owner-approved exact-candidate verification is required."
        )
    result = {
        "job": job,
        "result": _s(raw, 50),
        "required": True,
        "status": status,
        "reason": reason,
    }
    check = {
        "id": f"gate-{job}",
        "label": PRODUCER_LABELS[job],
        "required": True,
        "status": status,
        "durationSeconds": None,
        "reason": reason,
    }
    return result, check


def _blocked_dependency_result(
    job: str, raw: str, preflight_raw: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    cancelled = _result_status(preflight_raw) == "cancelled"
    status = "cancelled" if cancelled else "blocked"
    reason = (
        "Blocked by preflight cancellation; job was not started."
        if cancelled
        else "Blocked by preflight failure; job was not started."
    )
    result = {
        "job": job,
        "result": _s(raw, 50),
        "required": True,
        "status": status,
        "reason": reason,
        "blockedBy": "preflight",
    }
    check = {
        "id": f"gate-{job}",
        "label": PRODUCER_LABELS[job],
        "required": True,
        "status": status,
        "durationSeconds": None,
        "reason": reason,
    }
    return result, check


def _not_applicable_dependency_result(
    job: str, raw: str, reason: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    result = {
        "job": job,
        "result": _s(raw, 50),
        "required": True,
        "status": "not-applicable",
        "reason": reason,
        "applicability": "verified-not-applicable",
    }
    check = {
        "id": f"gate-{job}",
        "label": PRODUCER_LABELS[job],
        "required": True,
        "status": "not-applicable",
        "durationSeconds": None,
        "reason": reason,
    }
    return result, check


def _preflight_verification_context(env: dict[str, str]) -> bool:
    if _env(env, "PREFLIGHT_RESULT").lower() != "success":
        return False
    candidate = _env(env, "CANDIDATE_SHA").lower()
    scope_head = _first_env(
        env, "PREFLIGHT_HEAD", "PREFLIGHT_SCOPE_HEAD"
    ).lower()
    if not candidate or not scope_head or candidate != scope_head:
        return False
    incremental_known = _first_env(
        env,
        "PREFLIGHT_INCREMENTAL_AFFECTED_PROJECTS_KNOWN",
        "PREFLIGHT_AFFECTED_PROJECTS_KNOWN",
    ).lower()
    if incremental_known != "true":
        return False
    incremental_status = _env(env, "PREFLIGHT_INCREMENTAL_STATUS")
    if incremental_status and incremental_status not in {
        "planned",
        "empty",
        "full",
    }:
        return False
    return _env(env, "PREFLIGHT_PLAN_STATUS") in {
        "planned",
        "empty",
        "full",
        "conservative",
    }


def _main_policy_verified(env: dict[str, str], reason: str) -> bool:
    return (
        reason == "main-ci-e2e-excluded"
        and _env(env, "PREFLIGHT_E2E_POLICY") == "main-ci-e2e-excluded"
        and _env(env, "PREFLIGHT_EVENT_NAME") in {"push", "workflow_dispatch"}
        and _env(env, "PREFLIGHT_EVENT_REF") in {"refs/heads/main", "main"}
    )


def _verified_main_external_sonar(env: dict[str, str]) -> str | None:
    if not _preflight_verification_context(env):
        return None
    if not _main_policy_verified(env, "main-ci-e2e-excluded"):
        return None
    return (
        "SonarCloud analysis runs in the standalone main sonar workflow "
        f"(main-external-sonar policy: {_env(env, 'PREFLIGHT_EVENT_NAME')} on "
        f"{_env(env, 'PREFLIGHT_EVENT_REF')}); not applicable to ordinary main CI."
    )


def _verified_e2e_not_applicable(env: dict[str, str], job: str) -> str | None:
    if not _preflight_verification_context(env):
        return None
    prefix, platform = E2E_APPLICABILITY_ENV[job]
    if _env(env, f"PREFLIGHT_HAS_{prefix}").lower() != "false":
        return None
    status = _env(env, f"PREFLIGHT_{prefix}_STATUS")
    reason = _env(env, f"PREFLIGHT_{prefix}_REASON")
    if status == "not-applicable-no-tasks":
        if (
            reason != "no-tasks"
            or _env(env, "PREFLIGHT_PLAN_STATUS") == "conservative"
            or _env(env, "PREFLIGHT_INCREMENTAL_STATUS")
            in {"conservative", "unknown"}
            or _env(env, "PREFLIGHT_INCREMENTAL_VALIDATION_CONSERVATIVE").lower()
            == "true"
        ):
            return None
        return f"Verified not applicable: no affected {platform} E2E tasks (preflight no-tasks)."
    if status == "not-applicable-main-policy" and _main_policy_verified(env, reason):
        return "Verified not applicable by main CI E2E policy (main-ci-e2e-excluded)."
    return None


def _required_dependency_diagnostics(
    results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    for item in results:
        if item["status"] in {"success", "not-applicable", "blocked"}:
            continue
        check_id = f"gate-{item['job']}"
        if item["status"] == "cancelled":
            message = (
                f"Required job '{item['job']}' was cancelled "
                f"(result: {item['result']})."
            )
            if item.get("blockedBy"):
                message += f" {item.get('reason') or 'Blocked by upstream cancellation.'}"
            diagnostics.append(
                _diagnostic(
                    "warning",
                    "required-job-cancelled",
                    message,
                    check_id=check_id,
                )
            )
            continue
        message = item.get("reason")
        if not message:
            message = (
                f"Required job '{item['job']}' did not succeed "
                f"(result: {item['result']})."
            )
        diagnostics.append(
            _diagnostic(
                "error",
                "required-job-not-succeeded",
                message,
                check_id=check_id,
            )
        )
    return diagnostics


def _required_gate_status(results: list[dict[str, Any]]) -> str:
    non_success = [
        item
        for item in results
        if item["status"] not in {"success", "not-applicable"}
    ]
    if not non_success:
        return "success"
    if all(item["status"] == "cancelled" for item in non_success):
        return "cancelled"
    return "failure"


def _result_blocks_gate(item: dict[str, Any]) -> bool:
    return item["status"] not in {"success", "not-applicable", "blocked"}


def _skipped_e2e_result(
    env: dict[str, str], job: str, raw: str, fork_pr: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    verified_reason = _verified_e2e_not_applicable(env, job)
    if verified_reason:
        return _not_applicable_dependency_result(job, raw, verified_reason)
    result, check = _required_dependency_result(job, raw, fork_pr)
    reason = "E2E job was skipped without verified preflight not-applicable evidence."
    result["reason"] = reason
    check["reason"] = reason
    return result, check


def _skipped_sonar_result(
    env: dict[str, str], raw: str, fork_pr: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    verified_reason = _verified_main_external_sonar(env)
    if verified_reason:
        result, check = _not_applicable_dependency_result(
            "sonar", raw, verified_reason
        )
        result["policy"] = "main-external-sonar"
        check["policy"] = "main-external-sonar"
        return result, check
    result, check = _required_dependency_result("sonar", raw, fork_pr)
    if not fork_pr:
        reason = (
            "SonarCloud analysis was skipped without verified standalone "
            "main-sonar policy; skipped, missing or failed PR/merge-group "
            "Sonar is never a pass."
        )
        result["reason"] = reason
        check["reason"] = reason
    return result, check


def _required_dependency_outcome(
    env: dict[str, str],
    job: str,
    raw: str,
    preflight_raw: str,
    fork_pr: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    blocked = (
        job != "preflight"
        and preflight_raw != "success"
        and raw in {"skipped", "missing", "not-run"}
    )
    if blocked:
        return _blocked_dependency_result(job, raw, preflight_raw)
    if job in E2E_APPLICABILITY_ENV and raw == "skipped":
        return _skipped_e2e_result(env, job, raw, fork_pr)
    if job == "sonar" and raw == "skipped":
        return _skipped_sonar_result(env, raw, fork_pr)
    return _required_dependency_result(job, raw, fork_pr)


def evaluate_required_gate(env: dict[str, str]) -> dict[str, Any]:
    fork_pr = _env(env, "FORK_PR").lower() == "true"
    preflight_raw = _env(env, "PREFLIGHT_RESULT") or "missing"
    results: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    failed_jobs: list[str] = []
    for job, env_name in REQUIRED_DEPENDENCIES:
        raw = _env(env, env_name) or "missing"
        result, check = _required_dependency_outcome(
            env, job, raw, preflight_raw, fork_pr
        )
        results.append(result)
        checks.append(check)
        if _result_blocks_gate(result):
            failed_jobs.append(job)
    status = _required_gate_status(results)
    return {
        "status": status,
        "forkPr": fork_pr,
        "failedJobs": failed_jobs,
        "results": results,
        "checks": checks,
        "diagnostics": _required_dependency_diagnostics(results),
    }


def build_required_report(env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env)
    scope = _scope_from_env(env)
    decision = evaluate_required_gate(env)
    gate_status = decision["status"]
    failed_jobs = decision["failedJobs"]
    results = decision["results"]
    checks = list(decision["checks"])
    if gate_status == "success":
        gate_reason = None
    elif gate_status == "cancelled":
        gate_reason = (
            "Mandatory dependencies were cancelled; Required did not validate "
            "the candidate."
        )
    else:
        gate_reason = (
            "Required dependencies did not succeed: " + ", ".join(failed_jobs)
        )
    checks.append(
        {
            "id": "required-gate",
            "label": "Required aggregate gate",
            "required": True,
            "status": gate_status,
            "durationSeconds": None,
            "reason": gate_reason,
        }
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "required",
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": gate_status,
        "checks": checks[:MAX_CHECKS],
        "evidence": {
            "gate": {
                "status": gate_status,
                "authoritative": True,
                "required": True,
                "forkPr": decision["forkPr"],
                "results": results,
                "failedJobs": failed_jobs,
            }
        },
        "links": _safe_links([_link(WORKFLOW_RUN_LABEL, run["url"], "run")]),
        "diagnostics": _dedupe_diagnostics(decision["diagnostics"]),
        "provenance": {
            "producer": "required",
            "job": "required",
            "collectedBy": COLLECTED_BY,
            "fixture": False,
        },
    }


def collect_report(producer: str, report_dir: Path, env: dict[str, str]) -> dict[str, Any]:
    if producer == "preflight":
        return build_preflight_report(report_dir, env)
    if producer == "validate":
        return build_validate_report(report_dir, env)
    if producer in {"web-e2e", "bff-e2e"}:
        return build_e2e_report(producer, env)
    if producer == "sonar":
        return build_sonar_report(env)
    if producer == "ci-image":
        return build_ci_image_report(env)
    if producer == "required":
        return build_required_report(env)
    raise ValidationError(f"Unknown report producer: {producer}")


# --- validation -----------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _validate_run_identity(run: dict[str, Any], errors: list[str]) -> None:
    for key in ("repository", "workflow"):
        value = run.get(key)
        if not isinstance(value, str) or not value or len(value) > 500:
            errors.append(f"run.{key} must be a non-empty string")
    if not _is_positive_int(run.get("runId")):
        errors.append("run.runId must be a positive integer")
    if not _is_positive_int(run.get("runAttempt")):
        errors.append("run.runAttempt must be a positive integer")
    if run.get("event") not in EVENTS:
        errors.append("run.event is not a supported event")
    if not isinstance(run.get("url"), str) or not _valid_url(run.get("url", "")):
        errors.append("run.url must be an http(s) URL")


def _validate_candidate_refs(candidate: dict[str, Any], errors: list[str]) -> None:
    sha = candidate.get("sha")
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        errors.append("run.candidate.sha must be a 40-character lowercase commit SHA")
    for key in ("ref", "baseRef"):
        if not isinstance(candidate.get(key, ""), str):
            errors.append(f"run.candidate.{key} must be a string")
    base_sha = candidate.get("baseSha", "")
    if not isinstance(base_sha, str) or (base_sha and not SHA_RE.match(base_sha)):
        errors.append("run.candidate.baseSha must be empty or a 40-character SHA")
    pull_request = candidate.get("pullRequest")
    if pull_request is not None and not _is_positive_int(pull_request):
        errors.append("run.candidate.pullRequest must be null or a positive integer")


def _validate_candidate(candidate: Any, errors: list[str]) -> None:
    if not isinstance(candidate, dict):
        errors.append("run.candidate must be an object")
        return
    _validate_candidate_refs(candidate, errors)


def _validate_scope_hashes(scope: dict[str, Any], errors: list[str]) -> None:
    for key in ("base", "head", "incrementalBase", "cumulativeBase"):
        value = scope.get(key, "")
        if not isinstance(value, str):
            errors.append(f"scope.{key} must be a string")
        elif len(value) > 100:
            errors.append(f"scope.{key} is too long")


def _validate_scope_reasons(scope: dict[str, Any], errors: list[str]) -> None:
    for key in ("reason", "validationReason"):
        value = scope.get(key, "")
        if not isinstance(value, str) or len(value) > 500:
            errors.append(f"scope.{key} must be a bounded string")


def _validate_nested_scope_side(
    scope: dict[str, Any], side: str, errors: list[str]
) -> None:
    raw = scope.get(side)
    if raw is None:
        return
    prefix = f"scope.{side}"
    if not isinstance(raw, dict):
        errors.append(f"{prefix} must be an object")
        return
    if raw.get("mode") not in {"affected", "full", "unknown"}:
        errors.append(f"{prefix}.mode must be affected/full/unknown")
    if raw.get("status", "unknown") not in {
        "planned",
        "empty",
        "full",
        "conservative",
        "unknown",
    }:
        errors.append(f"{prefix}.status is invalid")
    for key in ("base", "head", "reason"):
        value = raw.get(key, "")
        if not isinstance(value, str):
            errors.append(f"{prefix}.{key} must be a string")
        elif len(value) > (40 if key in {"base", "head"} else 200):
            errors.append(f"{prefix}.{key} is too long")
    outer_head = scope.get("head") if isinstance(scope.get("head"), str) else ""
    inner_head = raw.get("head") if isinstance(raw.get("head"), str) else ""
    if outer_head and inner_head and outer_head != inner_head:
        errors.append(f"{prefix}.head must match scope.head")


def _validate_scope_value(scope: Any, errors: list[str], require_scope: bool) -> None:
    if scope is None:
        if require_scope:
            errors.append("scope must be present for this producer")
        return
    if not isinstance(scope, dict):
        errors.append("scope must be an object")
        return
    if scope.get("mode") not in {"affected", "full", "unknown"}:
        errors.append("scope.mode must be affected/full/unknown")
    if scope.get("validationMode") not in {"affected", "full", "unknown"}:
        errors.append("scope.validationMode must be affected/full/unknown")
    _validate_scope_hashes(scope, errors)
    _validate_scope_reasons(scope, errors)
    for side in ("incremental", "cumulative"):
        _validate_nested_scope_side(scope, side, errors)


def _validate_run_and_scope(report: dict[str, Any], errors: list[str], *, require_scope: bool) -> None:
    run = report.get("run")
    if not isinstance(run, dict):
        errors.append("run must be an object")
        return
    _validate_run_identity(run, errors)
    _validate_candidate(run.get("candidate"), errors)
    _validate_scope_value(report.get("scope"), errors, require_scope)


def _validate_task_entry(
    task: dict[str, Any], index: int, context: str, errors: list[str]
) -> None:
    prefix = f"{context}.tasks[{index}]"
    if task.get("status") not in TASK_STATUSES:
        errors.append(f"{prefix}.status is invalid")
    if task.get("cache") not in CACHE_STATES:
        errors.append(f"{prefix}.cache is invalid")
    if not isinstance(task.get("id"), str) or not task["id"]:
        errors.append(f"{prefix}.id is required")
    duration = task.get("durationSeconds")
    if duration is not None and (not _is_number(duration) or duration < 0):
        errors.append(f"{prefix}.durationSeconds is invalid")
    for field in ("startedAt", "finishedAt"):
        value = task.get(field)
        if value is not None and (not isinstance(value, str) or not value or len(value) > 64):
            errors.append(f"{prefix}.{field} must be a bounded timestamp string")


def _validate_nx_timeline(
    timeline: Any, prefix: str, errors: list[str]
) -> None:
    if not isinstance(timeline, dict) or timeline.get("status") not in {"available", "unavailable"}:
        errors.append(f"{prefix}.timeline must be an object with a status")
        return
    if timeline["status"] == "available":
        for key in ("spanSeconds", "summedTaskSeconds"):
            value = timeline.get(key)
            if value is not None and (not _is_number(value) or value < 0):
                errors.append(f"{prefix}.timeline.{key} is invalid")
        peak = timeline.get("peakConcurrency")
        if not isinstance(peak, int) or isinstance(peak, bool) or peak < 0:
            errors.append(f"{prefix}.timeline.peakConcurrency must be a non-negative integer")


def _validate_nx_critical_path(
    critical: Any, prefix: str, errors: list[str]
) -> None:
    if not isinstance(critical, dict) or critical.get("status") not in {"available", "unavailable"}:
        errors.append(f"{prefix}.criticalPath must be an object with a status")
        return
    duration = critical.get("durationSeconds")
    if duration is not None and (not _is_number(duration) or duration < 0):
        errors.append(f"{prefix}.criticalPath.durationSeconds is invalid")


def _validate_nx_cli_summary(summary: Any, prefix: str, errors: list[str]) -> None:
    if not isinstance(summary, dict) or summary.get("status") not in {"available", "unavailable"}:
        errors.append(f"{prefix}.cliSummary must be an object with a status")
        return
    for key in ("runDurationSeconds", "criticalPathSeconds"):
        value = summary.get(key)
        if value is not None and (not _is_number(value) or value < 0):
            errors.append(f"{prefix}.cliSummary.{key} is invalid")


def _validate_tasks(tasks: Any, errors: list[str], context: str) -> None:
    if not isinstance(tasks, list):
        errors.append(f"{context}.tasks must be a list")
        return
    if len(tasks) > evidence.MAX_TASKS_PER_INVOCATION:
        errors.append(f"{context}.tasks exceeds the task cap")
    for index, task in enumerate(tasks):
        if not isinstance(task, dict):
            errors.append(f"{context}.tasks[{index}] must be an object")
            break
        _validate_task_entry(task, index, context, errors)


def _validate_nx_execution(nx: dict[str, Any], errors: list[str]) -> None:
    if nx.get("executionMode") not in EXECUTION_MODES:
        errors.append("evidence.nx.executionMode is invalid")
    cloud = nx.get("cloud")
    if not isinstance(cloud, dict) or cloud.get("state") not in CLOUD_STATES:
        errors.append("evidence.nx.cloud.state is invalid")


def _validate_nx_invocation(invocation: dict[str, Any], index: int, errors: list[str]) -> None:
    prefix = f"evidence.nx.invocations[{index}]"
    if not isinstance(invocation.get("id"), str) or not invocation["id"]:
        errors.append(f"{prefix}.id is required")
    _validate_tasks(invocation.get("tasks"), errors, prefix)
    if not isinstance(invocation.get("summary"), dict):
        errors.append(f"{prefix}.summary must be an object")
    if "timeline" in invocation:
        _validate_nx_timeline(invocation.get("timeline"), prefix, errors)
    if "criticalPath" in invocation:
        _validate_nx_critical_path(invocation.get("criticalPath"), prefix, errors)
    if "cliSummary" in invocation:
        _validate_nx_cli_summary(invocation.get("cliSummary"), prefix, errors)


def _validate_nx_invocations(nx: dict[str, Any], errors: list[str]) -> None:
    invocations = nx.get("invocations")
    if not isinstance(invocations, list) or len(invocations) > MAX_INVOCATIONS:
        errors.append("evidence.nx.invocations must be a bounded list")
        return
    for index, invocation in enumerate(invocations):
        if not isinstance(invocation, dict):
            errors.append(f"evidence.nx.invocations[{index}] must be an object")
            continue
        _validate_nx_invocation(invocation, index, errors)


def _validate_nx_resource_metrics(resource: dict[str, Any], errors: list[str]) -> None:
    for key in ("averageCpuCores", "peakCpuCores", "averageMemoryMiB", "peakMemoryMiB"):
        if not _is_number(resource.get(key)):
            errors.append(f"evidence.nx.resourceUsage.{key} must be numeric when available")
    samples = resource.get("samples")
    if not isinstance(samples, int) or isinstance(samples, bool) or samples <= 0:
        errors.append("evidence.nx.resourceUsage.samples must be positive when available")


def _validate_nx_resource(nx: dict[str, Any], errors: list[str]) -> None:
    resource = nx.get("resourceUsage")
    if not isinstance(resource, dict) or not isinstance(resource.get("status"), str):
        errors.append("evidence.nx.resourceUsage must be an object with a status")
        return
    if resource["status"] == "available":
        _validate_nx_resource_metrics(resource, errors)


def _validate_nx_phase_identity(
    phase: dict[str, Any], prefix: str, errors: list[str]
) -> None:
    if not isinstance(phase.get("name"), str) or not phase["name"]:
        errors.append(f"{prefix}.name is required")
    if phase.get("scopeMode") not in {"affected", "full", "unknown"}:
        errors.append(f"{prefix}.scopeMode is invalid")
    if phase.get("executionMode") not in EXECUTION_MODES:
        errors.append(f"{prefix}.executionMode is invalid")


def _validate_nx_phase_runtime(
    phase: dict[str, Any], prefix: str, errors: list[str]
) -> None:
    cloud = phase.get("cloud")
    if not isinstance(cloud, dict) or cloud.get("state") not in CLOUD_STATES:
        errors.append(f"{prefix}.cloud.state is invalid")
    resource = phase.get("resourceUsage")
    if not isinstance(resource, dict) or not isinstance(resource.get("status"), str):
        errors.append(f"{prefix}.resourceUsage must be an object with a status")
    if not isinstance(phase.get("targets"), list):
        errors.append(f"{prefix}.targets must be a list")


def _validate_nx_phases(phases: Any, errors: list[str]) -> None:
    if phases is None:
        return
    if not isinstance(phases, list) or len(phases) > 20:
        errors.append("evidence.nx.phases must be a bounded list")
        return
    for index, phase in enumerate(phases):
        prefix = f"evidence.nx.phases[{index}]"
        if not isinstance(phase, dict):
            errors.append(f"{prefix} must be an object")
            continue
        _validate_nx_phase_identity(phase, prefix, errors)
        _validate_nx_phase_runtime(phase, prefix, errors)


def _validate_nx(nx: Any, errors: list[str]) -> None:
    if not isinstance(nx, dict):
        errors.append("evidence.nx must be an object")
        return
    _validate_nx_execution(nx, errors)
    _validate_nx_invocations(nx, errors)
    if not isinstance(nx.get("aggregate"), dict):
        errors.append("evidence.nx.aggregate must be an object")
    _validate_nx_resource(nx, errors)
    _validate_nx_phases(nx.get("phases"), errors)


def _validate_test_entry(item: dict[str, Any], index: int, errors: list[str]) -> None:
    prefix = f"evidence.tests[{index}]"
    if item.get("status") not in TEST_STATUSES:
        errors.append(f"{prefix}.status is invalid")
    if not isinstance(item.get("id"), str) or not item["id"]:
        errors.append(f"{prefix}.id is required")
    for key in ("total", "passed", "failed", "skipped"):
        value = item.get(key)
        invalid = value is not None and (
            not isinstance(value, int) or isinstance(value, bool) or value < 0
        )
        if invalid:
            errors.append(f"{prefix}.{key} must be a non-negative integer or null")


def _validate_tests(tests: Any, errors: list[str]) -> None:
    if not isinstance(tests, list) or len(tests) > MAX_TESTS:
        errors.append("evidence.tests must be a bounded list")
        return
    for index, item in enumerate(tests):
        if not isinstance(item, dict):
            errors.append(f"evidence.tests[{index}] must be an object")
            break
        _validate_test_entry(item, index, errors)


def _validate_coverage_group(group: dict[str, Any], index: int, errors: list[str]) -> None:
    prefix = f"evidence.coverage.groups[{index}]"
    if group.get("status") not in COVERAGE_GROUP_STATUSES:
        errors.append(f"{prefix}.status is invalid")
    if not isinstance(group.get("id"), str) or not group["id"]:
        errors.append(f"{prefix}.id is required")
    totals = group.get("totals")
    if totals is not None and not isinstance(totals, dict):
        errors.append(f"{prefix}.totals must be an object or null")


def _validate_coverage(coverage: Any, errors: list[str]) -> None:
    if not isinstance(coverage, dict):
        errors.append("evidence.coverage must be an object")
        return
    if not isinstance(coverage.get("status"), str):
        errors.append("evidence.coverage.status is required")
    groups = coverage.get("groups")
    if not isinstance(groups, list) or len(groups) > 20:
        errors.append("evidence.coverage.groups must be a bounded list")
        return
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            errors.append(f"evidence.coverage.groups[{index}] must be an object")
            break
        _validate_coverage_group(group, index, errors)


def _validate_visual_baseline(visual: dict[str, Any], errors: list[str]) -> None:
    baseline = visual.get("baseline")
    if not isinstance(baseline, dict) or baseline.get("status") not in BASELINE_STATUSES:
        errors.append("evidence.visual.baseline.status is invalid")


def _validate_visual_comparison(visual: dict[str, Any], errors: list[str]) -> None:
    comparison = visual.get("comparison")
    if not isinstance(comparison, dict) or comparison.get("status") not in COMPARISON_STATUSES:
        errors.append("evidence.visual.comparison.status is invalid")
        return
    if not isinstance(comparison.get("comparable"), bool):
        errors.append("evidence.visual.comparison.comparable must be boolean")


def _validate_visual_capture(visual: dict[str, Any], errors: list[str]) -> None:
    capture = visual.get("capture")
    if not isinstance(capture, dict) or capture.get("status") not in CAPTURE_STATUSES:
        errors.append("evidence.visual.capture.status is invalid")


def _validate_visual_count_entries(counts: dict[str, Any], errors: list[str]) -> None:
    for key in ("changed", "new", "removed", "unchanged"):
        value = counts.get(key)
        invalid = not isinstance(value, int) or isinstance(value, bool) or value < 0
        if invalid:
            errors.append(f"evidence.visual.counts.{key} must be a non-negative integer")


def _validate_visual_counts(visual: dict[str, Any], errors: list[str]) -> None:
    counts = visual.get("counts")
    if counts is not None and not isinstance(counts, dict):
        errors.append("evidence.visual.counts must be an object or null")
        return
    if isinstance(counts, dict):
        _validate_visual_count_entries(counts, errors)
    comparison_obj = visual.get("comparison")
    comparable = isinstance(comparison_obj, dict) and comparison_obj.get("comparable") is False
    if comparable and counts is not None:
        errors.append("evidence.visual.counts must be null when comparison is not comparable")


def _validate_visual(visual: Any, errors: list[str]) -> None:
    if not isinstance(visual, dict):
        errors.append("evidence.visual must be an object")
        return
    _validate_visual_baseline(visual, errors)
    _validate_visual_comparison(visual, errors)
    _validate_visual_capture(visual, errors)
    _validate_visual_counts(visual, errors)


def _validate_scanner_fields(scanner: dict[str, Any], errors: list[str]) -> None:
    if scanner.get("mode") not in sonar_scanner.MODES:
        errors.append("evidence.sonar.scanner.mode is invalid")
    if scanner.get("classification") not in sonar_scanner.CLASSIFICATIONS:
        errors.append("evidence.sonar.scanner.classification is invalid")
    if not isinstance(scanner.get("reason"), str) or not scanner.get("reason"):
        errors.append("evidence.sonar.scanner.reason is required")
    if scanner.get("scannerTool") not in {sonar_scanner.SCANNER_TOOL, sonar_scanner.MODE_UNKNOWN}:
        errors.append("evidence.sonar.scanner.scannerTool is invalid")
    if not isinstance(scanner.get("metadataPath"), str) or not scanner.get("metadataPath"):
        errors.append("evidence.sonar.scanner.metadataPath is required")


def _validate_scanner_proof(proof: Any, errors: list[str]) -> None:
    if not isinstance(proof, dict):
        errors.append("evidence.sonar.scanner.proof must be an object")
        return
    for key in ("eventName", "eventRef", "candidateSha", "baseSha", "pullRequest"):
        value = proof.get(key, "")
        if not isinstance(value, str) or len(value) > 500:
            errors.append(f"evidence.sonar.scanner.proof.{key} must be a bounded string")


def _validate_sonar_scanner(scanner: Any, errors: list[str]) -> None:
    if not isinstance(scanner, dict):
        errors.append("evidence.sonar.scanner must be an object")
        return
    _validate_scanner_fields(scanner, errors)
    _validate_scanner_proof(scanner.get("proof"), errors)


def _validate_bounded_seconds(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and 0 <= float(value) <= MAX_SONAR_TIMING_SECONDS
    )


def _valid_timing_reason(value: Any) -> bool:
    return value is None or (isinstance(value, str) and len(value) <= 1000)


def _valid_phase_label(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 200


def _validate_sonar_phase_entry(
    item: Any, index: int, seen: set[str], errors: list[str]
) -> None:
    if not isinstance(item, dict):
        errors.append(f"evidence.sonar.phaseTimings.phases[{index}] must be an object")
        return
    phase_id = item.get("id")
    if phase_id not in SONAR_PHASE_IDS or phase_id in seen:
        errors.append(f"evidence.sonar.phaseTimings.phases[{index}].id is invalid")
    else:
        seen.add(phase_id)
    if not _valid_phase_label(item.get("label")):
        errors.append(f"evidence.sonar.phaseTimings.phases[{index}].label is invalid")
    if not _validate_bounded_seconds(item.get("durationSeconds")):
        errors.append(f"evidence.sonar.phaseTimings.phases[{index}].durationSeconds is invalid")


def _validate_sonar_phase_timings(timings: Any, errors: list[str]) -> None:
    if not isinstance(timings, dict):
        errors.append("evidence.sonar.phaseTimings must be an object")
        return
    if timings.get("status") not in {"available", "partial", "not-collected"}:
        errors.append("evidence.sonar.phaseTimings.status is invalid")
    if not _valid_timing_reason(timings.get("reason")):
        errors.append("evidence.sonar.phaseTimings.reason is invalid")
    phases = timings.get("phases")
    if not isinstance(phases, list) or len(phases) > 20:
        errors.append("evidence.sonar.phaseTimings.phases must be a bounded list")
        return
    seen: set[str] = set()
    for index, item in enumerate(phases):
        _validate_sonar_phase_entry(item, index, seen, errors)
    total = timings.get("totalSeconds")
    if total is not None and not _validate_bounded_seconds(total):
        errors.append("evidence.sonar.phaseTimings.totalSeconds is invalid")


def _validate_verifier_timings(timings: Any, errors: list[str]) -> None:
    if timings is None:
        return
    if not isinstance(timings, dict):
        errors.append("evidence.sonar.verifierTimings must be an object or null")
        return
    for key in ("ceTaskWaitSeconds", "gateQuerySeconds", "totalSeconds"):
        value = timings.get(key)
        if value is not None and not _validate_bounded_seconds(value):
            errors.append(f"evidence.sonar.verifierTimings.{key} is invalid")
    polls = timings.get("pollCount")
    if polls is not None and (
        isinstance(polls, bool)
        or not isinstance(polls, int)
        or polls < 0
        or polls > MAX_SONAR_VERIFY_POLLS
    ):
        errors.append("evidence.sonar.verifierTimings.pollCount is invalid")


def _validate_sonar(sonar: Any, errors: list[str]) -> None:
    if not isinstance(sonar, dict):
        errors.append("evidence.sonar must be an object")
        return
    if not isinstance(sonar.get("status"), str):
        errors.append("evidence.sonar.status is required")
    if not isinstance(sonar.get("conditions", []), list):
        errors.append("evidence.sonar.conditions must be a list")
    if "phaseTimings" in sonar:
        _validate_sonar_phase_timings(sonar.get("phaseTimings"), errors)
    if "verifierTimings" in sonar:
        _validate_verifier_timings(sonar.get("verifierTimings"), errors)
    scanner = sonar.get("scanner")
    if scanner is not None:
        _validate_sonar_scanner(scanner, errors)


def _validate_image(image: Any, errors: list[str]) -> None:
    if not isinstance(image, dict):
        errors.append("evidence.image must be an object")
        return
    if image.get("mode") not in {"build", "skip", "unknown"}:
        errors.append("evidence.image.mode is invalid")
    if not isinstance(image.get("status"), str):
        errors.append("evidence.image.status is required")
    if not isinstance(image.get("matchedInputs", []), list):
        errors.append("evidence.image.matchedInputs must be a list")


def _validate_gate_result(item: dict[str, Any], index: int, errors: list[str]) -> None:
    prefix = f"evidence.gate.results[{index}]"
    if not isinstance(item.get("job"), str) or not item["job"]:
        errors.append(f"{prefix}.job is required")
    if not isinstance(item.get("status"), str):
        errors.append(f"{prefix}.status is required")


def _validate_gate(gate: Any, errors: list[str]) -> None:
    if not isinstance(gate, dict):
        errors.append("evidence.gate must be an object")
        return
    if gate.get("status") not in {"success", "failure", "cancelled", "unknown"}:
        errors.append("evidence.gate.status is invalid")
    if gate.get("authoritative") is not True:
        errors.append("evidence.gate.authoritative must be true")
    results = gate.get("results")
    if not isinstance(results, list) or len(results) > 20:
        errors.append("evidence.gate.results must be a bounded list")
        return
    for index, item in enumerate(results):
        if not isinstance(item, dict):
            errors.append(f"evidence.gate.results[{index}] must be an object")
            break
        _validate_gate_result(item, index, errors)


PLAN_STATUSES = {"planned", "empty", "full", "conservative", "unavailable"}
PLAN_E2E_STATUSES = {
    "applicable",
    "not-applicable-no-tasks",
    "not-applicable-main-policy",
    "conservative-applicable",
    "unknown",
}


def _validate_plan_e2e_suite(suite: Any, prefix: str, errors: list[str]) -> None:
    if not isinstance(suite, dict):
        errors.append(f"{prefix} must be an object")
        return
    if not isinstance(suite.get("applicable"), bool):
        errors.append(f"{prefix}.applicable must be boolean")
    if suite.get("status") not in PLAN_E2E_STATUSES:
        errors.append(f"{prefix}.status is invalid")
    if not isinstance(suite.get("reason", ""), str):
        errors.append(f"{prefix}.reason must be a string")
    if not isinstance(suite.get("conservative"), bool):
        errors.append(f"{prefix}.conservative must be boolean")
    task_count = suite.get("taskCount", 0)
    if not isinstance(task_count, int) or isinstance(task_count, bool) or task_count < 0:
        errors.append(f"{prefix}.taskCount must be a non-negative integer")


def _validate_plan_projects(
    raw: dict[str, Any], prefix: str, errors: list[str]
) -> None:
    projects = raw.get("affectedProjects", [])
    if not isinstance(projects, list) or len(projects) > MAX_TESTS:
        errors.append(f"{prefix}.affectedProjects must be a bounded list")
    elif not all(isinstance(item, str) for item in projects):
        errors.append(f"{prefix}.affectedProjects entries must be strings")
    count = raw.get("affectedProjectCount", 0)
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        errors.append(f"{prefix}.affectedProjectCount must be a non-negative integer")
    if not isinstance(raw.get("affectedProjectsKnown"), bool):
        errors.append(f"{prefix}.affectedProjectsKnown must be boolean")


def _validate_plan_targets(
    raw: dict[str, Any], prefix: str, errors: list[str]
) -> None:
    targets = raw.get("targets", [])
    valid = (
        isinstance(targets, list)
        and len(targets) <= 50
        and all(isinstance(item, str) for item in targets)
    )
    if not valid:
        errors.append(f"{prefix}.targets must be a bounded list of strings")


def _validate_plan_validation_summary(
    raw: dict[str, Any], prefix: str, errors: list[str]
) -> None:
    validation = raw.get("validation")
    if not isinstance(validation, dict):
        errors.append(f"{prefix}.validation must be an object")
        return
    if not isinstance(validation.get("status"), str):
        errors.append(f"{prefix}.validation.status must be a string")
    for key in (
        "conservative",
        "hasTasks",
        "hasPythonTasks",
        "hasBicepTasks",
        "needsPythonBackend",
        "needsPythonCoverage",
        "needsPythonLint",
    ):
        if not isinstance(validation.get(key), bool):
            errors.append(f"{prefix}.validation.{key} must be boolean")
    task_count = validation.get("taskCount", 0)
    if not isinstance(task_count, int) or isinstance(task_count, bool) or task_count < 0:
        errors.append(f"{prefix}.validation.taskCount must be a non-negative integer")


def _validate_plan_e2e_block(
    raw: dict[str, Any], prefix: str, errors: list[str]
) -> None:
    e2e = raw.get("e2e")
    if not isinstance(e2e, dict):
        errors.append(f"{prefix}.e2e must be an object")
        return
    for suite in ("web", "bff"):
        _validate_plan_e2e_suite(e2e.get(suite), f"{prefix}.e2e.{suite}", errors)


def _validate_plan_scope_side(
    raw: Any, prefix: str, errors: list[str], *, include_e2e: bool
) -> None:
    if not isinstance(raw, dict):
        errors.append(f"{prefix} must be an object")
        return
    _validate_plan_projects(raw, prefix, errors)
    _validate_plan_targets(raw, prefix, errors)
    _validate_plan_validation_summary(raw, prefix, errors)
    if include_e2e:
        _validate_plan_e2e_block(raw, prefix, errors)
    elif not isinstance(raw.get("hasPythonTasks"), bool):
        errors.append(f"{prefix}.hasPythonTasks must be boolean")


def _validate_plan_scope_header(
    raw: Any, prefix: str, scope_head: str, errors: list[str]
) -> None:
    if not isinstance(raw, dict):
        errors.append(f"{prefix} must be an object")
        return
    if raw.get("mode") not in PLAN_SCOPE_MODES:
        errors.append(f"{prefix}.mode is invalid")
    if raw.get("status") not in PLAN_SCOPE_STATUSES:
        errors.append(f"{prefix}.status is invalid")
    for key in ("base", "head", "reason"):
        value = raw.get(key, "")
        if not isinstance(value, str):
            errors.append(f"{prefix}.{key} must be a string")
        elif len(value) > (40 if key in {"base", "head"} else 200):
            errors.append(f"{prefix}.{key} is too long")
    entry_head = raw.get("head") if isinstance(raw.get("head"), str) else ""
    if scope_head and entry_head and scope_head != entry_head:
        errors.append(f"{prefix}.head must match scope.head")


def _validate_plan_header_fields(
    plan: dict[str, Any], errors: list[str]
) -> None:
    if plan.get("schemaVersion", 1) not in {1, 2}:
        errors.append("evidence.plan.schemaVersion is unsupported")
    if plan.get("status") not in PLAN_STATUSES:
        errors.append("evidence.plan.status is invalid")
    if not isinstance(plan.get("reason", ""), str):
        errors.append("evidence.plan.reason must be a string")
    if plan.get("policy") not in {"default", "main-ci-e2e-excluded", "unknown"}:
        errors.append("evidence.plan.policy is invalid")
    for key in ("eventName", "eventRef"):
        if not isinstance(plan.get(key, ""), str):
            errors.append(f"evidence.plan.{key} must be a string")


def _validate_plan_scope_headers(
    plan: dict[str, Any], errors: list[str]
) -> None:
    scope = plan.get("scope")
    if not isinstance(scope, dict):
        errors.append("evidence.plan.scope must be an object")
        return
    scope_head = scope.get("head") if isinstance(scope.get("head"), str) else ""
    for side in ("incremental", "cumulative"):
        _validate_plan_scope_header(
            scope.get(side), f"evidence.plan.scope.{side}", scope_head, errors
        )


def _validate_plan(plan: Any, errors: list[str]) -> None:
    if not isinstance(plan, dict):
        errors.append("evidence.plan must be an object")
        return
    _validate_plan_header_fields(plan, errors)
    _validate_plan_scope_headers(plan, errors)
    _validate_plan_scope_side(
        plan.get("incremental"), "evidence.plan.incremental", errors, include_e2e=True
    )
    _validate_plan_scope_side(
        plan.get("cumulative"), "evidence.plan.cumulative", errors, include_e2e=False
    )
    comparison = plan.get("comparison")
    if comparison is not None and not isinstance(comparison, dict):
        errors.append("evidence.plan.comparison must be an object")


EVIDENCE_VALIDATORS = {
    "nx": _validate_nx,
    "coverage": _validate_coverage,
    "tests": _validate_tests,
    "visual": _validate_visual,
    "sonar": _validate_sonar,
    "image": _validate_image,
    "gate": _validate_gate,
    "plan": _validate_plan,
}
PERMITTED_EVIDENCE = {
    "preflight": {"plan"},
    "validate": {"nx", "coverage", "tests"},
    "web-e2e": {"tests", "visual"},
    "bff-e2e": {"tests"},
    "sonar": {"sonar"},
    "ci-image": {"image"},
    "required": {"gate"},
}


def _validate_producer_header(report: dict[str, Any], errors: list[str]) -> Any:
    if report.get("schemaVersion") != SCHEMA_VERSION:
        errors.append(
            f"unsupported schemaVersion {report.get('schemaVersion')!r}; expected {SCHEMA_VERSION}"
        )
    if report.get("kind") != PRODUCER_KIND:
        errors.append(f"kind must be {PRODUCER_KIND!r}")
    producer = report.get("producer")
    if producer not in PRODUCERS:
        errors.append("producer is not a recognized producer id")
    generated = report.get("generatedAt")
    if not isinstance(generated, str) or not generated or len(generated) > 64:
        errors.append("generatedAt must be a bounded timestamp string")
    if report.get("status") not in GLOBAL_STATUSES:
        errors.append("status is not in the report status vocabulary")
    return producer


def _validate_check_entry(item: dict[str, Any], index: int, errors: list[str]) -> None:
    prefix = f"checks[{index}]"
    if not isinstance(item.get("id"), str) or not item["id"]:
        errors.append(f"{prefix}.id is required")
    if not isinstance(item.get("label"), str) or not item["label"]:
        errors.append(f"{prefix}.label is required")
    if not isinstance(item.get("required"), bool):
        errors.append(f"{prefix}.required must be boolean")
    if item.get("status") not in CHECK_STATUSES:
        errors.append(f"{prefix}.status is invalid")
    duration = item.get("durationSeconds")
    if duration is not None and (not _is_number(duration) or duration < 0):
        errors.append(f"{prefix}.durationSeconds is invalid")


def _validate_checks_list(checks: Any, errors: list[str]) -> None:
    if not isinstance(checks, list) or len(checks) > MAX_CHECKS:
        errors.append("checks must be a bounded list")
        return
    for index, item in enumerate(checks):
        if not isinstance(item, dict):
            errors.append(f"checks[{index}] must be an object")
            break
        _validate_check_entry(item, index, errors)


def _validate_evidence_payload(sections: Any, producer: Any, errors: list[str]) -> None:
    if not isinstance(sections, dict):
        errors.append("evidence must be an object")
        return
    unknown = set(sections) - set(EVIDENCE_VALIDATORS)
    if unknown:
        errors.append(f"evidence has unknown section(s): {', '.join(sorted(unknown))}")
    for name, validator in EVIDENCE_VALIDATORS.items():
        if name in sections:
            validator(sections[name], errors)
    permitted = PERMITTED_EVIDENCE.get(producer) if isinstance(producer, str) else None
    if permitted is not None:
        unexpected = set(sections) - permitted
        if unexpected:
            errors.append(
                f"evidence section(s) {', '.join(sorted(unexpected))} are not owned by {producer}"
            )


def _validate_provenance(provenance: Any, producer: Any, errors: list[str]) -> None:
    if not isinstance(provenance, dict):
        errors.append("provenance must be an object")
    elif provenance.get("producer") != producer:
        errors.append("provenance.producer must match producer")


def validate_producer_report(report: Any) -> list[str]:
    if not isinstance(report, dict):
        return ["report must be a JSON object"]
    errors: list[str] = []
    producer = _validate_producer_header(report, errors)
    _validate_run_and_scope(report, errors, require_scope=producer == "validate")
    _validate_checks_list(report.get("checks"), errors)
    _validate_evidence_payload(report.get("evidence"), producer, errors)
    _validate_links(report.get("links"), errors)
    _validate_diagnostics(report.get("diagnostics"), errors)
    _validate_provenance(report.get("provenance"), producer, errors)
    return errors


def _validate_link_entry(item: dict[str, Any], index: int, errors: list[str]) -> None:
    label = item.get("label")
    if not isinstance(label, str) or not label or len(label) > 300:
        errors.append(f"links[{index}].label is invalid")
    url = item.get("url")
    if not isinstance(url, str) or not _valid_url(url):
        errors.append(f"links[{index}].url must be an http(s) URL")
    if item.get("kind") not in LINK_KINDS:
        errors.append(f"links[{index}].kind is invalid")


def _validate_links(links: Any, errors: list[str]) -> None:
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        errors.append("links must be a bounded list")
        return
    for index, item in enumerate(links):
        if not isinstance(item, dict):
            errors.append(f"links[{index}] must be an object")
            break
        _validate_link_entry(item, index, errors)


def _validate_diagnostic_entry(item: dict[str, Any], index: int, errors: list[str]) -> None:
    prefix = f"diagnostics[{index}]"
    if item.get("severity") not in SEVERITIES:
        errors.append(f"{prefix}.severity is invalid")
    code = item.get("code")
    if not isinstance(code, str) or not code or len(code) > 120:
        errors.append(f"{prefix}.code is invalid")
    message = item.get("message")
    if not isinstance(message, str) or not message or len(message) > 2000:
        errors.append(f"{prefix}.message is invalid")
    url = item.get("url")
    if url is not None and (not isinstance(url, str) or not _valid_url(url)):
        errors.append(f"{prefix}.url must be an http(s) URL")


def _validate_diagnostics(diagnostics: Any, errors: list[str]) -> None:
    if not isinstance(diagnostics, list) or len(diagnostics) > MAX_DIAGNOSTICS:
        errors.append("diagnostics must be a bounded list")
        return
    for index, item in enumerate(diagnostics):
        if not isinstance(item, dict):
            errors.append(f"diagnostics[{index}] must be an object")
            break
        _validate_diagnostic_entry(item, index, errors)


def _validate_workflow_header(report: dict[str, Any], errors: list[str]) -> None:
    if report.get("schemaVersion") != SCHEMA_VERSION:
        errors.append("workflow report schemaVersion must be 1")
    if report.get("kind") != WORKFLOW_KIND:
        errors.append(f"workflow report kind must be {WORKFLOW_KIND!r}")
    if report.get("status") not in GLOBAL_STATUSES:
        errors.append("workflow report status is invalid")
    if report.get("reportingStatus") not in {"complete", "partial", "invalid"}:
        errors.append("workflow report reportingStatus is invalid")


def _validate_workflow_evidence(sections: Any, errors: list[str]) -> None:
    if not isinstance(sections, dict):
        errors.append("workflow report evidence must be an object")
        return
    unknown = set(sections) - set(EVIDENCE_VALIDATORS)
    if unknown:
        errors.append(f"workflow report evidence has unknown sections: {sorted(unknown)}")
    for name, validator in EVIDENCE_VALIDATORS.items():
        if name in sections:
            validator(sections[name], errors)


def validate_workflow_report(report: Any) -> list[str]:
    if not isinstance(report, dict):
        return ["workflow report must be a JSON object"]
    errors: list[str] = []
    _validate_workflow_header(report, errors)
    _validate_run_and_scope(report, errors, require_scope=False)
    _validate_workflow_evidence(report.get("evidence"), errors)
    _validate_links(report.get("links"), errors)
    _validate_diagnostics(report.get("diagnostics"), errors)
    checks = report.get("checks")
    if not isinstance(checks, list) or len(checks) > MAX_CHECKS * 2:
        errors.append("workflow report checks must be a bounded list")
    return errors


# --- aggregation ----------------------------------------------------------


def _identity(report: dict[str, Any]) -> tuple[str, int, int, str]:
    run = report.get("run", {}) if isinstance(report, dict) else {}
    candidate = run.get("candidate", {}) if isinstance(run, dict) else {}
    return (
        str(run.get("repository") or ""),
        _parse_int(run.get("runId")),
        _parse_int(run.get("runAttempt"), 1),
        str(candidate.get("sha") or ""),
    )


def _producer_report_sources(
    input_dirs: list[Path], extra_reports: list[Path]
) -> list[tuple[str, Path]]:
    sources: list[tuple[str, Path]] = []
    seen_paths: set[Path] = set()
    for directory in input_dirs:
        if not directory.exists():
            continue
        for path in sorted(directory.rglob("*.json")):
            resolved = path.resolve()
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            sources.append((path.stem, path))
    for path in extra_reports:
        resolved = Path(path).resolve()
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        sources.append((path.stem, path))
    return sources


def _dedupe_secondary(items: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        key = tuple(item.get(name) for name in keys)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _unavailable_timings(reason: str) -> dict[str, Any]:
    return {"status": "unavailable", "reason": reason, "source": "github-actions-api"}


def _github_jobs_payload(
    repository: str, run_id: int, run_attempt: int
) -> tuple[Any | None, str | None]:
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        return None, "GITHUB_TOKEN/actions-read is not available to collect GitHub job timings."
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    url = f"{api_url}/repos/{repository}/actions/runs/{run_id}/attempts/{run_attempt}/jobs?per_page=100"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "memorywell-ci-cli",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (json.JSONDecodeError, OSError) as error:
        return None, f"GitHub run jobs API unavailable ({sanitize_text(str(error), 300)})."
    return payload, None


def _timing_job_entry(item: dict[str, Any]) -> tuple[dict[str, Any], dt.datetime | None, dt.datetime | None, float | None]:
    started = evidence._parse_iso(item.get("started_at"))
    completed = evidence._parse_iso(item.get("completed_at"))
    duration = None
    if started is not None and completed is not None and completed >= started:
        duration = round((completed - started).total_seconds(), 3)
    record: dict[str, Any] = {
        "id": item.get("id"),
        "name": sanitize_text(str(item.get("name") or ""), 200),
        "status": sanitize_text(str(item.get("status") or ""), 50) or None,
        "conclusion": sanitize_text(str(item.get("conclusion") or ""), 50) or None,
        "startedAt": item.get("started_at"),
        "completedAt": item.get("completed_at"),
        "durationSeconds": duration,
    }
    url = str(item.get("html_url") or "")
    if _valid_url(url):
        record["url"] = url
    return record, started, completed, duration


def _timing_bounds(
    earliest: dt.datetime | None,
    latest: dt.datetime | None,
    started: dt.datetime | None,
    completed: dt.datetime | None,
) -> tuple[dt.datetime | None, dt.datetime | None]:
    if started is not None:
        earliest = started if earliest is None else min(earliest, started)
    end_marker = completed or started
    if end_marker is not None:
        latest = end_marker if latest is None else max(latest, end_marker)
    return earliest, latest


def _summarize_timing_jobs(
    jobs_source: list[Any],
) -> tuple[list[dict[str, Any]], float]:
    jobs: list[dict[str, Any]] = []
    earliest: dt.datetime | None = None
    latest: dt.datetime | None = None
    completed_seconds = 0.0
    for item in jobs_source:
        if not isinstance(item, dict):
            continue
        record, started, completed, duration = _timing_job_entry(item)
        earliest, latest = _timing_bounds(earliest, latest, started, completed)
        if duration is not None:
            completed_seconds += duration
        jobs.append(record)
    return jobs, completed_seconds, earliest, latest


def _build_timings_payload(
    jobs_source: list[Any], now: dt.datetime
) -> dict[str, Any]:
    jobs, completed_seconds, earliest, latest = _summarize_timing_jobs(jobs_source)
    elapsed = None
    if earliest is not None:
        end_time = max(now, latest or earliest)
        elapsed = round((end_time - earliest).total_seconds(), 3)
    return {
        "status": "available" if jobs else "unavailable",
        "reason": None if jobs else "GitHub run jobs API returned no jobs.",
        "source": "github-actions-api",
        "scope": "elapsed through report generation (not final workflow wall time)",
        "now": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "jobs": jobs[:100],
        "elapsedSeconds": elapsed,
        "completedJobSeconds": round(completed_seconds, 3),
    }


def _fetch_github_run_timings(
    repository: str, run_id: int, run_attempt: int
) -> dict[str, Any]:
    payload, error = _github_jobs_payload(repository, run_id, run_attempt)
    if error is not None:
        return _unavailable_timings(error)
    jobs_source = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs_source, list):
        return _unavailable_timings("GitHub run jobs API returned an unexpected payload.")
    return _build_timings_payload(jobs_source, dt.datetime.now(dt.timezone.utc))


def _record_invalid_report(
    producer: str,
    source: str,
    errors: list[str],
    invalid_reports: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
    code: str,
    message: str,
) -> None:
    invalid_reports.append({"producer": producer, "source": source, "errors": errors})
    diagnostics.append(_diagnostic("error", code, message))


def _read_producer_source(
    stem: str,
    path: Path,
    by_producer: dict[str, tuple[str, Path, dict[str, Any]]],
    invalid_reports: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
) -> None:
    payload, error = _load_json_object(path)
    if error or payload is None:
        _record_invalid_report(
            stem,
            path.name,
            [f"unreadable JSON report ({error})"],
            invalid_reports,
            diagnostics,
            "invalid-report",
            f"Producer report '{path.name}' could not be read ({error}).",
        )
        return
    producer = str(payload.get("producer") or stem)
    errors = validate_producer_report(payload)
    if errors:
        _record_invalid_report(
            producer,
            path.name,
            errors[:10],
            invalid_reports,
            diagnostics,
            "invalid-report",
            f"Producer report '{producer}' failed contract validation: {errors[0]}",
        )
        return
    if producer in by_producer:
        _record_invalid_report(
            producer,
            path.name,
            [f"duplicate report for producer {producer}"],
            invalid_reports,
            diagnostics,
            "duplicate-report",
            f"Duplicate report for producer '{producer}' was ignored ({path.name}).",
        )
        return
    by_producer[producer] = (stem, path, payload)


def _load_producer_reports(
    report_paths: list[tuple[str, Path]]
) -> tuple[
    dict[str, tuple[str, Path, dict[str, Any]]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    by_producer: dict[str, tuple[str, Path, dict[str, Any]]] = {}
    invalid_reports: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for stem, path in report_paths:
        _read_producer_source(stem, path, by_producer, invalid_reports, diagnostics)
    return by_producer, invalid_reports, diagnostics


def _expected_identity(
    by_producer: dict[str, tuple[str, Path, dict[str, Any]]],
    expected_repository: str,
    expected_run_id: int,
    expected_run_attempt: int,
    expected_candidate_sha: str,
) -> tuple[str, int, int, str]:
    repository = expected_repository
    run_id = expected_run_id
    run_attempt = expected_run_attempt
    candidate_sha = expected_candidate_sha
    entries = list(by_producer.values())
    anchor: dict[str, Any] | None = None
    if "required" in by_producer:
        anchor = by_producer["required"][2]
    elif entries:
        anchor = entries[0][2]
    if anchor is not None:
        identity = _identity(anchor)
        repository = repository or identity[0]
        run_id = run_id or identity[1]
        run_attempt = run_attempt or identity[2]
        candidate_sha = candidate_sha or identity[3]
    return repository, run_id, run_attempt, candidate_sha


def _identity_mismatches(
    identity: tuple[str, int, int, str],
    repository: str,
    run_id: int,
    run_attempt: int,
    candidate_sha: str,
) -> list[str]:
    reasons: list[str] = []
    if repository and identity[0] != repository:
        reasons.append(f"repository mismatch ({identity[0]} != {repository})")
    if run_id and identity[1] != run_id:
        reasons.append(f"runId mismatch ({identity[1]} != {run_id})")
    if run_attempt and identity[2] != run_attempt:
        reasons.append(f"runAttempt mismatch ({identity[2]} != {run_attempt})")
    if candidate_sha and identity[3] != candidate_sha:
        reasons.append(
            f"candidate SHA mismatch ({identity[3][:12]} != {candidate_sha[:12]})"
        )
    return reasons


def _accept_matching_reports(
    by_producer: dict[str, tuple[str, Path, dict[str, Any]]],
    repository: str,
    run_id: int,
    run_attempt: int,
    candidate_sha: str,
) -> tuple[
    dict[str, tuple[str, Path, dict[str, Any]]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    accepted: dict[str, tuple[str, Path, dict[str, Any]]] = {}
    invalid_reports: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for producer in PRODUCERS:
        entry = by_producer.get(producer)
        if entry is None:
            continue
        stem, path, payload = entry
        reasons = _identity_mismatches(
            _identity(payload), repository, run_id, run_attempt, candidate_sha
        )
        if reasons:
            _record_invalid_report(
                producer,
                path.name,
                reasons,
                invalid_reports,
                diagnostics,
                "stale-or-mismatched-report",
                f"Producer report '{producer}' was rejected: {'; '.join(reasons)}.",
            )
            continue
        accepted[producer] = (stem, path, payload)
    return accepted, invalid_reports, diagnostics


def _gate_result_map(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> dict[str, dict[str, Any]]:
    entry = accepted.get("required")
    if entry is None:
        return {}
    evidence_value = entry[2].get("evidence")
    gate = evidence_value.get("gate") if isinstance(evidence_value, dict) else None
    results = gate.get("results") if isinstance(gate, dict) else None
    if not isinstance(results, list):
        return {}
    return {
        str(item.get("job")): item for item in results if isinstance(item, dict)
    }


def _expected_current_producers(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> tuple[str, ...]:
    gate_results = _gate_result_map(accepted)
    expected = list(CURRENT_PRODUCERS)
    if "preflight" not in gate_results and "preflight" not in accepted:
        expected = [producer for producer in expected if producer != "preflight"]
    filtered: list[str] = []
    for producer in expected:
        if producer in accepted or producer in {"preflight", "required"}:
            filtered.append(producer)
            continue
        result = gate_results.get(producer)
        if (
            isinstance(result, dict)
            and result.get("blockedBy") == "preflight"
            and result.get("result") != "success"
        ):
            continue
        filtered.append(producer)
    return tuple(filtered)


def _missing_producer_diagnostics(
    expected: tuple[str, ...],
    accepted: dict[str, tuple[str, Path, dict[str, Any]]],
) -> tuple[list[str], list[dict[str, Any]]]:
    missing = [producer for producer in expected if producer not in accepted]
    diagnostics = [
        _diagnostic(
            "error",
            "missing-report",
            f"Producer report '{producer}' is missing or invalid for the current candidate/run.",
        )
        for producer in missing
    ]
    return missing, diagnostics


def _verified_skip_gate_result(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]], producer: str
) -> dict[str, Any] | None:
    result = _gate_result_map(accepted).get(producer)
    if not isinstance(result, dict):
        return None
    if (
        result.get("result") != "skipped"
        or result.get("status") != "not-applicable"
        or result.get("applicability") != "verified-not-applicable"
    ):
        return None
    return result


def _preflight_plan(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> dict[str, Any] | None:
    entry = accepted.get("preflight")
    if entry is None or entry[2].get("status") != "success":
        return None
    evidence_value = entry[2].get("evidence")
    plan = evidence_value.get("plan") if isinstance(evidence_value, dict) else None
    if not isinstance(plan, dict):
        return None
    if plan.get("status") not in {"planned", "empty", "full", "conservative"}:
        return None
    incremental = plan.get("incremental")
    if not isinstance(incremental, dict):
        return None
    if incremental.get("affectedProjectsKnown") is not True:
        return None
    scope = plan.get("scope") if isinstance(plan.get("scope"), dict) else {}
    inc_scope = (
        scope.get("incremental") if isinstance(scope.get("incremental"), dict) else {}
    )
    if inc_scope.get("status") in {"conservative", "unknown"}:
        return None
    return plan


def _plan_main_policy_verified(plan: dict[str, Any], reason: str) -> bool:
    return (
        reason == "main-ci-e2e-excluded"
        and plan.get("policy") == "main-ci-e2e-excluded"
        and plan.get("eventName") in {"push", "workflow_dispatch"}
        and plan.get("eventRef") in {"refs/heads/main", "main"}
    )


def _incremental_e2e_suite(
    plan: dict[str, Any], producer: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    incremental = plan.get("incremental")
    if not isinstance(incremental, dict):
        return None
    e2e = incremental.get("e2e") if isinstance(incremental.get("e2e"), dict) else {}
    key = "web" if producer == "web-e2e" else "bff"
    suite = e2e.get(key) if isinstance(e2e.get(key), dict) else None
    if suite is None or suite.get("applicable") is not False:
        return None
    return incremental, e2e, suite


def _incremental_validation(plan_incremental: dict[str, Any]) -> dict[str, Any]:
    validation = plan_incremental.get("validation")
    return validation if isinstance(validation, dict) else {}


def _no_task_skip_verified(
    plan: dict[str, Any],
    incremental: dict[str, Any],
    reason: str,
) -> bool:
    validation = _incremental_validation(incremental)
    return (
        reason == "no-tasks"
        and plan.get("status") != "conservative"
        and incremental.get("affectedProjectsKnown") is True
        and validation.get("conservative") is not True
    )


def _verified_plan_not_applicable(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]],
    producer: str,
) -> tuple[str, str] | None:
    if _verified_skip_gate_result(accepted, producer) is None:
        return None
    plan = _preflight_plan(accepted)
    if plan is None:
        return None
    resolved = _incremental_e2e_suite(plan, producer)
    if resolved is None:
        return None
    incremental, _e2e, suite = resolved
    status = suite.get("status")
    reason = str(suite.get("reason") or "")
    if status == "not-applicable-no-tasks":
        return (
            (status, reason)
            if _no_task_skip_verified(plan, incremental, reason)
            else None
        )
    if status == "not-applicable-main-policy" and _plan_main_policy_verified(plan, reason):
        return status, reason
    return None


def _synthesized_visual(
    scope: dict[str, Any] | None, reason: str
) -> dict[str, Any]:
    scope_mode = None
    if isinstance(scope, dict):
        incremental = scope.get("incremental")
        scope_mode = (
            incremental.get("mode")
            if isinstance(incremental, dict)
            else scope.get("mode")
        )
    visual_scope = "affected" if scope_mode == "affected" else "full"
    return {
        "status": "not-applicable",
        "scope": visual_scope,
        "baseline": {
            "status": "unavailable",
            "reason": reason,
            "label": "not applicable",
            "provenance": None,
        },
        "comparison": {
            "status": "not-run",
            "complete": False,
            "comparable": False,
            "reason": reason,
            "counts": None,
        },
        "capture": {"status": "not-run", "scope": visual_scope},
        "counts": None,
        "provenance": {
            "current": None,
            "capture": {"status": "not-run", "scope": visual_scope},
            "comparison": {
                "status": "not-run",
                "complete": False,
                "comparable": False,
                "reason": reason,
            },
        },
    }


def _synthesized_e2e_payload(
    producer: str,
    preflight: dict[str, Any],
    required: dict[str, Any],
    reason_text: str,
) -> dict[str, Any]:
    run = required.get("run") if isinstance(required.get("run"), dict) else preflight.get("run")
    scope = preflight.get("scope") if isinstance(preflight.get("scope"), dict) else required.get("scope")
    platform = "angular" if producer == "web-e2e" else "python"
    label = "Web E2E tests" if producer == "web-e2e" else "BFF E2E tests"
    test_record = {
        "id": producer,
        "label": label,
        "platform": platform,
        "status": "not-run",
        "total": None,
        "passed": None,
        "failed": None,
        "skipped": None,
        "durationSeconds": None,
        "suites": None,
        "source": "preflight-applicability",
        "reason": reason_text,
    }
    checks = [
        {
            "id": "e2e-tests",
            "label": "Playwright E2E tests",
            "required": True,
            "status": "not-applicable",
            "durationSeconds": None,
            "reason": reason_text,
        }
    ]
    evidence_sections: dict[str, Any] = {"tests": [test_record]}
    if producer == "web-e2e":
        evidence_sections["visual"] = _synthesized_visual(scope, reason_text)
    run_url = run.get("url") if isinstance(run, dict) else ""
    links = _safe_links([_link(WORKFLOW_RUN_LABEL, str(run_url or ""), "run")])
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": producer,
        "generatedAt": utc_now(),
        "run": run,
        "scope": scope,
        "status": "not-applicable",
        "checks": checks,
        "evidence": evidence_sections,
        "links": links,
        "diagnostics": [],
        "provenance": {
            "producer": producer,
            "job": producer,
            "collectedBy": COLLECTED_BY,
            "fixture": False,
            "synthesized": True,
            "source": "preflight-applicability",
        },
    }


def _synthesized_sonar_payload(
    preflight: dict[str, Any],
    required: dict[str, Any],
    reason_text: str,
) -> dict[str, Any]:
    run = (
        required.get("run")
        if isinstance(required.get("run"), dict)
        else preflight.get("run")
    )
    scope = (
        preflight.get("scope")
        if isinstance(preflight.get("scope"), dict)
        else required.get("scope")
    )
    checks = [
        {
            "id": "sonar-gate",
            "label": "Exact SonarCloud quality gate verification",
            "required": True,
            "status": "not-applicable",
            "durationSeconds": None,
            "reason": reason_text,
        }
    ]
    evidence = {
        "sonar": {
            "status": "not-applicable",
            "reason": reason_text,
            "projectKey": None,
            "ceTaskId": None,
            "analysisId": None,
            "gateStatus": "not-applicable",
            "conditions": [],
            "verifierTimings": None,
        }
    }
    run_url = run.get("url") if isinstance(run, dict) else ""
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "sonar",
        "generatedAt": utc_now(),
        "run": run,
        "scope": scope,
        "status": "not-applicable",
        "checks": checks,
        "evidence": evidence,
        "links": _safe_links([_link(WORKFLOW_RUN_LABEL, str(run_url or ""), "run")]),
        "diagnostics": [],
        "provenance": {
            "producer": "sonar",
            "job": "sonar",
            "collectedBy": COLLECTED_BY,
            "fixture": False,
            "synthesized": True,
            "source": "main-external-sonar",
        },
    }


def _verified_external_sonar_skip_gate_result(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]],
) -> dict[str, Any] | None:
    result = _gate_result_map(accepted).get("sonar")
    if not isinstance(result, dict):
        return None
    if (
        result.get("result") != "skipped"
        or result.get("status") != "not-applicable"
        or result.get("applicability") != "verified-not-applicable"
        or result.get("policy") != "main-external-sonar"
    ):
        return None
    plan = _preflight_plan(accepted)
    if plan is None or not _plan_main_policy_verified(
        plan, "main-ci-e2e-excluded"
    ):
        return None
    return result


def _synthesize_not_applicable_producers(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> None:
    gate_results = _gate_result_map(accepted)
    for producer in ("web-e2e", "bff-e2e"):
        if producer in accepted:
            continue
        verified = _verified_plan_not_applicable(accepted, producer)
        if verified is None:
            continue
        preflight_entry = accepted.get("preflight")
        required_entry = accepted.get("required")
        if preflight_entry is None or required_entry is None:
            continue
        gate_result = gate_results.get(producer) if isinstance(gate_results.get(producer), dict) else {}
        reason = str(gate_result.get("reason") or verified[1])
        payload = _synthesized_e2e_payload(
            producer, preflight_entry[2], required_entry[2], reason
        )
        accepted[producer] = (
            f"synthesized-{producer}",
            Path(f"synthesized-{producer}.json"),
            payload,
        )
    if "sonar" in accepted:
        return
    sonar_result = _verified_external_sonar_skip_gate_result(accepted)
    preflight_entry = accepted.get("preflight")
    required_entry = accepted.get("required")
    if sonar_result is None or preflight_entry is None or required_entry is None:
        return
    reason = str(
        sonar_result.get("reason")
        or "SonarCloud analysis is owned by the standalone main sonar workflow."
    )
    payload = _synthesized_sonar_payload(
        preflight_entry[2], required_entry[2], reason
    )
    accepted["sonar"] = ("synthesized-sonar", Path("synthesized-sonar.json"), payload)


def _aggregate_reporting_status(
    missing: list[str],
    invalid_reports: list[dict[str, Any]],
    present_valid: list[str],
) -> str:
    if not missing and not invalid_reports:
        return "complete"
    if present_valid:
        return "partial"
    return "invalid"


def _fallback_aggregate_run(
    repository: str,
    run_id: int,
    run_attempt: int,
    candidate_sha: str,
    fallback_run: dict[str, Any] | None,
) -> dict[str, Any]:
    if isinstance(fallback_run, dict):
        return fallback_run
    repo = repository or "unknown/unknown"
    effective_run_id = run_id or 1
    return {
        "repository": repo,
        "workflow": "ci",
        "runId": effective_run_id,
        "runAttempt": run_attempt or 1,
        "event": "unknown",
        "url": f"https://github.com/{repo}/actions/runs/{effective_run_id}",
        "candidate": {
            "sha": candidate_sha,
            "ref": "",
            "baseRef": "",
            "baseSha": "",
            "pullRequest": None,
        },
    }


def _select_run_source(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]],
    present_valid: list[str],
    fallback_run: dict[str, Any] | None,
    repository: str,
    run_id: int,
    run_attempt: int,
    candidate_sha: str,
) -> dict[str, Any]:
    run_source = None
    if "required" in accepted:
        run_source = accepted["required"][2].get("run")
    elif present_valid:
        run_source = accepted[present_valid[0]][2].get("run")
    if isinstance(run_source, dict):
        return run_source
    return _fallback_aggregate_run(
        repository, run_id, run_attempt, candidate_sha, fallback_run
    )


def _select_scope(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> dict[str, Any] | None:
    for producer in (
        "preflight",
        "validate",
        "web-e2e",
        "bff-e2e",
        "sonar",
        "ci-image",
    ):
        entry = accepted.get(producer)
        if entry is not None and isinstance(entry[2].get("scope"), dict):
            return entry[2]["scope"]
    return None


EVIDENCE_SECTION_OWNERS = (
    ("plan", "preflight"),
    ("nx", "validate"),
    ("coverage", "validate"),
    ("visual", "web-e2e"),
    ("sonar", "sonar"),
    ("image", "ci-image"),
    ("gate", "required"),
)


def _collect_evidence_sections(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> dict[str, Any]:
    sections_out: dict[str, Any] = {}
    for section, producer in EVIDENCE_SECTION_OWNERS:
        entry = accepted.get(producer)
        if entry is None:
            continue
        evidence_value = entry[2].get("evidence", {})
        value = evidence_value.get(section) if isinstance(evidence_value, dict) else None
        if isinstance(value, dict):
            sections_out[section] = value
    return sections_out


def _tests_for_producer(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]], producer: str
) -> list[dict[str, Any]]:
    entry = accepted.get(producer)
    if entry is None:
        return []
    section = entry[2].get("evidence", {})
    raw_tests = section.get("tests") if isinstance(section, dict) else None
    if not isinstance(raw_tests, list):
        return []
    enriched: list[dict[str, Any]] = []
    for item in raw_tests:
        if isinstance(item, dict):
            record = dict(item)
            record.setdefault("producer", producer)
            enriched.append(record)
    return enriched


def _collect_tests(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> list[dict[str, Any]]:
    tests: list[dict[str, Any]] = []
    for producer in ("web-e2e", "bff-e2e", "validate"):
        tests.extend(_tests_for_producer(accepted, producer))
    return _dedupe_secondary(tests, ("id", "producer"))


GATE_UNKNOWN = {
    "status": "unknown",
    "authoritative": True,
    "required": True,
    "forkPr": False,
    "results": [],
    "failedJobs": [],
    "reason": "Required report unavailable; authoritative gate cannot be inferred.",
}


def _normalize_gate_status(evidence_sections: dict[str, Any]) -> str:
    gate = evidence_sections.get("gate")
    status = gate.get("status") if isinstance(gate, dict) else "unknown"
    if status in {"success", "failure", "cancelled"}:
        return status
    return "unknown"


def _checks_for_producer(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]], producer: str
) -> list[dict[str, Any]]:
    payload = accepted[producer][2]
    checks = payload.get("checks", [])
    if not isinstance(checks, list):
        return []
    result: list[dict[str, Any]] = []
    for check in checks:
        if isinstance(check, dict):
            enriched = dict(check)
            enriched["producer"] = producer
            result.append(enriched)
    return result


def _collect_checks_links_diagnostics(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]],
    present_valid: list[str],
    base_diagnostics: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, str] | None], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    links: list[dict[str, str] | None] = []
    all_diagnostics = list(base_diagnostics)
    for producer in present_valid:
        payload = accepted[producer][2]
        checks.extend(_checks_for_producer(accepted, producer))
        payload_links = payload.get("links", [])
        if isinstance(payload_links, list):
            links.extend(payload_links)
        payload_diagnostics = payload.get("diagnostics", [])
        if isinstance(payload_diagnostics, list):
            all_diagnostics.extend(payload_diagnostics)
    return checks, links, all_diagnostics


def _gate_failure_diagnostics(
    gate_status: str, gate: dict[str, Any], diagnostics: list[dict[str, Any]]
) -> None:
    if gate_status != "failure":
        return
    failed = gate.get("failedJobs") if isinstance(gate.get("failedJobs"), list) else []
    if not failed:
        return
    diagnostics.append(
        _diagnostic(
            "error",
            "gate-failed",
            f"Required gate failed because these jobs did not succeed: {', '.join(str(item) for item in failed[:10])}.",
        )
    )


def _report_links(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]],
    present_valid: list[str],
    run_source: dict[str, Any],
    evidence_sections: dict[str, Any],
) -> list[dict[str, str] | None]:
    links: list[dict[str, str] | None] = []
    for producer in present_valid:
        payload_links = accepted[producer][2].get("links", [])
        if isinstance(payload_links, list):
            links.extend(payload_links)
    nx_section = evidence_sections.get("nx")
    nx_section = nx_section if isinstance(nx_section, dict) else {}
    cloud = nx_section.get("cloud")
    cloud = cloud if isinstance(cloud, dict) else {}
    resource = nx_section.get("resourceUsage")
    resource = resource if isinstance(resource, dict) else {}
    links.append(_link(WORKFLOW_RUN_LABEL, str(run_source.get("url") or ""), "run"))
    links.append(_link("Nx Cloud run", str(cloud.get("runUrl") or ""), "cloud"))
    if resource.get("runUrl"):
        links.append(_link("Nx Cloud resource usage run", str(resource["runUrl"]), "cloud"))
    return links


def _timings_for_aggregate(
    fetch_run_timings: bool,
    repository: str,
    run_id: int,
    run_attempt: int,
    timing_fetcher: Callable[[str, int, int], dict[str, Any]],
) -> dict[str, Any]:
    if not fetch_run_timings or not repository or run_id <= 0:
        return {
            "status": "unavailable",
            "reason": "GitHub run timing collection was not requested.",
            "source": "github-actions-api",
        }
    try:
        return timing_fetcher(repository, run_id, run_attempt or 1)
    except Exception as error:  # noqa: BLE001 - optional metric must not fail reporting
        return {
            "status": "unavailable",
            "reason": f"GitHub run timing collection failed ({sanitize_text(str(error), 200)}).",
            "source": "github-actions-api",
        }


def _timing_links(timings: dict[str, Any]) -> list[dict[str, str] | None]:
    if timings.get("status") != "available":
        return []
    jobs = timings.get("jobs")
    if not isinstance(jobs, list):
        return []
    links: list[dict[str, str] | None] = []
    for job in jobs:
        if isinstance(job, dict) and job.get("url"):
            links.append(_link(f"Job: {job.get('name')}", str(job["url"]), "job"))
    return links


def _producers_summary(
    accepted: dict[str, tuple[str, Path, dict[str, Any]]]
) -> list[dict[str, Any]]:
    return [
        {
            "producer": producer,
            "label": PRODUCER_LABELS[producer],
            "status": accepted[producer][2].get("status"),
            "source": accepted[producer][1].name,
            "generatedAt": accepted[producer][2].get("generatedAt"),
        }
        for producer in PRODUCERS
        if producer in accepted
    ]


def _nx_evidence_trustworthy(aggregate: dict[str, Any]) -> bool:
    available = aggregate.get("availableInvocations")
    if not isinstance(available, int) or isinstance(available, bool) or available <= 0:
        return False
    if aggregate.get("unavailableInvocations") != 0:
        return False
    if aggregate.get("incompleteInvocations") != 0:
        return False
    if aggregate.get("incompatibleData") is True:
        return False
    if aggregate.get("invalidTaskEntries", 0) != 0:
        return False
    return aggregate.get("tasksAvailable") is True


def _no_affected_case(
    scope: dict[str, Any] | None, gate_status: str, evidence_sections: dict[str, Any]
) -> bool | None:
    if not isinstance(scope, dict) or scope.get("mode") != "affected":
        return False
    if gate_status != "success":
        return False
    nx_section = evidence_sections.get("nx")
    aggregate = nx_section.get("aggregate") if isinstance(nx_section, dict) else None
    if not isinstance(aggregate, dict) or not _nx_evidence_trustworthy(aggregate):
        return None
    return aggregate.get("total") == 0 and aggregate.get("invocations", 0) > 0


def aggregate_reports(
    report_paths: list[tuple[str, Path]],
    *,
    expected_repository: str = "",
    expected_run_id: int = 0,
    expected_run_attempt: int = 0,
    expected_candidate_sha: str = "",
    fetch_run_timings: bool = False,
    timing_fetcher: Callable[[str, int, int], dict[str, Any]] = _fetch_github_run_timings,
    fallback_run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    by_producer, invalid_reports, diagnostics = _load_producer_reports(report_paths)
    repository, run_id, run_attempt, candidate_sha = _expected_identity(
        by_producer,
        expected_repository,
        expected_run_id,
        expected_run_attempt,
        expected_candidate_sha,
    )
    accepted, identity_invalid, identity_diagnostics = _accept_matching_reports(
        by_producer, repository, run_id, run_attempt, candidate_sha
    )
    invalid_reports.extend(identity_invalid)
    diagnostics.extend(identity_diagnostics)
    _synthesize_not_applicable_producers(accepted)
    expected_producers = _expected_current_producers(accepted)
    missing, missing_diagnostics = _missing_producer_diagnostics(
        expected_producers, accepted
    )
    diagnostics.extend(missing_diagnostics)
    present_valid = [producer for producer in PRODUCERS if producer in accepted]
    reporting_status = _aggregate_reporting_status(missing, invalid_reports, present_valid)
    run_source = _select_run_source(
        accepted,
        present_valid,
        fallback_run,
        repository,
        run_id,
        run_attempt,
        candidate_sha,
    )
    scope = _select_scope(accepted)
    evidence_sections = _collect_evidence_sections(accepted)
    tests = _collect_tests(accepted)
    if tests:
        evidence_sections["tests"] = tests
    evidence_sections.setdefault("gate", dict(GATE_UNKNOWN))
    gate = evidence_sections["gate"]
    gate_status = _normalize_gate_status(evidence_sections)
    checks, links, all_diagnostics = _collect_checks_links_diagnostics(
        accepted, present_valid, diagnostics
    )
    _gate_failure_diagnostics(gate_status, gate, all_diagnostics)
    links.extend(_report_links(accepted, present_valid, run_source, evidence_sections))
    timings = _timings_for_aggregate(
        fetch_run_timings, repository, run_id, run_attempt, timing_fetcher
    )
    links.extend(_timing_links(timings))
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": WORKFLOW_KIND,
        "generatedAt": now,
        "run": run_source,
        "scope": scope,
        "noAffected": _no_affected_case(scope, gate_status, evidence_sections),
        "status": gate_status,
        "reportingStatus": reporting_status,
        "gate": gate,
        "producers": _producers_summary(accepted),
        "missingProducers": missing,
        "invalidProducers": invalid_reports,
        "checks": checks[: MAX_CHECKS * 2],
        "evidence": evidence_sections,
        "timings": timings,
        "links": _safe_links(links),
        "diagnostics": _dedupe_diagnostics(all_diagnostics),
    }


# --- CLI ------------------------------------------------------------------


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _cmd_collect(args: argparse.Namespace) -> int:
    report_dir = Path(getattr(args, "report_dir") or os.environ.get("CI_REPORT_DIR", "ci-reports"))
    output = Path(args.output)
    report = collect_report(args.producer, report_dir, dict(os.environ))
    errors = validate_producer_report(report)
    if errors:
        print(f"::error::Invalid {args.producer} report: {'; '.join(errors[:5])}", flush=True)
        return 1
    _write_json(output, report)
    print(f"Wrote {args.producer} report to {output}")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    failures = 0
    for raw in args.report:
        path = Path(raw)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            print(f"::error::{path}: unreadable JSON ({error})", flush=True)
            failures += 1
            continue
        kind = payload.get("kind") if isinstance(payload, dict) else None
        errors = (
            validate_workflow_report(payload)
            if kind == WORKFLOW_KIND
            else validate_producer_report(payload)
        )
        if errors:
            failures += 1
            print(f"::error::{path}: {'; '.join(errors[:10])}", flush=True)
        else:
            print(f"{path}: valid {kind} v{payload.get('schemaVersion')}")
    return 1 if failures else 0


def _cmd_aggregate(args: argparse.Namespace) -> int:
    input_dirs = [Path(item) for item in (args.input_dir or [])]
    extra = [Path(item) for item in (args.report or [])]
    sources = _producer_report_sources(input_dirs, extra)
    repository = args.repository or os.environ.get("GITHUB_REPOSITORY", "")
    run_id = _parse_int(args.run_id or os.environ.get("GITHUB_RUN_ID"))
    run_attempt = _parse_int(
        args.run_attempt or os.environ.get("GITHUB_RUN_ATTEMPT"), 1
    )
    candidate = args.candidate_sha or os.environ.get("CANDIDATE_SHA", "")
    aggregate = aggregate_reports(
        sources,
        expected_repository=repository,
        expected_run_id=run_id,
        expected_run_attempt=run_attempt
        if args.run_attempt or os.environ.get("GITHUB_RUN_ATTEMPT")
        else 0,
        expected_candidate_sha=candidate,
        fetch_run_timings=bool(args.fetch_run_timings),
        fallback_run=_run_context(dict(os.environ)),
    )
    errors = validate_workflow_report(aggregate)
    if errors:
        print(f"::error::Aggregated report failed validation: {'; '.join(errors[:5])}", flush=True)
        return 1
    output = Path(args.output)
    _write_json(output, aggregate)
    print(
        f"Wrote workflow report to {output} (gate={aggregate['status']}, "
        f"reporting={aggregate['reportingStatus']}, producers={len(aggregate['producers'])})"
    )
    return 0


def _read_render_payload(path: Path) -> tuple[Any | None, str | None]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except OSError as error:
        return None, f"workflow report is missing or unreadable ({error})"
    except json.JSONDecodeError as error:
        return None, f"workflow report is not valid JSON ({error})"


def _render_payload(payload: Any, max_chars: int) -> tuple[str, str | None]:
    if not isinstance(payload, dict):
        message = "workflow report is not a JSON object"
        return dashboard.render_error_markdown(message, max_chars=max_chars), message
    errors = validate_workflow_report(payload)
    if errors:
        message = "; ".join(errors[:5])
        return dashboard.render_invalid_markdown(errors, max_chars=max_chars), message
    return dashboard.render_workflow_report(payload, max_chars=max_chars), None


def _write_render_output(path: Path, markdown: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown if markdown.endswith("\n") else markdown + "\n", encoding="utf-8")


def _append_summary(path: Path, markdown: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(markdown if markdown.endswith("\n") else markdown + "\n")


def _cmd_render(args: argparse.Namespace) -> int:
    max_chars = args.max_chars if args.max_chars > 0 else dashboard.DEFAULT_MAX_CHARS
    payload, read_error = _read_render_payload(Path(args.report))
    if read_error is not None:
        markdown = dashboard.render_error_markdown(read_error, max_chars=max_chars)
        failure = read_error
    else:
        markdown, failure = _render_payload(payload, max_chars)
    if args.output:
        _write_render_output(Path(args.output), markdown)
    if args.summary_file:
        _append_summary(Path(args.summary_file), markdown)
    if failure is not None:
        print(f"::error::Cannot render consolidated CI dashboard: {failure}", flush=True)
        return 1
    if args.output or args.summary_file:
        print(f"Rendered CI workflow dashboard ({len(markdown)} chars)")
    else:
        print(markdown)
    return 0


def _required_result_env_override(
    value: str | None, env_name: str
) -> str:
    if value is not None:
        return value
    return os.environ.get(env_name, "")


def _cmd_required_gate(args: argparse.Namespace) -> int:
    env = dict(os.environ)
    overrides = (
        ("PREFLIGHT_RESULT", getattr(args, "preflight_result", None)),
        ("VALIDATE_RESULT", args.validate_result),
        ("WEB_E2E_RESULT", args.web_e2e_result),
        ("BFF_E2E_RESULT", args.bff_e2e_result),
        ("SONAR_RESULT", args.sonar_result),
        ("FORK_PR", args.fork_pr),
    )
    for env_name, value in overrides:
        if value is not None:
            env[env_name] = value
    decision = evaluate_required_gate(env)
    for item in decision["diagnostics"]:
        level = "warning" if item["severity"] == "warning" else "error"
        print(f"::{level}::{item['message']}", flush=True)
    if decision["status"] == "success":
        print("Required CI gate passed.")
        return 0
    print(
        "Required CI gate did not pass "
        f"(decision: {decision['status']}; failed: {', '.join(decision['failedJobs'])}).",
        flush=True,
    )
    if decision["status"] == "cancelled":
        print(
            "Cancellation cannot be emitted from a shell exit code; failing closed "
            "with exit 1.",
            flush=True,
        )
    return 1


def _cmd_summarize(args: argparse.Namespace) -> int:
    path = Path(args.report)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"::error::Cannot read validate report: {sanitize_text(str(error), 200)}", flush=True)
        return 1
    errors = validate_producer_report(payload) if isinstance(payload, dict) else ["report must be an object"]
    if isinstance(payload, dict) and payload.get("producer") != "validate":
        errors.append("report must be a validate producer report")
    if errors:
        print(f"::error::Invalid validate report: {'; '.join(errors[:5])}", flush=True)
        return 1
    max_slowest = max(1, min(int(args.max_slowest), 10))
    text = diagnostics.render_validate_summary(payload, max_slowest=max_slowest)
    if args.output:
        _write_text_output(Path(args.output), text)
    print(text, end="", flush=True)
    return 0


def _write_text_output(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _configure_public_projection(report_sub: Any) -> None:
    from . import public_report

    public_report.configure_parser(report_sub)


def configure_parser(subparsers: Any) -> None:
    gate = subparsers.add_parser(
        "required-gate",
        help="Evaluate mandatory Required dependency results fail-closed",
    )
    gate.add_argument("--preflight-result", default=None)
    gate.add_argument("--validate-result", default=None)
    gate.add_argument("--web-e2e-result", default=None)
    gate.add_argument("--bff-e2e-result", default=None)
    gate.add_argument("--sonar-result", default=None)
    gate.add_argument("--fork-pr", default=None)
    gate.set_defaults(func=_cmd_required_gate)

    report = subparsers.add_parser(
        "report",
        help="Collect, validate and aggregate versioned CI evidence reports",
    )
    report_sub = report.add_subparsers(dest="report_command", required=True)

    collect = report_sub.add_parser("collect", help="Collect one producer report from CI evidence")
    collect.add_argument("producer", choices=PRODUCERS)
    collect.add_argument("--output", required=True)
    collect.add_argument("--report-dir", default="ci-reports")
    collect.set_defaults(func=_cmd_collect)

    validate = report_sub.add_parser("validate", help="Validate producer or workflow report JSON")
    validate.add_argument("--report", action="append", required=True)
    validate.set_defaults(func=_cmd_validate)

    aggregate = report_sub.add_parser(
        "aggregate", help="Validate and aggregate producer reports into one workflow report"
    )
    aggregate.add_argument("--input-dir", action="append", default=[])
    aggregate.add_argument("--report", action="append", default=[])
    aggregate.add_argument("--output", required=True)
    aggregate.add_argument("--repository", default="")
    aggregate.add_argument("--run-id", default="")
    aggregate.add_argument("--run-attempt", default="")
    aggregate.add_argument("--candidate-sha", default="")
    aggregate.add_argument("--fetch-run-timings", action="store_true")
    aggregate.set_defaults(func=_cmd_aggregate)

    render = report_sub.add_parser(
        "render", help="Render a validated workflow report as failure-first Markdown"
    )
    render.add_argument("--report", required=True)
    render.add_argument("--output", default="")
    render.add_argument("--summary-file", default="")
    render.add_argument("--max-chars", type=int, default=dashboard.DEFAULT_MAX_CHARS)
    render.set_defaults(func=_cmd_render)

    summarize = report_sub.add_parser(
        "summarize",
        help="Print concise sanitized Nx task timing/cache/bottleneck diagnostics for CI logs",
    )
    summarize.add_argument("--report", required=True)
    summarize.add_argument("--output", default="")
    summarize.add_argument("--max-slowest", type=int, default=diagnostics.DEFAULT_MAX_SLOWEST)
    summarize.set_defaults(func=_cmd_summarize)

    _configure_public_projection(report_sub)
