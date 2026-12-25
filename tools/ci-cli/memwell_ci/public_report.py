"""Bounded public projection of the trusted CI workflow report.

The projection is an explicit allowlist for the static GitHub Pages dashboard.
Raw logs, commands, paths, diagnostic excerpts and arbitrary URLs are never
copied. Strings are sanitized and bounded, URLs must be http(s), and the source
contract is validated before projection. Invalid or oversized input fails
closed instead of producing a partial public report.
"""

from __future__ import annotations

import argparse
import json
import math
import urllib.parse
from pathlib import Path
from typing import Any, Iterable

from . import reports
from .validation import sanitize_text

SCHEMA_VERSION = 1
KIND = "ci-dashboard-report"
MAX_WORKFLOW_REPORT_BYTES = 5_000_000
MAX_PROJECTS = 200
MAX_TASKS = 100
MAX_DIAGNOSTICS = 100
MAX_LINKS = 100
LINK_KINDS = {"run", "job", "artifact", "cloud", "report", "docs", "check", "pages"}
PUBLIC_HOSTS = {
    "github.com",
    "api.github.com",
    "cloud.nx.app",
    "sonarcloud.io",
    "www.sonarcloud.io",
}
RESOURCE_SOURCES = {"nx-cloud-local-metrics", "nx-cloud-api"}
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
SEVERITIES = {"error", "warning", "info"}
ESTIMATE_KINDS = {"estimate", "unavailable"}


class PublicReportError(ValueError):
    """Invalid, oversized or unsafe source report for public projection."""


def _text(value: Any, max_chars: int = 500, default: str = "") -> str:
    if value is None:
        return default
    cleaned = sanitize_text(str(value), max_chars)
    return cleaned or default


def _nonempty(value: Any, max_chars: int = 300, default: str = "unknown") -> str:
    return _text(value, max_chars, default)


def _nullable_text(value: Any, max_chars: int = 1000) -> str | None:
    if value is None:
        return None
    cleaned = sanitize_text(str(value), max_chars)
    return cleaned or None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _count_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _positive_int_or_none(value: Any) -> int | None:
    count = _count_or_none(value)
    return count if count and count > 0 else None


def _num_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _bool(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _bool_or_none(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _iso_or_none(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > 64:
        return None
    import datetime as dt

    try:
        dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _safe_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = sanitize_text(value.strip(), 2000)
    if not cleaned or len(cleaned) > 2000 or any(char.isspace() for char in cleaned):
        return ""
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    host = (parsed.hostname or "").lower()
    if host not in PUBLIC_HOSTS and not host.endswith(".github.io"):
        return ""
    return cleaned


def _bounded_strings(value: Any, max_items: int, max_chars: int = 200) -> list[str]:
    result: list[str] = []
    for item in _list(value):
        if not isinstance(item, (str, int, float)):
            continue
        cleaned = _text(item, max_chars)
        if cleaned:
            result.append(cleaned)
        if len(result) >= max_items:
            break
    return result


def _split_scope_targets(raw_side: dict[str, Any]) -> list[str]:
    targets = raw_side.get("targets")
    if not isinstance(targets, list):
        targets = _dict(raw_side.get("validation")).get("targets")
    return _bounded_strings(targets, 50, 100)


def _project_scope_side(
    report_side: Any,
    plan: dict[str, Any],
    plan_side: Any,
    plan_scope_side: Any,
    *,
    include_e2e: bool,
) -> dict[str, Any]:
    report_side_dict = _dict(report_side)
    plan_side_dict = _dict(plan_side)
    scope_side = _dict(plan_scope_side)
    validation = _dict(plan_side_dict.get("validation"))
    projects = _bounded_strings(plan_side_dict.get("affectedProjects"), MAX_PROJECTS)
    declared = _count_or_none(plan_side_dict.get("affectedProjectCount"))
    known = plan_side_dict.get("affectedProjectsKnown") is True
    truncated = _bool(plan_side_dict.get("affectedProjectsTruncated")) or (
        known and declared is not None and len(projects) < declared
    )
    result = {
        "mode": _nonempty(scope_side.get("mode") or report_side_dict.get("mode"), 200),
        "base": _text(
            scope_side.get("base") or report_side_dict.get("base"), 200
        ),
        "head": _text(
            scope_side.get("head") or report_side_dict.get("head"), 200
        ),
        "reason": _text(
            scope_side.get("reason") or report_side_dict.get("reason"), 200
        ),
        "status": _nonempty(
            scope_side.get("status") or report_side_dict.get("status"), 100
        ),
        "planStatus": _nonempty(plan.get("status"), 100),
        "targets": _split_scope_targets(plan_side_dict),
        "taskCount": _count_or_none(validation.get("taskCount")),
        "affectedProjects": projects,
        "affectedProjectCount": declared,
        "affectedProjectsKnown": known,
        "affectedProjectsTruncated": truncated,
        "e2eWebStatus": None,
        "e2eBffStatus": None,
    }
    if include_e2e:
        e2e = _dict(plan_side_dict.get("e2e"))
        web = _dict(e2e.get("web"))
        bff = _dict(e2e.get("bff"))
        result["e2eWebStatus"] = _nullable_text(web.get("status"), 100)
        result["e2eBffStatus"] = _nullable_text(bff.get("status"), 100)
    return result


def _project_overlap(plan: dict[str, Any]) -> dict[str, Any]:
    comparison = _dict(plan.get("comparison"))
    projects = _bounded_strings(comparison.get("cumulativeOnlyProjects"), MAX_PROJECTS)
    return {
        "available": comparison.get("available") is True,
        "overlapProjectCount": _count_or_none(comparison.get("overlapProjectCount")),
        "cumulativeOnlyProjectCount": _count_or_none(
            comparison.get("cumulativeOnlyProjectCount")
        ),
        "cumulativeOnlyProjects": projects,
    }


def _project_scope(report: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    scope = _dict(report.get("scope"))
    plan_scope = _dict(plan.get("scope"))
    candidate = _dict(_dict(report.get("run")).get("candidate"))
    return {
        "mode": _nonempty(scope.get("mode"), 100),
        "reason": _text(scope.get("reason"), 200, "unknown"),
        "validationMode": _nonempty(scope.get("validationMode"), 100),
        "validationReason": _text(scope.get("validationReason"), 200, "unknown"),
        "base": _text(scope.get("base"), 40),
        "head": _text(scope.get("head") or candidate.get("sha"), 40),
        "incrementalBase": _text(scope.get("incrementalBase"), 40),
        "cumulativeBase": _text(scope.get("cumulativeBase"), 40),
        "incremental": _project_scope_side(
            scope.get("incremental"),
            plan,
            plan.get("incremental"),
            plan_scope.get("incremental"),
            include_e2e=True,
        ),
        "cumulative": _project_scope_side(
            scope.get("cumulative"),
            plan,
            plan.get("cumulative"),
            plan_scope.get("cumulative"),
            include_e2e=False,
        ),
        "overlap": _project_overlap(plan),
    }


def _project_gate_result(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "job": _nonempty(item.get("job"), 100),
        "result": _nonempty(item.get("result"), 100),
        "status": _nonempty(item.get("status"), 100),
        "required": item.get("required") is not False,
        "reason": _nullable_text(item.get("reason"), 500),
    }


def _project_gate(report: dict[str, Any]) -> dict[str, Any]:
    gate = _dict(report.get("gate"))
    results = [
        item
        for item in (_project_gate_result(raw) for raw in _list(gate.get("results"))[:200])
        if item is not None
    ]
    return {
        "status": _nonempty(gate.get("status"), 100),
        "authoritative": gate.get("authoritative") is True,
        "required": gate.get("required") is not False,
        "failedJobs": _bounded_strings(gate.get("failedJobs"), 50, 100),
        "results": results,
    }


def _project_check(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    status = str(item.get("status") or "unknown")
    if status not in CHECK_STATUSES:
        status = "unknown"
    return {
        "id": _nonempty(item.get("id"), 100),
        "label": _nonempty(item.get("label"), 200),
        "producer": _nonempty(item.get("producer"), 100),
        "required": _bool(item.get("required")),
        "status": status,
        "reason": _nullable_text(item.get("reason"), 500),
        "durationSeconds": _num_or_none(item.get("durationSeconds")),
    }


def _bounded_items(
    raw_items: Any, limit: int, builder: Any
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for raw in _list(raw_items):
        if len(result) >= limit:
            break
        item = builder(raw)
        if item is not None:
            result.append(item)
    return result


def _project_checks(report: dict[str, Any]) -> list[dict[str, Any]]:
    return _bounded_items(report.get("checks"), 400, _project_check)


def _project_task(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "id": _nonempty(item.get("id"), 300),
        "project": _nonempty(item.get("project"), 300),
        "target": _nonempty(item.get("target"), 300),
        "status": _nonempty(item.get("status"), 100),
        "cache": _nonempty(item.get("cache"), 100),
        "durationSeconds": _num_or_none(item.get("durationSeconds")),
    }


def _task_counts(summary: dict[str, Any], tasks_available: bool) -> dict[str, Any]:
    keys = (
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
    )
    result: dict[str, Any] = {}
    for key in keys:
        result[key] = _count_or_none(summary.get(key)) if tasks_available else None
    local = result["localCacheHits"] or 0
    remote = result["remoteCacheHits"] or 0
    misses = result["cacheMisses"] or 0
    observed = _count_or_none(summary.get("cacheableObserved"))
    if not tasks_available:
        observed = None
    elif observed is None:
        observed = local + remote + misses
    result["cacheableObserved"] = observed
    result["cacheHitRatePercent"] = (
        _num_or_none(summary.get("cacheHitRatePercent")) if tasks_available else None
    )
    result["cacheHitRateDenominator"] = _text(
        summary.get("cacheHitRateDenominator"),
        300,
        "cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)",
    )
    result["tasksAvailable"] = tasks_available
    result["tasksTruncated"] = _bool(summary.get("tasksTruncated"))
    result["incompatibleData"] = _bool(summary.get("incompatibleData"))
    result["availableInvocations"] = _count_or_none(
        summary.get("availableInvocations")
    ) or (1 if tasks_available else 0)
    result["unavailableInvocations"] = _count_or_none(
        summary.get("unavailableInvocations")
    ) or 0
    result["incompleteInvocations"] = _count_or_none(
        summary.get("incompleteInvocations")
    ) or 0
    return result


def _project_invocation(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    available = item.get("available") is not False
    metadata_complete = available and item.get("metadataComplete") is not False
    tasks = _bounded_items(item.get("tasks"), MAX_TASKS, _project_task)
    summary = _task_counts(_dict(item.get("summary")), available)
    if len(_list(item.get("tasks"))) > MAX_TASKS:
        summary["tasksTruncated"] = True
    if not metadata_complete:
        summary["incompleteInvocations"] = max(1, summary["incompleteInvocations"])
    return {
        "id": _nonempty(item.get("id"), 200),
        "mode": _nonempty(item.get("mode"), 100),
        "scope": _nonempty(item.get("scope"), 100),
        "durationSeconds": _num_or_none(item.get("durationSeconds")),
        "exitCode": _count_or_none(item.get("exitCode")),
        "available": available,
        "metadataComplete": metadata_complete,
        "unavailableReason": _nullable_text(item.get("unavailableReason"), 500),
        "summary": summary,
        "tasks": tasks,
    }


def _project_breakdown(item: Any, key: str) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "name": _nonempty(item.get(key), 200),
        "tasks": _count_or_none(item.get("tasks")) or 0,
        "failed": _count_or_none(item.get("failed")) or 0,
        "cacheHits": _count_or_none(item.get("cacheHits")) or 0,
        "cacheMisses": _count_or_none(item.get("cacheMisses")) or 0,
    }


def _find_invocation_field(invocations: list[Any], field: str) -> dict[str, Any]:
    candidates = [
        _dict(item.get(field)) for item in invocations if isinstance(item, dict)
    ]
    for candidate in candidates:
        if candidate.get("status") == "available":
            return candidate
    return candidates[0] if candidates else {}


def _project_timeline(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": _nonempty(raw.get("status"), 100, "unavailable"),
        "reason": _nullable_text(raw.get("reason"), 500),
        "spanSeconds": _num_or_none(raw.get("spanSeconds")),
        "peakConcurrency": _num_or_none(raw.get("peakConcurrency")),
        "summedTaskSeconds": _num_or_none(raw.get("summedTaskSeconds")),
        "unaccountedWallSeconds": _num_or_none(raw.get("unaccountedWallSeconds")),
    }


def _project_critical_path(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": _nonempty(raw.get("status"), 100, "unavailable"),
        "reason": _nullable_text(raw.get("reason"), 500),
        "durationSeconds": _num_or_none(raw.get("durationSeconds")),
        "basis": _text(raw.get("basis"), 100),
        "path": _bounded_strings(raw.get("path"), 50, 300),
    }


def _project_resources(raw: dict[str, Any]) -> dict[str, Any]:
    source = raw.get("source") if isinstance(raw.get("source"), str) else ""
    if source not in RESOURCE_SOURCES:
        source = "unknown"
    sample_count = _count_or_none(raw.get("sampleCount"))
    if sample_count is None and isinstance(raw.get("samples"), list):
        sample_count = len(raw["samples"])
    return {
        "status": _nonempty(raw.get("status"), 100, "unavailable"),
        "mode": _nonempty(raw.get("mode"), 100),
        "reason": _nullable_text(raw.get("reason"), 500),
        "source": _text(source, 200),
        "sampleCount": sample_count,
    }


def _project_workers(raw: Any) -> dict[str, Any]:
    workers = _dict(raw)
    requested = _count_or_none(workers.get("requested"))
    started = _count_or_none(workers.get("started"))
    requested = requested if requested is not None else _count_or_none(
        workers.get("requestedCount")
    )
    started = started if started is not None else _count_or_none(
        workers.get("startedCount")
    )
    return {
        "requested": requested,
        "started": started,
        "stopReason": _text(workers.get("stopReason"), 200),
    }


def _project_credits(resource_usage: dict[str, Any]) -> dict[str, Any]:
    credit_data = _dict(resource_usage.get("credits"))
    estimate = _dict(credit_data.get("estimate"))
    estimated = _num_or_none(estimate.get("credits"))
    kind = _text(estimate.get("kind"), 100) if estimated is not None else None
    return {
        "measured": _num_or_none(credit_data.get("measured")),
        "estimateCredits": estimated,
        "estimateKind": kind if kind in ESTIMATE_KINDS or kind else None,
        "reason": _nullable_text(credit_data.get("reason"), 500),
    }


def _nx_unavailable(reason: str) -> dict[str, Any]:
    empty = _task_counts({}, False)
    return {
        "status": "unavailable",
        "reason": reason,
        "executionMode": "unknown",
        "executionReason": reason,
        "cloud": {
            "state": "unknown",
            "reason": "Nx Cloud state unavailable.",
            "runUrl": "",
        },
        "aggregate": empty,
        "invocations": [],
        "slowestTasks": [],
        "failedTasks": [],
        "byProject": [],
        "byTarget": [],
        "timeline": _project_timeline({}),
        "criticalPath": _project_critical_path({}),
        "resourceUsage": _project_resources({}),
        "workers": _project_workers({}),
        "credits": _project_credits({}),
    }


def _nx_status(aggregate: dict[str, Any], tasks_available: bool) -> tuple[str, str | None]:
    if not tasks_available:
        return "unavailable", "Nx task metadata was unavailable or incomplete."
    partial = (
        aggregate.get("incompatibleData") is True
        or (_count_or_none(aggregate.get("unavailableInvocations")) or 0) > 0
        or (_count_or_none(aggregate.get("incompleteInvocations")) or 0) > 0
    )
    if partial:
        return "partial", "Partial or incompatible Nx task metadata was reported."
    return "available", None


def _project_nx(report: dict[str, Any]) -> dict[str, Any]:
    nx = _dict(_dict(report.get("evidence")).get("nx"))
    if not nx:
        return _nx_unavailable("Nx evidence is unavailable in the workflow report.")
    aggregate_raw = _dict(nx.get("aggregate"))
    tasks_available = aggregate_raw.get("tasksAvailable") is True and (
        _count_or_none(aggregate_raw.get("availableInvocations")) or 0
    ) > 0
    aggregate = _task_counts(aggregate_raw, tasks_available)
    status, reason = _nx_status(aggregate_raw, tasks_available)
    invocations_raw = _list(nx.get("invocations"))
    cloud = _dict(nx.get("cloud"))
    resource_raw = _dict(nx.get("resourceUsage"))
    return {
        "status": status,
        "reason": reason,
        "executionMode": _nonempty(nx.get("executionMode"), 100),
        "executionReason": _text(nx.get("executionReason"), 300, "unknown"),
        "cloud": {
            "state": _nonempty(cloud.get("state"), 100),
            "reason": _text(cloud.get("reason"), 500),
            "runUrl": _safe_url(cloud.get("runUrl")),
        },
        "aggregate": aggregate,
        "invocations": _bounded_items(invocations_raw, 20, _project_invocation),
        "slowestTasks": _bounded_items(
            aggregate_raw.get("slowestTasks"), 10, _project_task
        ),
        "failedTasks": _bounded_items(
            aggregate_raw.get("failedTasks"), 50, _project_task
        ),
        "byProject": _bounded_items(
            aggregate_raw.get("byProject"),
            100,
            lambda item: _project_breakdown(item, "project"),
        ),
        "byTarget": _bounded_items(
            aggregate_raw.get("byTarget"),
            100,
            lambda item: _project_breakdown(item, "target"),
        ),
        "timeline": _project_timeline(_find_invocation_field(invocations_raw, "timeline")),
        "criticalPath": _project_critical_path(
            _find_invocation_field(invocations_raw, "criticalPath")
        ),
        "resourceUsage": _project_resources(resource_raw),
        "workers": _project_workers(nx.get("workers")),
        "credits": _project_credits(resource_raw),
    }


def _project_test_project(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "project": _nonempty(item.get("project"), 100),
        "status": _nonempty(item.get("status"), 50),
        "total": _count_or_none(item.get("total")),
        "passed": _count_or_none(item.get("passed")),
        "failed": _count_or_none(item.get("failed")),
        "skipped": _count_or_none(item.get("skipped")),
    }


def _project_test(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    result = {
        "id": _nonempty(item.get("id"), 100),
        "label": _nonempty(item.get("label"), 200),
        "platform": _nonempty(item.get("platform"), 100),
        "producer": _nonempty(item.get("producer"), 100),
        "status": _nonempty(item.get("status"), 100),
        "total": _count_or_none(item.get("total")),
        "passed": _count_or_none(item.get("passed")),
        "failed": _count_or_none(item.get("failed")),
        "skipped": _count_or_none(item.get("skipped")),
        "reason": _nullable_text(item.get("reason"), 500),
    }
    if isinstance(item.get("projects"), list):
        result["projects"] = _bounded_items(
            item.get("projects"), 50, _project_test_project
        )
    return result


def _coverage_totals(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    return {
        "linePercent": _num_or_none(raw.get("linePercent")),
        "branchPercent": _num_or_none(raw.get("branchPercent")),
        "linesCovered": _count_or_none(raw.get("linesCovered")),
        "linesTotal": _count_or_none(raw.get("linesTotal")),
        "branchesCovered": _count_or_none(raw.get("branchesCovered")),
        "branchesTotal": _count_or_none(raw.get("branchesTotal")),
    }


def _coverage_report(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    totals = _coverage_totals(item)
    if totals is None:
        return None
    return {"name": _nonempty(item.get("name"), 300), **totals}


def _coverage_group(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "id": _nonempty(item.get("id"), 100),
        "label": _nonempty(item.get("label"), 200),
        "status": _nonempty(item.get("status"), 100),
        "source": "coverage-summary",
        "totals": _coverage_totals(item.get("totals")),
        "reports": _bounded_items(item.get("reports"), 100, _coverage_report),
        "reason": _nullable_text(item.get("reason"), 500),
    }


def _project_coverage(report: dict[str, Any]) -> dict[str, Any]:
    coverage = _dict(_dict(report.get("evidence")).get("coverage"))
    if not coverage:
        return {
            "status": "unavailable",
            "reason": "Coverage evidence is unavailable in the workflow report.",
            "groups": [],
        }
    return {
        "status": _nonempty(coverage.get("status"), 100),
        "reason": _nullable_text(coverage.get("reason"), 500),
        "groups": _bounded_items(coverage.get("groups"), 50, _coverage_group),
    }


def _sonar_url(report: dict[str, Any]) -> str:
    for link in _list(report.get("links")):
        if isinstance(link, dict) and "sonar" in str(link.get("label") or "").lower():
            url = _safe_url(link.get("url"))
            if url:
                return url
    return ""


def _project_sonar(report: dict[str, Any]) -> dict[str, Any]:
    sonar = _dict(_dict(report.get("evidence")).get("sonar"))
    return {
        "status": _nonempty(sonar.get("status"), 100, "unavailable"),
        "gateStatus": _nonempty(sonar.get("gateStatus"), 100, ""),
        "analysisId": _text(sonar.get("analysisId"), 300),
        "projectKey": _text(sonar.get("projectKey"), 300),
        "reason": _nullable_text(sonar.get("reason"), 500),
        "dashboardUrl": _sonar_url(report),
    }


def _project_provenance(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    return {
        "runId": _count_or_none(raw.get("runId")),
        "runUrl": _safe_url(raw.get("runUrl")),
        "commit": _text(raw.get("commit"), 300),
        "branch": _text(raw.get("branch"), 300),
        "pullRequest": _positive_int_or_none(raw.get("pullRequest")),
        "capturedAt": _iso_or_none(raw.get("capturedAt")),
        "status": _nullable_text(raw.get("status"), 100),
        "scope": _nullable_text(raw.get("scope"), 100),
    }


def _project_visual_counts(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    counts = {
        key: _count_or_none(raw.get(key))
        for key in ("changed", "new", "removed", "unchanged")
    }
    return counts if all(value is not None for value in counts.values()) else None


def _visual_counts_if_comparable(
    baseline_status: str,
    comparison: dict[str, Any],
) -> dict[str, Any] | None:
    comparable = (
        baseline_status == "valid"
        and comparison.get("status") == "compared"
        and comparison.get("complete") is True
        and comparison.get("comparable") is True
    )
    if not comparable:
        return None
    return _project_visual_counts(comparison.get("counts"))


def _project_visual(report: dict[str, Any]) -> dict[str, Any]:
    visual = _dict(_dict(report.get("evidence")).get("visual"))
    baseline_raw = _dict(visual.get("baseline"))
    baseline_status = _nonempty(baseline_raw.get("status"), 100)
    capture = _dict(visual.get("capture"))
    comparison_raw = _dict(visual.get("comparison"))
    counts = _visual_counts_if_comparable(baseline_status, comparison_raw)
    return {
        "status": _nonempty(visual.get("status"), 100, "unavailable"),
        "scope": _nonempty(visual.get("scope"), 100),
        "reason": _nullable_text(visual.get("reason"), 500),
        "baseline": {
            "status": baseline_status,
            "label": _text(baseline_raw.get("label"), 500),
            "reason": _nullable_text(baseline_raw.get("reason"), 500),
            "provenance": _project_provenance(baseline_raw.get("provenance")),
        },
        "capture": {
            "status": _nonempty(capture.get("status"), 100),
            "scope": _nonempty(capture.get("scope"), 100),
            "complete": _bool_or_none(capture.get("complete")),
        },
        "comparison": {
            "status": _nonempty(comparison_raw.get("status"), 100),
            "complete": _bool_or_none(comparison_raw.get("complete")),
            "comparable": _bool_or_none(comparison_raw.get("comparable")),
            "reason": _nullable_text(comparison_raw.get("reason"), 500),
            "counts": counts,
        },
        "counts": counts,
    }


def _timing_job(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "id": _count_or_none(item.get("id")),
        "name": _nonempty(item.get("name"), 300),
        "conclusion": _text(item.get("conclusion"), 100),
        "durationSeconds": _num_or_none(item.get("durationSeconds")),
        "url": _safe_url(item.get("url")),
    }


def _project_timings(report: dict[str, Any]) -> dict[str, Any]:
    timings = _dict(report.get("timings"))
    available = timings.get("status") == "available"
    return {
        "status": _nonempty(timings.get("status"), 100, "unavailable"),
        "elapsedSeconds": _num_or_none(timings.get("elapsedSeconds")),
        "completedJobSeconds": _num_or_none(timings.get("completedJobSeconds")),
        "reason": _nullable_text(timings.get("reason"), 500),
        "jobs": _bounded_items(timings.get("jobs"), 100, _timing_job)
        if available
        else [],
    }


def _project_diagnostic(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    severity = str(item.get("severity") or "info")
    if severity not in SEVERITIES:
        severity = "info"
    return {
        "severity": severity,
        "code": _nonempty(item.get("code"), 100),
        "message": _nonempty(item.get("message"), 1000),
        "checkId": _nullable_text(item.get("checkId"), 100),
        "url": _safe_url(item.get("url")) or None,
    }


def _project_link(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    url = _safe_url(item.get("url"))
    if not url:
        return None
    kind = str(item.get("kind") or "report")
    if kind not in LINK_KINDS:
        kind = "report"
    return {"label": _nonempty(item.get("label"), 200), "url": url, "kind": kind}


def _dedupe_links(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        key = (item["label"], item["url"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= MAX_LINKS:
            break
    return result


def _project_links(report: dict[str, Any]) -> list[dict[str, Any]]:
    links = [
        item
        for item in (_project_link(raw) for raw in _list(report.get("links")))
        if item is not None
    ]
    return _dedupe_links(links)


def _project_producer(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "producer": _nonempty(item.get("producer"), 100),
        "label": _nonempty(item.get("label"), 200),
        "status": _nonempty(item.get("status"), 100),
    }


def _project_producers(report: dict[str, Any]) -> list[dict[str, Any]]:
    return _bounded_items(report.get("producers"), 20, _project_producer)


def _project_run(
    report: dict[str, Any],
    *,
    pr_title: str,
    run_conclusion: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    run = _dict(report.get("run"))
    candidate = _dict(run.get("candidate"))
    candidate_out = {
        "sha": _text(candidate.get("sha"), 300),
        "ref": _text(candidate.get("ref"), 300),
        "baseRef": _text(candidate.get("baseRef"), 300),
        "baseSha": _text(candidate.get("baseSha"), 300),
        "pullRequest": _positive_int_or_none(candidate.get("pullRequest")),
    }
    timings = _dict(report.get("timings"))
    run_out = {
        "id": _count_or_none(run.get("runId")) or None,
        "attempt": max(1, _count_or_none(run.get("runAttempt")) or 1),
        "url": _safe_url(run.get("url")),
        "event": _nonempty(run.get("event"), 100),
        "workflow": _nonempty(run.get("workflow"), 100, "ci"),
        "status": "completed",
        "conclusion": _nonempty(run_conclusion or report.get("status"), 100),
        "title": _nonempty(pr_title or run.get("title") or candidate.get("ref"), 300),
        "elapsedSeconds": _num_or_none(timings.get("elapsedSeconds")),
    }
    return run_out, candidate_out


def project_public_report(
    workflow_report: Any,
    *,
    pr_title: str = "",
    run_conclusion: str = "",
) -> dict[str, Any]:
    """Project a validated workflow report into the bounded public schema."""
    errors = reports.validate_workflow_report(workflow_report)
    if errors:
        raise PublicReportError(
            "Workflow report failed validation: " + "; ".join(errors[:5])
        )
    report = _dict(workflow_report)
    plan = _dict(_dict(report.get("evidence")).get("plan"))
    run, candidate = _project_run(
        report, pr_title=pr_title, run_conclusion=run_conclusion
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "generatedAt": _nonempty(report.get("generatedAt"), 64),
        "repository": _nonempty(_dict(report.get("run")).get("repository"), 200),
        "status": _nonempty(report.get("status"), 100),
        "reportingStatus": _nonempty(report.get("reportingStatus"), 100),
        "noAffected": _bool_or_none(report.get("noAffected")),
        "run": run,
        "candidate": candidate,
        "scope": _project_scope(report, plan),
        "gate": _project_gate(report),
        "checks": _project_checks(report),
        "nx": _project_nx(report),
        "tests": _bounded_items(
            _dict(report.get("evidence")).get("tests"), 50, _project_test
        ),
        "coverage": _project_coverage(report),
        "sonar": _project_sonar(report),
        "visual": _project_visual(report),
        "timings": _project_timings(report),
        "diagnostics": _bounded_items(
            report.get("diagnostics"), MAX_DIAGNOSTICS, _project_diagnostic
        ),
        "links": _project_links(report),
        "producers": _project_producers(report),
    }


def _read_source(path: Path) -> Any:
    if path.is_symlink() or not path.is_file():
        raise PublicReportError("Workflow report must be a regular file.")
    if path.stat().st_size > MAX_WORKFLOW_REPORT_BYTES:
        raise PublicReportError("Workflow report exceeds the public projection size limit.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PublicReportError(f"Workflow report could not be read: {error}") from error


def _write_output(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _cmd_public_projection(args: argparse.Namespace) -> int:
    try:
        source = _read_source(Path(args.report))
        payload = project_public_report(
            source,
            pr_title=args.pr_title or "",
            run_conclusion=args.run_conclusion or "",
        )
    except PublicReportError as error:
        print(f"::error::{sanitize_text(str(error), 500)}", flush=True)
        return 1
    _write_output(Path(args.output), payload)
    print(f"Wrote public CI dashboard report to {args.output}", flush=True)
    return 0


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "public-projection",
        help="Project a validated workflow report into the allowlisted public dashboard JSON",
    )
    parser.add_argument("--report", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--pr-title", default="")
    parser.add_argument("--run-conclusion", default="")
    parser.set_defaults(func=_cmd_public_projection)
