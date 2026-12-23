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
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

from . import evidence
from .validation import ValidationError, sanitize_text

SCHEMA_VERSION = 1
PRODUCER_KIND = "ci-producer-report"
WORKFLOW_KIND = "ci-workflow-report"

PRODUCERS = ("validate", "web-e2e", "bff-e2e", "sonar", "ci-image", "required")
PRODUCER_LABELS = {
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
    "outage",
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


def _dedupe_diagnostics(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    order = {"error": 0, "warning": 1, "info": 2}
    for item in sorted(items, key=lambda value: order.get(str(value.get("severity")), 9)):
        if not isinstance(item, dict):
            continue
        cleaned = _diagnostic(
            str(item.get("severity") or "info"),
            str(item.get("code") or "diagnostic"),
            str(item.get("message") or ""),
            check_id=str(item.get("checkId") or "") or None,
            url=str(item.get("url") or "") or None,
        )
        key = (cleaned["severity"], cleaned["code"], cleaned["message"])
        if not cleaned["message"] or key in seen:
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


def _run_context(env: dict[str, str], *, now: str | None = None) -> dict[str, Any]:
    repository = _env(env, "RUN_REPOSITORY") or _env(env, "GITHUB_REPOSITORY") or "unknown/unknown"
    run_id = _parse_int(_env(env, "RUN_ID") or _env(env, "GITHUB_RUN_ID"))
    run_attempt = _parse_int(_env(env, "RUN_ATTEMPT") or _env(env, "GITHUB_RUN_ATTEMPT"), 1)
    if run_attempt < 1:
        run_attempt = 1
    event = _env(env, "RUN_EVENT") or _env(env, "GITHUB_EVENT_NAME") or "unknown"
    if event not in EVENTS:
        event = "unknown"
    server = _env(env, "GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_url = _env(env, "RUN_URL") or (
        f"{server}/{repository}/actions/runs/{run_id}" if run_id else ""
    )
    sha = _env(env, "CANDIDATE_SHA") or _env(env, "GITHUB_SHA")
    ref = (
        _env(env, "CANDIDATE_REF")
        or _env(env, "GITHUB_HEAD_REF")
        or _env(env, "GITHUB_REF_NAME")
    )
    base_ref = _env(env, "BASE_REF") or _env(env, "GITHUB_BASE_REF")
    base_sha = _env(env, "BASE_SHA")
    pr_number = _parse_int(_env(env, "PR_NUMBER"))
    candidate: dict[str, Any] = {
        "sha": sha,
        "ref": _s(ref, 200),
        "baseRef": _s(base_ref, 200),
        "baseSha": _s(base_sha, 40),
        "pullRequest": pr_number if pr_number > 0 else None,
    }
    return {
        "repository": _s(repository, 200),
        "workflow": _s(_env(env, "RUN_WORKFLOW") or "ci", 100),
        "runId": run_id,
        "runAttempt": run_attempt,
        "event": event,
        "url": _s(run_url, 2000),
        "candidate": candidate,
    }


def _scope_from_env(env: dict[str, str]) -> dict[str, Any] | None:
    if "SCOPE_MODE" not in env:
        return None
    mode = _env(env, "SCOPE_MODE") or "unknown"
    validation_mode = _env(env, "VALIDATION_MODE") or mode
    if mode not in {"affected", "full", "unknown"}:
        mode = "unknown"
    if validation_mode not in {"affected", "full", "unknown"}:
        validation_mode = "unknown"
    return {
        "mode": mode,
        "reason": _s(_env(env, "SCOPE_REASON"), 200),
        "validationMode": validation_mode,
        "validationReason": _s(_env(env, "VALIDATION_REASON"), 200),
        "base": _s(_env(env, "SCOPE_BASE"), 40),
        "head": _s(_env(env, "SCOPE_HEAD"), 40),
        "incrementalBase": _s(_env(env, "SCOPE_INCREMENTAL_BASE"), 40),
        "cumulativeBase": _s(_env(env, "SCOPE_CUMULATIVE_BASE"), 40),
    }


def _producer_status(env: dict[str, str], checks: list[dict[str, Any]]) -> str:
    job_status = _env(env, "JOB_STATUS").lower()
    if job_status == "success":
        return "success"
    if job_status == "failure":
        return "failure"
    if job_status == "cancelled":
        return "cancelled"
    if job_status == "skipped":
        return "skipped"
    statuses = [item["status"] for item in checks if item.get("required")]
    if "failure" in statuses:
        return "failure"
    if "cancelled" in statuses:
        return "cancelled"
    if "blocked" in statuses:
        return "blocked"
    if any(item in {"unknown", "unavailable"} for item in statuses):
        return "unknown"
    if not statuses:
        return "unknown"
    return "success"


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


def aggregate_nx_invocations(invocations: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate compatible invocations without double-counting invocation IDs."""
    unique: dict[str, dict[str, Any]] = {}
    invalid = 0
    for index, invocation in enumerate(invocations):
        if not isinstance(invocation, dict):
            invalid += 1
            continue
        invocation_id = str(invocation.get("id") or f"invocation-{index}")
        if invocation_id in unique:
            # Identical invocation IDs are the same recorded invocation.
            duplicate = unique[invocation_id]
            if duplicate != invocation:
                invalid += 1
            continue
        unique[invocation_id] = invocation
    totals: dict[str, Any] = {
        "invocations": len(unique),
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
    }
    by_project: dict[str, dict[str, Any]] = {}
    by_target: dict[str, dict[str, Any]] = {}
    slowest: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for invocation in unique.values():
        if invocation.get("available") is False:
            totals["incompatibleData"] = True
            continue
        tasks = invocation.get("tasks") if isinstance(invocation.get("tasks"), list) else []
        if invocation.get("summary", {}).get("tasksTruncated"):
            totals["tasksTruncated"] = True
        for task in tasks:
            if not isinstance(task, dict):
                invalid += 1
                continue
            project = str(task.get("project") or "unknown")
            target = str(task.get("target") or "unknown")
            status = str(task.get("status") or "unknown")
            cache = str(task.get("cache") or "unknown")
            duration = _parse_float(task.get("durationSeconds"))
            totals["total"] += 1
            if status == "success":
                totals["passed"] += 1
            elif status == "failure":
                totals["failed"] += 1
            elif status == "skipped":
                totals["skipped"] += 1
            elif status == "cancelled":
                totals["cancelled"] += 1
            else:
                totals["unknown"] += 1
            if cache == "local-hit":
                totals["localCacheHits"] += 1
            elif cache == "remote-hit":
                totals["remoteCacheHits"] += 1
            elif cache == "miss":
                totals["cacheMisses"] += 1
            elif cache == "non-cacheable":
                totals["nonCacheable"] += 1
            elif cache == "unknown":
                totals["unknownCache"] += 1
            project_stats = by_project.setdefault(
                project,
                {"project": project, "tasks": 0, "failed": 0, "cacheHits": 0, "cacheMisses": 0},
            )
            project_stats["tasks"] += 1
            target_stats = by_target.setdefault(
                target,
                {"target": target, "tasks": 0, "failed": 0, "cacheHits": 0, "cacheMisses": 0},
            )
            target_stats["tasks"] += 1
            if status == "failure":
                project_stats["failed"] += 1
                target_stats["failed"] += 1
                failed.append(
                    {
                        "id": str(task.get("id") or ""),
                        "project": project,
                        "target": target,
                        "status": status,
                        "durationSeconds": duration,
                    }
                )
            if cache in {"local-hit", "remote-hit"}:
                project_stats["cacheHits"] += 1
                target_stats["cacheHits"] += 1
            elif cache == "miss":
                project_stats["cacheMisses"] += 1
                target_stats["cacheMisses"] += 1
            if duration is not None:
                slowest.append(
                    {
                        "id": str(task.get("id") or ""),
                        "project": project,
                        "target": target,
                        "durationSeconds": duration,
                    }
                )
    denominator = totals["localCacheHits"] + totals["remoteCacheHits"] + totals["cacheMisses"]
    totals["cacheableObserved"] = denominator
    if denominator > 0:
        totals["cacheHitRatePercent"] = round(
            (totals["localCacheHits"] + totals["remoteCacheHits"]) / denominator * 100, 2
        )
    return {
        **totals,
        "invalidTaskEntries": invalid,
        "slowestTasks": sorted(
            slowest, key=lambda item: item["durationSeconds"], reverse=True
        )[:10],
        "failedTasks": failed[:50],
        "byProject": sorted(by_project.values(), key=lambda item: (-item["tasks"], item["project"]))[:100],
        "byTarget": sorted(by_target.values(), key=lambda item: (-item["tasks"], item["target"]))[:50],
    }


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


def build_validate_report(
    report_dir: Path, env: dict[str, str], *, auto_discover_nx: bool = True
) -> dict[str, Any]:
    now = utc_now()
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    run = _run_context(env, now=now)
    scope = _scope_from_env(env) or {
        "mode": "unknown",
        "reason": "scope unavailable",
        "validationMode": "unknown",
        "validationReason": "scope unavailable",
        "base": "",
        "head": _env(env, "CANDIDATE_SHA"),
        "incrementalBase": "",
        "cumulativeBase": "",
    }
    log_path = report_dir / "nx-output.log"
    log_text = ""
    if log_path.is_file():
        try:
            log_text = log_path.read_text(encoding="utf-8", errors="replace")[:200000]
        except OSError:
            log_text = ""
    cacheability = evidence.load_cacheability(Path.cwd())
    execution_mode = _env(env, "NX_EXECUTION_MODE") or "local"
    if execution_mode not in EXECUTION_MODES:
        execution_mode = "unknown"
    execution_reason = _env(env, "NX_EXECUTION_REASON") or (
        "Fresh validation bypasses Nx cache." if _env(env, "FRESH_VALIDATION").lower() == "true"
        else "No-cloud local execution." if _env(env, "NX_NO_CLOUD").lower() == "true"
        else "Non-distributed local Nx execution."
    )
    invocation = evidence.collect_nx_invocation(
        report_dir,
        cacheability,
        invocation_id="nx-validation",
        command=_env(env, "NX_COMMAND")
        or f"nx {'run-many' if scope['validationMode'] == 'full' else 'affected'} -t lint build test:coverage --parallel={_env(env, 'NX_PARALLEL', '2')}",
        exit_code=_check_outcome(env, "NX_OUTCOME", report_dir / "nx-exit-code.txt"),
        scope=scope["validationMode"],
        mode=execution_mode,
        log_path=log_path,
        auto_discover=auto_discover_nx,
    )
    invocations = [invocation]
    aggregate = aggregate_nx_invocations(invocations)
    cloud = _nx_cloud_state(env, log_text)
    resource = evidence.parse_resource_metrics(report_dir / "nx-metrics")
    if execution_mode in {"no-cloud", "local-fallback"} or cloud["state"] in {
        "disabled",
        "bypassed",
        "unavailable",
    }:
        resource = {
            "status": "unavailable",
            "source": "nx-cloud-local-metrics",
            "reason": (
                "Resource usage collection is unavailable because this invocation ran without Nx Cloud "
                f"({cloud['state']})."
            ),
        }
    resource["mode"] = "distributed" if execution_mode == "distributed" else "non-distributed"
    if cloud.get("runUrl"):
        resource["runUrl"] = cloud["runUrl"]
    resource["credits"] = _credits_evidence(cloud["state"], execution_mode, resource["status"])
    nx_evidence: dict[str, Any] = {
        "executionMode": execution_mode,
        "executionReason": _s(execution_reason, 500),
        "cloud": cloud,
        "invocations": invocations,
        "aggregate": aggregate,
        "resourceUsage": resource,
    }
    if execution_mode == "local-fallback":
        nx_evidence["fallback"] = {
            "attempted": True,
            "reason": _s(_env(env, "NX_FALLBACK_REASON") or execution_reason, 300),
        }
    checks: list[dict[str, Any]] = []
    check_specs = [
        ("pre-commit", "Fast pre-commit hooks", "PRE_COMMIT_OUTCOME", None),
        ("format-nx", "Nx formatting", "FORMAT_NX_OUTCOME", None),
        ("format-dotnet", ".NET formatting", "FORMAT_DOTNET_OUTCOME", None),
        ("format-go", "Go formatting", "FORMAT_GO_OUTCOME", None),
        ("shell-logging", "Shell syntax, ShellCheck and logging", "SHELL_OUTCOME", None),
        ("bicep-build", "Compile Bicep templates", "BICEP_BUILD_OUTCOME", "BICEP_NOT_APPLICABLE_REASON"),
        ("bicep-format", "Bicep formatting", "BICEP_FORMAT_OUTCOME", "BICEP_NOT_APPLICABLE_REASON"),
        ("conformance", "Nx conformance checks", "CONFORMANCE_OUTCOME", None),
        ("docs-duplication", "Documentation duplication", "DOCS_DUP_OUTCOME", None),
        ("nx-validation", "Unified Nx lint, build and test:coverage", "NX_OUTCOME", None),
        ("coverage-verification", "Mandatory coverage outputs", "VERIFY_COVERAGE_OUTCOME", None),
    ]
    for check_id, label, env_name, not_applicable_env in check_specs:
        item = _env_check(
            env,
            check_id,
            label,
            env_name,
            required=True,
            not_applicable_reason_env=not_applicable_env,
        )
        if item is not None:
            checks.append(item)
    # Optional always-evaluated summaries are informational.
    for check_id, label, env_name in [
        ("coverage-summary-dotnet", ".NET coverage summary", "COVERAGE_DOTNET_OUTCOME"),
        ("coverage-summary-web", "Web and agnostic coverage summary", "COVERAGE_WEB_OUTCOME"),
        ("coverage-summary-tools", "Tools coverage summary", "COVERAGE_TOOLS_OUTCOME"),
    ]:
        item = _env_check(env, check_id, label, env_name, required=False)
        if item is not None:
            checks.append(item)
    coverage_verify_outcome = _env(env, "VERIFY_COVERAGE_OUTCOME", "skipped")
    verify_log = ""
    coverage_log_path = report_dir / "coverage-verify.log"
    if coverage_log_path.is_file():
        try:
            verify_log = coverage_log_path.read_text(encoding="utf-8", errors="replace")[:50000]
        except OSError:
            verify_log = ""
    verify_messages = [
        _s(line.strip(), 300)
        for line in verify_log.splitlines()
        if line.strip()
    ][:50]
    no_projects = "No test:coverage projects in scope" in verify_log
    groups = [
        evidence.load_coverage_group(
            report_dir / "coverage-dotnet.json", "dotnet", ".NET"
        ),
        evidence.load_coverage_group(
            report_dir / "coverage-web.json", "web-agnostic", "Web and agnostic libs"
        ),
        evidence.load_coverage_group(
            report_dir / "coverage-ci-cli.json", "ci-cli", "CI CLI"
        ),
    ]
    go_percent = _parse_float(_env(env, "GO_COVERAGE_PERCENT"))
    if go_percent is None:
        go_file = report_dir / "go-coverage-percent.txt"
        if go_file.is_file():
            try:
                go_percent = _parse_float(go_file.read_text(encoding="utf-8").strip())
            except OSError:
                go_percent = None
    if go_percent is None:
        groups.append(
            {
                "id": "go-cli",
                "label": "Go CLI",
                "status": "unavailable",
                "reason": "Go statement coverage total was not captured.",
                "source": "go tool cover -func",
                "reports": [],
                "totals": None,
            }
        )
    else:
        groups.append(
            {
                "id": "go-cli",
                "label": "Go CLI",
                "status": "available",
                "source": "go tool cover -func",
                "reports": [],
                "totals": {"linePercent": go_percent},
            }
        )
    verification_status = _outcome_status(coverage_verify_outcome)
    if coverage_verify_outcome == "skipped" and verify_messages == []:
        verification_status = "not-run"
    if verification_status == "success" and no_projects:
        coverage_status = "not-applicable"
        coverage_reason = "No test:coverage projects were in scope; no coverage reports were required."
    elif verification_status == "success":
        coverage_status = "success"
        coverage_reason = None
    elif verification_status == "failure":
        coverage_status = "failure"
        coverage_reason = "Mandatory coverage output verification failed."
    else:
        coverage_status = verification_status
        coverage_reason = "Coverage verification did not complete."
    coverage_evidence: dict[str, Any] = {
        "status": coverage_status,
        "reason": coverage_reason,
        "verification": {
            "status": verification_status,
            "messages": verify_messages,
            "required": not no_projects,
        },
        "groups": groups,
    }
    diagnostics: list[dict[str, Any]] = []
    for check in checks:
        if check["required"] and check["status"] not in {"success", "not-applicable"}:
            if check["id"] == "nx-validation":
                failed_tasks = aggregate.get("failedTasks") or []
                failed_ids = [item["id"] for item in failed_tasks[:10]]
                message = (
                    "Unified Nx validation failed"
                    + (f" for tasks: {', '.join(failed_ids)}" if failed_ids else "")
                )
                diagnostics.append(
                    _diagnostic(
                        "error",
                        "nx-task-failure",
                        message,
                        check_id="nx-validation",
                    )
                )
                for line in evidence.extract_nx_errors(log_text)[:5]:
                    diagnostics.append(
                        _diagnostic("error", "nx-error-excerpt", line, check_id="nx-validation")
                    )
            elif check["id"] == "coverage-verification":
                detail = verify_messages[-1] if verify_messages else "coverage outputs missing"
                diagnostics.append(
                    _diagnostic(
                        "error",
                        "coverage-verification-failed",
                        f"Mandatory coverage verification failed: {detail}",
                        check_id="coverage-verification",
                    )
                )
            else:
                diagnostics.append(
                    _diagnostic(
                        "error",
                        f"{check['id']}-failed",
                        f"{check['label']} did not succeed (status: {check['status']}).",
                        check_id=check["id"],
                    )
                )
    if not invocation["available"] and invocation.get("unavailableReason"):
        diagnostics.append(
            _diagnostic(
                "warning",
                "nx-evidence-unavailable",
                invocation["unavailableReason"],
                check_id="nx-validation",
            )
        )
    links = _safe_links(
        [
            _link("Workflow run", run["url"], "run"),
            _link("Nx Cloud run", cloud.get("runUrl", ""), "cloud"),
        ]
    )
    report = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "validate",
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": _producer_status(env, checks),
        "checks": checks[:MAX_CHECKS],
        "evidence": {
            "nx": nx_evidence,
            "coverage": coverage_evidence,
        },
        "links": links,
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": "validate",
            "job": "validate",
            "collectedBy": "tools/ci-cli memwell_ci.reports v1",
            "fixture": False,
        },
    }
    return report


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


def _visual_evidence(env: dict[str, str], *, applicable: bool = True) -> dict[str, Any]:
    if not applicable:
        scope_value = _env(env, "VISUAL_SCOPE") or "full"
        if scope_value not in {"affected", "full"}:
            scope_value = "unknown"
        return {
            "status": "not-applicable",
            "scope": scope_value,
            "baseline": {
                "status": "unavailable",
                "reason": "Screenshot capture and comparison run only on pull_request events in ci.yml.",
                "label": "not captured",
                "provenance": None,
            },
            "comparison": {
                "status": "not-run",
                "complete": False,
                "comparable": False,
                "reason": "Screenshot comparison is not applicable to this event.",
                "counts": None,
            },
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
                "comparison": {
                    "status": "not-run",
                    "complete": False,
                    "comparable": False,
                    "reason": "Screenshot comparison is not applicable to this event.",
                    "counts": None,
                },
            },
        }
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
    baseline_label = _s(
        _env(env, "BASELINE_LABEL")
        or (
            (metadata.get("baseline") or {}).get("label")
            if isinstance(metadata, dict) and isinstance(metadata.get("baseline"), dict)
            else ""
        )
        or "unavailable",
        500,
    )
    baseline_run = (
        metadata.get("baseline", {}).get("run")
        if isinstance(metadata, dict)
        and isinstance(metadata.get("baseline"), dict)
        and isinstance(metadata.get("baseline", {}).get("run"), dict)
        else None
    )
    baseline_provenance: dict[str, Any] = {}
    if isinstance(baseline_run, dict):
        baseline_provenance = {
            "runId": baseline_run.get("runId"),
            "runUrl": _s(baseline_run.get("runUrl"), 2000) or None,
            "commit": _s(baseline_run.get("commit"), 40) or None,
            "branch": _s(baseline_run.get("branch"), 200) or None,
            "capturedAt": _s(baseline_run.get("capturedAt"), 64) or None,
            "status": _s(baseline_run.get("status"), 100) or None,
        }
    else:
        env_run_id = _parse_int(_env(env, "BASELINE_RUN_ID"))
        env_commit = _env(env, "BASELINE_COMMIT")
        if env_run_id or env_commit:
            baseline_provenance = {
                "runId": env_run_id if env_run_id > 0 else None,
                "runUrl": _s(_env(env, "BASELINE_RUN_URL"), 2000) or None,
                "commit": _s(env_commit, 40) or None,
                "branch": _s(_env(env, "BASELINE_BRANCH"), 200) or None,
                "capturedAt": _s(_env(env, "BASELINE_CAPTURED_AT"), 64) or None,
                "status": raw_baseline_status,
            }
    if raw_baseline_status == "available":
        provenance_complete = bool(
            baseline_provenance.get("runId")
            and baseline_provenance.get("commit")
            and len(str(baseline_provenance.get("commit"))) == 40
        )
        if not provenance_complete:
            baseline_status = "invalid"
            baseline_reason = (
                "Baseline artifact was reported available but its provenance is missing."
            )
        elif metadata is None:
            baseline_status = "invalid"
            baseline_reason = f"Visual provenance metadata unavailable ({metadata_error})."
        else:
            baseline_status = "valid"
            baseline_reason = raw_baseline_reason or None
    elif raw_baseline_status in {"awaiting-baseline", "unavailable"}:
        baseline_status = raw_baseline_status
        baseline_reason = raw_baseline_reason or "No prior baseline screenshots were available."
    elif raw_baseline_status in {"invalid", "incompatible"}:
        baseline_status = raw_baseline_status
        baseline_reason = raw_baseline_reason or f"Baseline was {raw_baseline_status}."
    else:
        baseline_status = "unknown"
        baseline_reason = raw_baseline_reason or "Baseline selection status was unavailable."
    current_run = (
        metadata.get("current") if isinstance(metadata, dict) and isinstance(metadata.get("current"), dict) else {}
    )
    capture_info = (
        metadata.get("capture") if isinstance(metadata, dict) and isinstance(metadata.get("capture"), dict) else {}
    )
    comparison_info = (
        metadata.get("comparison")
        if isinstance(metadata, dict)
        and isinstance(metadata.get("comparison"), dict)
        else {}
    )
    capture_outcome = _env(env, "CAPTURE_OUTCOME")
    capture_status = str(capture_info.get("status") or "").strip()
    if capture_status not in CAPTURE_STATUSES:
        capture_status = {
            "success": "succeeded",
            "failure": "failed",
            "skipped": "not-run",
            "cancelled": "not-run",
        }.get(capture_outcome, "unknown")
    comparison_outcome = _env(env, "COMPARISON_OUTCOME")
    comparison_status = str(comparison_info.get("status") or "").strip()
    if comparison_status not in COMPARISON_STATUSES:
        comparison_status = {
            "success": "compared",
            "failure": "failed",
            "skipped": "not-run",
            "cancelled": "not-run",
        }.get(comparison_outcome, "unknown")
    comparison_complete = bool(comparison_info.get("complete"))
    comparable = (
        baseline_status == "valid"
        and comparison_status == "compared"
        and comparison_complete
        and results is not None
        and isinstance(results.get("summary"), dict)
    )
    counts: dict[str, int] | None = None
    comparison_reason: str | None = None
    if comparable and results is not None:
        summary = results.get("summary") if isinstance(results.get("summary"), dict) else {}
        cleaned: dict[str, int] = {}
        valid_counts = True
        for key in ("changed", "new", "removed", "unchanged"):
            value = summary.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                cleaned[key] = value
            else:
                valid_counts = False
                break
        if valid_counts:
            counts = cleaned
        else:
            comparable = False
            comparison_reason = "Visual comparison summary was malformed."
            comparison_status = "invalid"
    else:
        if baseline_status != "valid":
            comparison_reason = f"Baseline is {baseline_status}; no comparable diff counts are reported."
        elif comparison_status != "compared":
            comparison_reason = f"Visual comparison status is {comparison_status}."
        elif not comparison_complete:
            comparison_reason = "Visual comparison provenance is incomplete."
        elif results is None:
            comparison_reason = f"Visual comparison results unavailable ({results_error})."
            comparison_status = "unavailable"
    scope_value = _env(env, "VISUAL_SCOPE") or str(capture_info.get("scope") or "")
    if scope_value not in {"affected", "full"}:
        scope_value = "unknown"
    provenance = {
        "current": {
            "runId": current_run.get("runId") if current_run else _parse_int(_env(env, "RUN_ID")) or None,
            "runUrl": _s(current_run.get("runUrl"), 2000) or _s(_env(env, "RUN_URL"), 2000) or None,
            "commit": _s(current_run.get("commit"), 40) or _s(_env(env, "CANDIDATE_SHA"), 40) or None,
            "branch": _s(current_run.get("branch"), 200) or _s(_env(env, "CANDIDATE_REF"), 200) or None,
            "pullRequest": current_run.get("pullRequest")
            if current_run.get("pullRequest") is not None
            else (_parse_int(_env(env, "PR_NUMBER")) or None),
            "capturedAt": _s(current_run.get("capturedAt"), 64) or _s(_env(env, "CAPTURED_AT"), 64) or None,
            "status": capture_status,
            "scope": scope_value,
        },
        "capture": {"status": capture_status, "scope": scope_value},
        "comparison": {
            "status": comparison_status,
            "complete": comparison_complete,
            "comparable": comparable,
            "reason": comparison_reason,
            "counts": counts,
        },
    }
    return {
        "status": (
            "compared"
            if comparable
            else comparison_status
            if comparison_status not in {"unknown"}
            else "unavailable"
        ),
        "scope": scope_value,
        "baseline": {
            "status": baseline_status,
            "reason": _s(baseline_reason, 500) if baseline_reason else None,
            "label": baseline_label,
            "provenance": baseline_provenance or None,
        },
        "comparison": provenance["comparison"],
        "capture": provenance["capture"],
        "counts": counts,
        "provenance": provenance,
    }


def build_e2e_report(producer: str, env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env, now=now)
    scope = _scope_from_env(env)
    platform = "angular" if producer == "web-e2e" else "dotnet"
    glob_pattern = (
        "dist/.playwright/apps/*/junit.xml"
        if producer == "web-e2e"
        else "dist/.playwright/bffs/*/junit.xml"
    )
    test_files = [Path(item) for item in sorted(glob.glob(glob_pattern))]
    junit = evidence.parse_junit(test_files)
    outcome_key = "CAPTURE_OUTCOME" if producer == "web-e2e" else "E2E_OUTCOME"
    outcome = _env(env, outcome_key)
    report_url = _env(env, "TEST_REPORT_URL")
    test_status = junit.get("status", "unknown")
    reason = junit.get("reason")
    if outcome in {"skipped", "cancelled"}:
        test_status = "not-run"
        reason = f"E2E step outcome was {outcome}."
    elif outcome == "failure" and test_status not in {"failed"}:
        test_status = "failed" if junit.get("status") in {"passed", "failed"} else "unavailable"
        reason = reason or "E2E step failed before publishing complete test results."
    elif test_status == "unavailable" and outcome == "success":
        test_status = "not-collected"
        reason = "No JUnit XML reports were produced for this scope (no tests selected or reporter produced no file)."
    elif test_status == "passed" and outcome not in {"success"}:
        test_status = "unknown"
        reason = "Test results exist but the E2E step outcome was not success."
    test_record: dict[str, Any] = {
        "id": producer,
        "label": "Web E2E tests" if producer == "web-e2e" else "BFF E2E tests",
        "platform": platform,
        "status": test_status,
        "total": junit.get("tests"),
        "passed": junit.get("passed"),
        "failed": junit.get("failed"),
        "skipped": junit.get("skipped"),
        "durationSeconds": junit.get("durationSeconds"),
        "suites": junit.get("suites"),
        "source": "junit-xml",
        "reason": _s(reason, 500) if reason else None,
    }
    link = _link("Test report", report_url, "report")
    if link:
        test_record["reportUrl"] = link["url"]
    checks: list[dict[str, Any]] = []
    capture = _env_check(env, "e2e-tests", "Playwright E2E tests", outcome_key, required=True)
    if capture is not None:
        checks.append(capture)
    links: list[dict[str, str] | None] = [
        _link("Workflow run", run["url"], "run"),
        link,
    ]
    evidence_sections: dict[str, Any] = {"tests": [test_record]}
    if producer == "web-e2e":
        visual = _visual_evidence(
            env, applicable=_env(env, "VISUAL_APPLICABLE", "true").lower() != "false"
        )
        evidence_sections["visual"] = visual
        for check_id, label, env_name, required in [
            ("visual-baseline", "Screenshot baseline selection", "BASELINE_OUTCOME", False),
            ("visual-comparison", "Screenshot comparison", "COMPARISON_OUTCOME", True),
            ("visual-provenance", "Screenshot report provenance", "PROVENANCE_OUTCOME", True),
            ("visual-artifact", "Screenshot diff artifact", "VISUAL_ARTIFACT_OUTCOME", False),
            ("test-publisher", "Published E2E test results", "TEST_PUBLISH_OUTCOME", False),
        ]:
            item = _env_check(env, check_id, label, env_name, required=required)
            if item is not None:
                if visual["status"] == "not-applicable":
                    item["status"] = "not-applicable"
                    item["reason"] = "Screenshot capture/comparison runs only on pull_request events in ci.yml."
                elif check_id == "visual-baseline":
                    if visual["baseline"]["status"] in {"valid", "available"}:
                        item["status"] = "success"
                    elif visual["baseline"]["status"] in {"awaiting-baseline", "unavailable", "incompatible"}:
                        item["status"] = "not-applicable"
                    else:
                        item["status"] = "unknown" if visual["baseline"]["status"] == "unknown" else "unavailable"
                    item["reason"] = visual["baseline"]["reason"]
                checks.append(item)
        links.extend(
            [
                _link("Screenshot diff artifact", _env(env, "VISUAL_ARTIFACT_URL"), "artifact"),
                _link("Screenshot artifact", _env(env, "SCREENSHOTS_ARTIFACT_URL"), "artifact"),
                _link("Playwright report artifact", _env(env, "PLAYWRIGHT_REPORT_URL"), "artifact"),
                _link("Screenshot gallery", _env(env, "GALLERY_URL"), "pages"),
            ]
        )
    else:
        publisher = _env_check(
            env, "test-publisher", "Published E2E test results", "TEST_PUBLISH_OUTCOME", required=False
        )
        if publisher is not None:
            checks.append(publisher)
        links.extend(
            [
                _link("Playwright report artifact", _env(env, "PLAYWRIGHT_REPORT_URL"), "artifact"),
                _link("Playwright test output artifact", _env(env, "PLAYWRIGHT_OUTPUT_URL"), "artifact"),
            ]
        )
    diagnostics: list[dict[str, Any]] = []
    if test_record["status"] in {"failed", "invalid"}:
        diagnostics.append(
            _diagnostic(
                "error",
                "e2e-tests-not-passed",
                f"{test_record['label']} did not produce a passing, non-empty test result ({test_record['status']}).",
                check_id="e2e-tests",
                url=report_url or None,
            )
        )
    elif test_record["status"] in {"empty", "unavailable", "not-collected"}:
        diagnostics.append(
            _diagnostic(
                "warning",
                "e2e-tests-no-valid-report",
                f"{test_record['label']} has no valid test count ({test_record['status']}): {test_record.get('reason') or 'no report'}",
                check_id="e2e-tests",
                url=report_url or None,
            )
        )
    if producer == "web-e2e" and visual["comparison"]["comparable"] is False:
        # Missing baseline is expected informational behavior, not a failure.
        if visual["baseline"]["status"] not in {"valid", "awaiting-baseline"}:
            diagnostics.append(
                _diagnostic(
                    "warning",
                    "visual-baseline-not-comparable",
                    str(visual["comparison"].get("reason") or "Visual baseline was not comparable."),
                    check_id="visual-comparison",
                )
            )
    report = {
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
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": producer,
            "job": producer,
            "collectedBy": "tools/ci-cli memwell_ci.reports v1",
            "fixture": False,
        },
    }
    return report


def build_sonar_report(env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env, now=now)
    scope = _scope_from_env(env)
    report_path = Path(_env(env, "SONAR_REPORT_PATH", ".sonarqube/sonar-verify.json"))
    payload, error = _load_json_object(report_path)
    if payload is not None and payload.get("schemaVersion") != 1:
        payload, error = None, "unsupported-schema"
    checks: list[dict[str, Any]] = []
    for check_id, label, env_name in [
        ("sonar-begin", "SonarCloud scanner begin", "SONAR_BEGIN_OUTCOME"),
        ("sonar-build", ".NET build for SonarCloud", "SONAR_BUILD_OUTCOME"),
        ("sonar-end", "SonarCloud scanner end", "SONAR_END_OUTCOME"),
        ("sonar-gate", "Exact SonarCloud quality gate verification", "SONAR_VERIFY_OUTCOME"),
    ]:
        item = _env_check(env, check_id, label, env_name, required=True)
        if item is not None:
            checks.append(item)
    if payload is None:
        sonar_status = "unavailable"
        sonar_reason = f"Sonar verification report unavailable ({error or 'unknown'})."
        sonar_evidence: dict[str, Any] = {
            "status": sonar_status,
            "reason": sonar_reason,
            "gateStatus": "unknown",
            "analysisId": None,
            "projectKey": None,
            "conditions": [],
        }
    else:
        raw_status = str(payload.get("status") or "unknown")
        sonar_status = "success" if raw_status == "success" and payload.get("gateStatus") == "OK" else "failure"
        if str(payload.get("gateStatus") or "") in {"", "unknown"} and raw_status != "success":
            sonar_status = "failure"
        conditions = payload.get("conditions")
        if not isinstance(conditions, list):
            conditions = []
        cleaned_conditions: list[dict[str, Any]] = []
        for condition in conditions[:20]:
            if isinstance(condition, dict):
                cleaned_conditions.append(
                    {
                        "metric": _s(condition.get("metric"), 120),
                        "actualValue": _s(condition.get("actualValue"), 120),
                        "comparator": _s(condition.get("comparator"), 40),
                        "errorThreshold": _s(condition.get("errorThreshold"), 120),
                        "status": _s(condition.get("status"), 40),
                    }
                )
        sonar_evidence = {
            "status": sonar_status,
            "reason": _s(payload.get("error"), 1000) if payload.get("error") else None,
            "projectKey": _s(payload.get("projectKey"), 200) or None,
            "ceTaskId": _s(payload.get("ceTaskId"), 200) or None,
            "analysisId": _s(payload.get("analysisId"), 200) or None,
            "gateStatus": _s(payload.get("gateStatus"), 50) or "unknown",
            "conditions": cleaned_conditions,
        }
        for check in checks:
            if check["id"] == "sonar-gate" and sonar_status != "success":
                check["status"] = "failure" if check["status"] == "success" else check["status"]
                check["reason"] = sonar_evidence["reason"] or f"Quality gate status: {sonar_evidence['gateStatus']}"
    project_key = sonar_evidence.get("projectKey")
    analysis_id = sonar_evidence.get("analysisId")
    sonar_url = ""
    if project_key:
        sonar_url = f"https://sonarcloud.io/dashboard?id={urllib.parse.quote(project_key)}"
        if analysis_id:
            sonar_url += f"&analysisId={urllib.parse.quote(str(analysis_id))}"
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
        if check["required"] and check["status"] in {"failure", "cancelled", "unknown"} and check["id"] != "sonar-gate":
            diagnostics.append(
                _diagnostic(
                    "error",
                    f"{check['id']}-not-passed",
                    f"{check['label']} did not succeed (status: {check['status']}).",
                    check_id=check["id"],
                )
            )
    report = {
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
                _link("Workflow run", run["url"], "run"),
                _link("SonarCloud dashboard", sonar_url, "check"),
            ]
        ),
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": "sonar",
            "job": "sonar",
            "collectedBy": "tools/ci-cli memwell_ci.reports v1",
            "fixture": False,
        },
    }
    return report


def build_ci_image_report(env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env, now=now)
    scope = _scope_from_env(env)
    mode = _env(env, "IMAGE_MODE") or "unknown"
    if mode not in {"build", "skip"}:
        mode = "unknown"
    matched = [
        item.strip() for item in _env(env, "IMAGE_MATCHED").split(",") if item.strip()
    ][:50]
    candidate_ref = _s(_env(env, "IMAGE_CANDIDATE_REF"), 500)
    image_id = _s(_env(env, "IMAGE_ID"), 200)
    checks: list[dict[str, Any]] = []
    if mode == "skip":
        noop_status = _env(env, "IMAGE_NOOP_OUTCOME")
        if noop_status == "failure":
            check_status = "failure"
        elif noop_status in {"success", "skipped"}:
            check_status = "not-applicable"
        else:
            check_status = "unknown"
        checks.append(
            {
                "id": "ci-image",
                "label": "CI image validation",
                "required": True,
                "status": check_status,
                "durationSeconds": None,
                "reason": _s(_env(env, "IMAGE_REASON") or "image validation no-op", 500),
            }
        )
        image_status = check_status
        verification_status = image_status
    else:
        for check_id, label, env_name in [
            ("ci-image-build", "Build candidate workspace image", "IMAGE_BUILD_OUTCOME"),
            ("ci-image-smoke", "Smoke-test candidate workspace image", "IMAGE_SMOKE_OUTCOME"),
        ]:
            item = _env_check(env, check_id, label, env_name, required=True)
            if item is not None:
                checks.append(item)
        statuses = [item["status"] for item in checks]
        if mode == "skip":
            image_status = "not-applicable"
        elif statuses and all(item == "success" for item in statuses):
            image_status = "success"
        elif any(item in {"failure", "cancelled"} for item in statuses):
            image_status = "failure"
        else:
            image_status = "unknown"
        verification_status = image_status
    image_evidence: dict[str, Any] = {
        "status": image_status,
        "verificationStatus": verification_status,
        "mode": mode,
        "reason": _s(_env(env, "IMAGE_REASON"), 300) or None,
        "scope": {
            "mode": _env(env, "IMAGE_SCOPE_MODE") or "unknown",
            "base": _s(_env(env, "IMAGE_SCOPE_BASE"), 40),
            "head": _s(_env(env, "IMAGE_SCOPE_HEAD"), 40),
        },
        "matchedInputs": matched,
        "candidateRef": candidate_ref or None,
        "imageId": image_id or None,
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
    report = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": PRODUCER_KIND,
        "producer": "ci-image",
        "generatedAt": now,
        "run": run,
        "scope": scope,
        "status": _producer_status(env, checks),
        "checks": checks[:MAX_CHECKS],
        "evidence": {"image": image_evidence},
        "links": _safe_links([_link("Workflow run", run["url"], "run")]),
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": "ci-image",
            "job": "ci-image",
            "collectedBy": "tools/ci-cli memwell_ci.reports v1",
            "fixture": False,
        },
    }
    return report


def build_required_report(env: dict[str, str]) -> dict[str, Any]:
    now = utc_now()
    run = _run_context(env, now=now)
    scope = _scope_from_env(env)
    dependency_env = {
        "validate": "VALIDATE_RESULT",
        "web-e2e": "WEB_E2E_RESULT",
        "bff-e2e": "BFF_E2E_RESULT",
        "sonar": "SONAR_RESULT",
        "ci-image": "CI_IMAGE_RESULT",
    }
    fork_pr = _env(env, "FORK_PR").lower() == "true"
    results: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    failed_jobs: list[str] = []
    for job, env_name in dependency_env.items():
        raw = _env(env, env_name) or "missing"
        status = _result_status(raw)
        if raw == "missing":
            status = "unknown"
        reason = None
        if job == "sonar" and raw == "skipped" and fork_pr:
            reason = (
                "SonarCloud is unavailable for fork pull requests (OIDC is not granted); "
                "owner-approved exact-candidate verification is required."
            )
        results.append(
            {
                "job": job,
                "result": _s(raw, 50),
                "required": True,
                "status": status,
                "reason": reason,
            }
        )
        checks.append(
            {
                "id": f"gate-{job}",
                "label": PRODUCER_LABELS[job],
                "required": True,
                "status": "success" if raw == "success" else (
                    "failure" if status == "failure" else
                    "cancelled" if status == "cancelled" else
                    "skipped" if status == "skipped" else
                    "blocked" if raw == "skipped" else
                    "unknown"
                ),
                "durationSeconds": None,
                "reason": reason,
            }
        )
        if raw != "success":
            failed_jobs.append(job)
    gate_status = "success" if not failed_jobs else "failure"
    checks.append(
        {
            "id": "required-gate",
            "label": "Required aggregate gate",
            "required": True,
            "status": gate_status,
            "durationSeconds": None,
            "reason": None
            if gate_status == "success"
            else f"Required dependencies did not succeed: {', '.join(failed_jobs)}",
        }
    )
    diagnostics: list[dict[str, Any]] = []
    for item in results:
        if item["result"] == "success":
            continue
        message = (
            item["reason"]
            or f"Required job '{item['job']}' did not succeed (result: {item['result']})."
        )
        diagnostics.append(
            _diagnostic(
                "error",
                "required-job-not-succeeded",
                message,
                check_id=f"gate-{item['job']}",
            )
        )
    report = {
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
                "forkPr": fork_pr,
                "results": results,
                "failedJobs": failed_jobs,
            }
        },
        "links": _safe_links([_link("Workflow run", run["url"], "run")]),
        "diagnostics": _dedupe_diagnostics(diagnostics),
        "provenance": {
            "producer": "required",
            "job": "required",
            "collectedBy": "tools/ci-cli memwell_ci.reports v1",
            "fixture": False,
        },
    }
    return report


def collect_report(producer: str, report_dir: Path, env: dict[str, str]) -> dict[str, Any]:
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


def _validate_run_and_scope(report: dict[str, Any], errors: list[str], *, require_scope: bool) -> None:
    run = report.get("run")
    if not isinstance(run, dict):
        errors.append("run must be an object")
        return
    for key in ("repository", "workflow"):
        value = run.get(key)
        if not isinstance(value, str) or not value or len(value) > 500:
            errors.append(f"run.{key} must be a non-empty string")
    if not isinstance(run.get("runId"), int) or isinstance(run.get("runId"), bool) or run["runId"] <= 0:
        errors.append("run.runId must be a positive integer")
    if (
        not isinstance(run.get("runAttempt"), int)
        or isinstance(run.get("runAttempt"), bool)
        or run["runAttempt"] < 1
    ):
        errors.append("run.runAttempt must be a positive integer")
    if run.get("event") not in EVENTS:
        errors.append("run.event is not a supported event")
    if not isinstance(run.get("url"), str) or not _valid_url(run.get("url", "")):
        errors.append("run.url must be an http(s) URL")
    candidate = run.get("candidate")
    if not isinstance(candidate, dict):
        errors.append("run.candidate must be an object")
    else:
        if not isinstance(candidate.get("sha"), str) or not SHA_RE.match(candidate["sha"]):
            errors.append("run.candidate.sha must be a 40-character lowercase commit SHA")
        for key in ("ref", "baseRef"):
            value = candidate.get(key, "")
            if not isinstance(value, str):
                errors.append(f"run.candidate.{key} must be a string")
        base_sha = candidate.get("baseSha", "")
        if not isinstance(base_sha, str) or (base_sha and not SHA_RE.match(base_sha)):
            errors.append("run.candidate.baseSha must be empty or a 40-character SHA")
        pr = candidate.get("pullRequest")
        if pr is not None and (not isinstance(pr, int) or isinstance(pr, bool) or pr <= 0):
            errors.append("run.candidate.pullRequest must be null or a positive integer")
    scope = report.get("scope")
    if scope is None:
        if require_scope:
            errors.append("scope must be present for this producer")
    elif not isinstance(scope, dict):
        errors.append("scope must be an object")
    else:
        if scope.get("mode") not in {"affected", "full", "unknown"}:
            errors.append("scope.mode must be affected/full/unknown")
        if scope.get("validationMode") not in {"affected", "full", "unknown"}:
            errors.append("scope.validationMode must be affected/full/unknown")
        for key in ("base", "head", "incrementalBase", "cumulativeBase"):
            value = scope.get(key, "")
            if not isinstance(value, str):
                errors.append(f"scope.{key} must be a string")
            elif len(value) > 100:
                errors.append(f"scope.{key} is too long")
        for key in ("reason", "validationReason"):
            value = scope.get(key, "")
            if not isinstance(value, str) or len(value) > 500:
                errors.append(f"scope.{key} must be a bounded string")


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
        if task.get("status") not in TASK_STATUSES:
            errors.append(f"{context}.tasks[{index}].status is invalid")
        if task.get("cache") not in CACHE_STATES:
            errors.append(f"{context}.tasks[{index}].cache is invalid")
        if not isinstance(task.get("id"), str) or not task["id"]:
            errors.append(f"{context}.tasks[{index}].id is required")
        duration = task.get("durationSeconds")
        if duration is not None and (not _is_number(duration) or duration < 0):
            errors.append(f"{context}.tasks[{index}].durationSeconds is invalid")


def _validate_nx(nx: Any, errors: list[str]) -> None:
    if not isinstance(nx, dict):
        errors.append("evidence.nx must be an object")
        return
    if nx.get("executionMode") not in EXECUTION_MODES:
        errors.append("evidence.nx.executionMode is invalid")
    cloud = nx.get("cloud")
    if not isinstance(cloud, dict) or cloud.get("state") not in CLOUD_STATES:
        errors.append("evidence.nx.cloud.state is invalid")
    invocations = nx.get("invocations")
    if not isinstance(invocations, list) or len(invocations) > MAX_INVOCATIONS:
        errors.append("evidence.nx.invocations must be a bounded list")
    else:
        for index, invocation in enumerate(invocations):
            if not isinstance(invocation, dict):
                errors.append(f"evidence.nx.invocations[{index}] must be an object")
                continue
            if not isinstance(invocation.get("id"), str) or not invocation["id"]:
                errors.append(f"evidence.nx.invocations[{index}].id is required")
            _validate_tasks(invocation.get("tasks"), errors, f"evidence.nx.invocations[{index}]")
            if not isinstance(invocation.get("summary"), dict):
                errors.append(f"evidence.nx.invocations[{index}].summary must be an object")
    aggregate = nx.get("aggregate")
    if not isinstance(aggregate, dict):
        errors.append("evidence.nx.aggregate must be an object")
    resource = nx.get("resourceUsage")
    if not isinstance(resource, dict) or not isinstance(resource.get("status"), str):
        errors.append("evidence.nx.resourceUsage must be an object with a status")
    elif resource["status"] in {"available"}:
        for key in ("averageCpuCores", "peakCpuCores", "averageMemoryMiB", "peakMemoryMiB"):
            if not _is_number(resource.get(key)):
                errors.append(f"evidence.nx.resourceUsage.{key} must be numeric when available")
        if not isinstance(resource.get("samples"), int) or resource["samples"] <= 0:
            errors.append("evidence.nx.resourceUsage.samples must be positive when available")


def _validate_tests(tests: Any, errors: list[str]) -> None:
    if not isinstance(tests, list) or len(tests) > MAX_TESTS:
        errors.append("evidence.tests must be a bounded list")
        return
    for index, item in enumerate(tests):
        if not isinstance(item, dict):
            errors.append(f"evidence.tests[{index}] must be an object")
            break
        if item.get("status") not in TEST_STATUSES:
            errors.append(f"evidence.tests[{index}].status is invalid")
        if not isinstance(item.get("id"), str) or not item["id"]:
            errors.append(f"evidence.tests[{index}].id is required")
        for key in ("total", "passed", "failed", "skipped"):
            value = item.get(key)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
                errors.append(f"evidence.tests[{index}].{key} must be a non-negative integer or null")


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
        if group.get("status") not in COVERAGE_GROUP_STATUSES:
            errors.append(f"evidence.coverage.groups[{index}].status is invalid")
        if not isinstance(group.get("id"), str) or not group["id"]:
            errors.append(f"evidence.coverage.groups[{index}].id is required")
        totals = group.get("totals")
        if totals is not None and not isinstance(totals, dict):
            errors.append(f"evidence.coverage.groups[{index}].totals must be an object or null")


def _validate_visual(visual: Any, errors: list[str]) -> None:
    if not isinstance(visual, dict):
        errors.append("evidence.visual must be an object")
        return
    baseline = visual.get("baseline")
    if not isinstance(baseline, dict) or baseline.get("status") not in BASELINE_STATUSES:
        errors.append("evidence.visual.baseline.status is invalid")
    comparison = visual.get("comparison")
    if not isinstance(comparison, dict) or comparison.get("status") not in COMPARISON_STATUSES:
        errors.append("evidence.visual.comparison.status is invalid")
    elif not isinstance(comparison.get("comparable"), bool):
        errors.append("evidence.visual.comparison.comparable must be boolean")
    capture = visual.get("capture")
    if not isinstance(capture, dict) or capture.get("status") not in CAPTURE_STATUSES:
        errors.append("evidence.visual.capture.status is invalid")
    counts = visual.get("counts")
    if counts is not None and not isinstance(counts, dict):
        errors.append("evidence.visual.counts must be an object or null")
    if isinstance(counts, dict):
        for key in ("changed", "new", "removed", "unchanged"):
            value = counts.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                errors.append(f"evidence.visual.counts.{key} must be a non-negative integer")
    comparison_obj = visual.get("comparison") if isinstance(visual.get("comparison"), dict) else {}
    if comparison_obj.get("comparable") is False and counts is not None:
        errors.append("evidence.visual.counts must be null when comparison is not comparable")


def _validate_sonar(sonar: Any, errors: list[str]) -> None:
    if not isinstance(sonar, dict):
        errors.append("evidence.sonar must be an object")
        return
    if not isinstance(sonar.get("status"), str):
        errors.append("evidence.sonar.status is required")
    if not isinstance(sonar.get("conditions", []), list):
        errors.append("evidence.sonar.conditions must be a list")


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


def _validate_gate(gate: Any, errors: list[str]) -> None:
    if not isinstance(gate, dict):
        errors.append("evidence.gate must be an object")
        return
    if gate.get("status") not in {"success", "failure", "unknown"}:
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
        if not isinstance(item.get("job"), str) or not item["job"]:
            errors.append(f"evidence.gate.results[{index}].job is required")
        if not isinstance(item.get("status"), str):
            errors.append(f"evidence.gate.results[{index}].status is required")


def validate_producer_report(report: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(report, dict):
        return ["report must be a JSON object"]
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
    _validate_run_and_scope(report, errors, require_scope=producer == "validate")
    if report.get("status") not in GLOBAL_STATUSES:
        errors.append("status is not in the report status vocabulary")
    checks = report.get("checks")
    if not isinstance(checks, list) or len(checks) > MAX_CHECKS:
        errors.append("checks must be a bounded list")
    else:
        for index, item in enumerate(checks):
            if not isinstance(item, dict):
                errors.append(f"checks[{index}] must be an object")
                break
            if not isinstance(item.get("id"), str) or not item["id"]:
                errors.append(f"checks[{index}].id is required")
            if not isinstance(item.get("label"), str) or not item["label"]:
                errors.append(f"checks[{index}].label is required")
            if not isinstance(item.get("required"), bool):
                errors.append(f"checks[{index}].required must be boolean")
            if item.get("status") not in CHECK_STATUSES:
                errors.append(f"checks[{index}].status is invalid")
            duration = item.get("durationSeconds")
            if duration is not None and (not _is_number(duration) or duration < 0):
                errors.append(f"checks[{index}].durationSeconds is invalid")
    sections = report.get("evidence")
    if not isinstance(sections, dict):
        errors.append("evidence must be an object")
    else:
        allowed = {"nx", "coverage", "tests", "visual", "sonar", "image", "gate"}
        unknown = set(sections) - allowed
        if unknown:
            errors.append(f"evidence has unknown section(s): {', '.join(sorted(unknown))}")
        if "nx" in sections:
            _validate_nx(sections["nx"], errors)
        if "coverage" in sections:
            _validate_coverage(sections["coverage"], errors)
        if "tests" in sections:
            _validate_tests(sections["tests"], errors)
        if "visual" in sections:
            _validate_visual(sections["visual"], errors)
        if "sonar" in sections:
            _validate_sonar(sections["sonar"], errors)
        if "image" in sections:
            _validate_image(sections["image"], errors)
        if "gate" in sections:
            _validate_gate(sections["gate"], errors)
        permitted = {
            "validate": {"nx", "coverage", "tests"},
            "web-e2e": {"tests", "visual"},
            "bff-e2e": {"tests"},
            "sonar": {"sonar"},
            "ci-image": {"image"},
            "required": {"gate"},
        }
        if producer in permitted:
            unexpected = set(sections) - permitted[producer]
            if unexpected:
                errors.append(
                    f"evidence section(s) {', '.join(sorted(unexpected))} are not owned by {producer}"
                )
    _validate_links(report.get("links"), errors)
    _validate_diagnostics(report.get("diagnostics"), errors)
    provenance = report.get("provenance")
    if not isinstance(provenance, dict):
        errors.append("provenance must be an object")
    elif provenance.get("producer") != producer:
        errors.append("provenance.producer must match producer")
    return errors


def _validate_links(links: Any, errors: list[str]) -> None:
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        errors.append("links must be a bounded list")
        return
    for index, item in enumerate(links):
        if not isinstance(item, dict):
            errors.append(f"links[{index}] must be an object")
            break
        if not isinstance(item.get("label"), str) or not item["label"] or len(item["label"]) > 300:
            errors.append(f"links[{index}].label is invalid")
        if not isinstance(item.get("url"), str) or not _valid_url(item["url"]):
            errors.append(f"links[{index}].url must be an http(s) URL")
        if item.get("kind") not in LINK_KINDS:
            errors.append(f"links[{index}].kind is invalid")


def _validate_diagnostics(diagnostics: Any, errors: list[str]) -> None:
    if not isinstance(diagnostics, list) or len(diagnostics) > MAX_DIAGNOSTICS:
        errors.append("diagnostics must be a bounded list")
        return
    for index, item in enumerate(diagnostics):
        if not isinstance(item, dict):
            errors.append(f"diagnostics[{index}] must be an object")
            break
        if item.get("severity") not in SEVERITIES:
            errors.append(f"diagnostics[{index}].severity is invalid")
        if not isinstance(item.get("code"), str) or not item["code"] or len(item["code"]) > 120:
            errors.append(f"diagnostics[{index}].code is invalid")
        if not isinstance(item.get("message"), str) or not item["message"] or len(item["message"]) > 2000:
            errors.append(f"diagnostics[{index}].message is invalid")
        url = item.get("url")
        if url is not None and (not isinstance(url, str) or not _valid_url(url)):
            errors.append(f"diagnostics[{index}].url must be an http(s) URL")


def validate_workflow_report(report: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(report, dict):
        return ["workflow report must be a JSON object"]
    if report.get("schemaVersion") != SCHEMA_VERSION:
        errors.append("workflow report schemaVersion must be 1")
    if report.get("kind") != WORKFLOW_KIND:
        errors.append(f"workflow report kind must be {WORKFLOW_KIND!r}")
    if report.get("status") not in GLOBAL_STATUSES:
        errors.append("workflow report status is invalid")
    if report.get("reportingStatus") not in {"complete", "partial", "invalid"}:
        errors.append("workflow report reportingStatus is invalid")
    _validate_run_and_scope(report, errors, require_scope=False)
    sections = report.get("evidence")
    if not isinstance(sections, dict):
        errors.append("workflow report evidence must be an object")
    else:
        allowed = {"nx", "coverage", "tests", "visual", "sonar", "image", "gate"}
        unknown = set(sections) - allowed
        if unknown:
            errors.append(f"workflow report evidence has unknown sections: {sorted(unknown)}")
        if isinstance(sections.get("nx"), dict):
            _validate_nx(sections["nx"], errors)
        if isinstance(sections.get("coverage"), dict):
            _validate_coverage(sections["coverage"], errors)
        if isinstance(sections.get("tests"), list):
            _validate_tests(sections["tests"], errors)
        if isinstance(sections.get("visual"), dict):
            _validate_visual(sections["visual"], errors)
        if isinstance(sections.get("sonar"), dict):
            _validate_sonar(sections["sonar"], errors)
        if isinstance(sections.get("image"), dict):
            _validate_image(sections["image"], errors)
        if isinstance(sections.get("gate"), dict):
            _validate_gate(sections["gate"], errors)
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


def _fetch_github_run_timings(
    repository: str, run_id: int, run_attempt: int
) -> dict[str, Any]:
    token = os.environ.get("GITHUB_TOKEN", "")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    if not token:
        return {
            "status": "unavailable",
            "reason": "GITHUB_TOKEN/actions-read is not available to collect GitHub job timings.",
            "source": "github-actions-api",
        }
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
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError) as error:
        return {
            "status": "unavailable",
            "reason": f"GitHub run jobs API unavailable ({sanitize_text(str(error), 300)}).",
            "source": "github-actions-api",
        }
    jobs_source = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs_source, list):
        return {
            "status": "unavailable",
            "reason": "GitHub run jobs API returned an unexpected payload.",
            "source": "github-actions-api",
        }
    now = dt.datetime.now(dt.timezone.utc)
    jobs: list[dict[str, Any]] = []
    earliest: dt.datetime | None = None
    latest: dt.datetime | None = None
    completed_seconds = 0.0
    for item in jobs_source:
        if not isinstance(item, dict):
            continue
        started = evidence._parse_iso(item.get("started_at"))
        completed = evidence._parse_iso(item.get("completed_at"))
        duration = (
            round((completed - started).total_seconds(), 3)
            if started is not None and completed is not None and completed >= started
            else None
        )
        if started is not None:
            earliest = started if earliest is None else min(earliest, started)
        end_marker = completed or started
        if end_marker is not None:
            latest = end_marker if latest is None else max(latest, end_marker)
        if duration is not None:
            completed_seconds += duration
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
        jobs.append(record)
    elapsed = None
    if earliest is not None:
        elapsed = round((max(now, latest or earliest) - earliest).total_seconds(), 3)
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
    valid_reports: list[tuple[str, Path, dict[str, Any]]] = []
    invalid_reports: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    by_producer: dict[str, tuple[str, Path, dict[str, Any]]] = {}
    for stem, path in report_paths:
        payload, error = _load_json_object(path)
        if error or payload is None:
            invalid_reports.append(
                {
                    "producer": stem,
                    "source": path.name,
                    "errors": [f"unreadable JSON report ({error})"],
                }
            )
            diagnostics.append(
                _diagnostic(
                    "error",
                    "invalid-report",
                    f"Producer report '{path.name}' could not be read ({error}).",
                )
            )
            continue
        producer = str(payload.get("producer") or stem)
        errors = validate_producer_report(payload)
        if errors:
            invalid_reports.append(
                {"producer": producer, "source": path.name, "errors": errors[:10]}
            )
            diagnostics.append(
                _diagnostic(
                    "error",
                    "invalid-report",
                    f"Producer report '{producer}' failed contract validation: {errors[0]}",
                )
            )
            continue
        if producer in by_producer:
            invalid_reports.append(
                {
                    "producer": producer,
                    "source": path.name,
                    "errors": [f"duplicate report for producer {producer}"],
                }
            )
            diagnostics.append(
                _diagnostic(
                    "error",
                    "duplicate-report",
                    f"Duplicate report for producer '{producer}' was ignored ({path.name}).",
                )
            )
            continue
        by_producer[producer] = (stem, path, payload)
    valid_reports = list(by_producer.values())

    # Determine the expected candidate/run identity.
    repository = expected_repository
    run_id = expected_run_id
    run_attempt = expected_run_attempt
    candidate_sha = expected_candidate_sha
    anchor: dict[str, Any] | None = None
    if "required" in by_producer:
        anchor = by_producer["required"][2]
    elif valid_reports:
        anchor = valid_reports[0][2]
    if anchor is not None:
        anchor_identity = _identity(anchor)
        repository = repository or anchor_identity[0]
        run_id = run_id or anchor_identity[1]
        run_attempt = run_attempt or anchor_identity[2]
        candidate_sha = candidate_sha or anchor_identity[3]
    accepted: dict[str, tuple[str, Path, dict[str, Any]]] = {}
    for producer in PRODUCERS:
        if producer not in by_producer:
            continue
        stem, path, payload = by_producer[producer]
        identity = _identity(payload)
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
        if reasons:
            invalid_reports.append(
                {"producer": producer, "source": path.name, "errors": reasons}
            )
            diagnostics.append(
                _diagnostic(
                    "error",
                    "stale-or-mismatched-report",
                    f"Producer report '{producer}' was rejected: {'; '.join(reasons)}.",
                )
            )
            continue
        accepted[producer] = (stem, path, payload)

    missing = [producer for producer in PRODUCERS if producer not in accepted]
    for producer in missing:
        diagnostics.append(
            _diagnostic(
                "error",
                "missing-report",
                f"Producer report '{producer}' is missing or invalid for the current candidate/run.",
            )
        )
    present_valid = [producer for producer in PRODUCERS if producer in accepted]
    reporting_status = (
        "complete"
        if not missing and not invalid_reports
        else "partial"
        if present_valid
        else "invalid"
    )
    run_source = (
        accepted["required"][2].get("run")
        if "required" in accepted
        else accepted[present_valid[0]][2].get("run")
        if present_valid
        else None
    )
    if not isinstance(run_source, dict):
        run_source = fallback_run or {
            "repository": repository or "unknown/unknown",
            "workflow": "ci",
            "runId": run_id or 1,
            "runAttempt": run_attempt or 1,
            "event": "unknown",
            "url": f"https://github.com/{repository or 'unknown/unknown'}/actions/runs/{run_id or 1}",
            "candidate": {
                "sha": candidate_sha,
                "ref": "",
                "baseRef": "",
                "baseSha": "",
                "pullRequest": None,
            },
        }
    scope = None
    for producer in ("validate", "web-e2e", "bff-e2e", "sonar", "ci-image"):
        if producer in accepted and isinstance(accepted[producer][2].get("scope"), dict):
            scope = accepted[producer][2]["scope"]
            break
    evidence_sections: dict[str, Any] = {}
    for section, producer in (
        ("nx", "validate"),
        ("coverage", "validate"),
        ("visual", "web-e2e"),
        ("sonar", "sonar"),
        ("image", "ci-image"),
        ("gate", "required"),
    ):
        if producer in accepted:
            sections = accepted[producer][2].get("evidence", {})
            value = sections.get(section)
            if isinstance(value, dict):
                evidence_sections[section] = value
    tests: list[dict[str, Any]] = []
    for producer in ("web-e2e", "bff-e2e", "validate"):
        if producer in accepted:
            section_tests = accepted[producer][2].get("evidence", {}).get("tests")
            if isinstance(section_tests, list):
                for item in section_tests:
                    if isinstance(item, dict):
                        enriched = dict(item)
                        enriched.setdefault("producer", producer)
                        tests.append(enriched)
    if tests:
        evidence_sections["tests"] = _dedupe_secondary(tests, ("id", "producer"))
    if "gate" not in evidence_sections:
        evidence_sections["gate"] = {
            "status": "unknown",
            "authoritative": True,
            "required": True,
            "forkPr": False,
            "results": [],
            "failedJobs": [],
            "reason": "Required report unavailable; authoritative gate cannot be inferred.",
        }
    gate_status = evidence_sections["gate"].get("status", "unknown")
    if gate_status not in {"success", "failure", "unknown"}:
        gate_status = "unknown"
    checks: list[dict[str, Any]] = []
    links: list[dict[str, str] | None] = []
    all_diagnostics = list(diagnostics)
    for producer in present_valid:
        _, _, payload = accepted[producer]
        for check in payload.get("checks", []):
            if isinstance(check, dict):
                enriched = dict(check)
                enriched["producer"] = producer
                checks.append(enriched)
        links.extend(payload.get("links", []))
        all_diagnostics.extend(payload.get("diagnostics", []))
    gate = evidence_sections.get("gate", {})
    if gate_status == "failure":
        failed = gate.get("failedJobs") if isinstance(gate.get("failedJobs"), list) else []
        if failed:
            all_diagnostics.append(
                _diagnostic(
                    "error",
                    "gate-failed",
                    f"Required gate failed because these jobs did not succeed: {', '.join(str(item) for item in failed[:10])}.",
                )
            )
    nx_section = evidence_sections.get("nx") if isinstance(evidence_sections.get("nx"), dict) else {}
    cloud = nx_section.get("cloud") if isinstance(nx_section.get("cloud"), dict) else {}
    links.extend(
        [
            _link("Workflow run", str(run_source.get("url") or ""), "run"),
            _link("Nx Cloud run", str(cloud.get("runUrl") or ""), "cloud"),
        ]
    )
    resource = nx_section.get("resourceUsage") if isinstance(nx_section.get("resourceUsage"), dict) else {}
    if resource.get("runUrl"):
        links.append(_link("Nx Cloud resource usage run", str(resource["runUrl"]), "cloud"))
    timings: dict[str, Any]
    if fetch_run_timings and repository and run_id > 0:
        try:
            timings = timing_fetcher(repository, run_id, run_attempt or 1)
        except Exception as error:  # noqa: BLE001 - optional metric must not fail reporting
            timings = {
                "status": "unavailable",
                "reason": f"GitHub run timing collection failed ({sanitize_text(str(error), 200)}).",
                "source": "github-actions-api",
            }
    else:
        timings = {
            "status": "unavailable",
            "reason": "GitHub run timing collection was not requested.",
            "source": "github-actions-api",
        }
    if timings.get("status") == "available":
        for job in timings.get("jobs", []) if isinstance(timings.get("jobs"), list) else []:
            if isinstance(job, dict) and job.get("url"):
                links.append(_link(f"Job: {job.get('name')}", str(job["url"]), "job"))
    producers_summary = [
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
    no_affected = bool(
        isinstance(scope, dict)
        and scope.get("mode") == "affected"
        and isinstance(nx_section.get("aggregate"), dict)
        and nx_section["aggregate"].get("total") == 0
        and nx_section["aggregate"].get("invocations", 0) > 0
        and gate_status == "success"
    )
    aggregate = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": WORKFLOW_KIND,
        "generatedAt": now,
        "run": run_source,
        "scope": scope,
        "noAffected": no_affected,
        "status": gate_status,
        "reportingStatus": reporting_status,
        "gate": gate,
        "producers": producers_summary,
        "missingProducers": missing,
        "invalidProducers": invalid_reports,
        "checks": checks[: MAX_CHECKS * 2],
        "evidence": evidence_sections,
        "timings": timings,
        "links": _safe_links(links),
        "diagnostics": _dedupe_diagnostics(all_diagnostics),
    }
    return aggregate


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


def configure_parser(subparsers: Any) -> None:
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
