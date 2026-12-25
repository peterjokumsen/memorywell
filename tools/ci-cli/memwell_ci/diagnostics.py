"""Concise, sanitized Nx task diagnostics for CI logs.

Consumes a validated ``validate`` producer report and prints measured task
timings, cache outcomes, bottlenecks and fallback/cloud state. Missing or
malformed metadata stays explicit and is never rendered as a fabricated zero.
"""

from __future__ import annotations

from typing import Any

from .validation import sanitize_text

DEFAULT_MAX_SLOWEST = 10
MAX_FAILED = 20
MAX_ID_CHARS = 160


def _d(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _l(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any, max_chars: int = 300) -> str:
    cleaned = sanitize_text("" if value is None else str(value), max_chars)
    return cleaned or "unavailable"


def _seconds(value: Any) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
        return "unavailable"
    return f"{float(value):.3f}s"


def _count(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return str(value)
    return "unavailable"


def _cache_counts(summary: dict[str, Any]) -> str:
    return (
        f"local hits {_count(summary.get('localCacheHits'))} · "
        f"remote hits {_count(summary.get('remoteCacheHits'))} · "
        f"misses {_count(summary.get('cacheMisses'))} · "
        f"non-cacheable {_count(summary.get('nonCacheable'))} · "
        f"unknown {_count(summary.get('unknownCache'))}"
    )


def _hit_rate(summary: dict[str, Any]) -> str:
    rate = summary.get("cacheHitRatePercent")
    observed = summary.get("cacheableObserved")
    if not isinstance(rate, (int, float)) or isinstance(rate, bool):
        return "unavailable"
    return f"{float(rate):.1f}% of {_count(observed)} cacheable tasks"


def _execution_lines(nx: dict[str, Any]) -> list[str]:
    cloud = _d(nx.get("cloud"))
    lines = [
        f"Execution: {_text(nx.get('executionMode'))} — {_text(nx.get('executionReason'))}",
        f"Nx Cloud: {_text(cloud.get('state'))} — {_text(cloud.get('reason'))}",
    ]
    fallback = _d(nx.get("fallback"))
    if fallback.get("used") is True or fallback.get("attempted") is True:
        lines.append(
            "Cache fallback: "
            f"{_text(fallback.get('classification') or 'used')} — "
            f"{_text(fallback.get('reason'))}"
        )
    else:
        lines.append("Cache fallback: not used")
    return lines


def _task_count_lines(invocation: dict[str, Any], summary: dict[str, Any]) -> list[str]:
    available = invocation.get("available") is not False
    lines = [
        f"Invocation: {_text(invocation.get('id'))} · wall {_seconds(invocation.get('durationSeconds'))} · "
        f"exit {_count(invocation.get('exitCode')) if invocation.get('exitCode') is not None else 'unavailable'}",
    ]
    if not available:
        lines.append(
            "Task metadata: unavailable — "
            + _text(invocation.get("unavailableReason") or "no Nx metadata")
        )
        return lines
    if invocation.get("metadataComplete") is False:
        lines.append("Task metadata: partial — only available Nx metadata is reported.")
    lines.append(
        "Tasks: "
        f"total {_count(summary.get('total'))} · passed {_count(summary.get('passed'))} · "
        f"failed {_count(summary.get('failed'))} · skipped {_count(summary.get('skipped'))} · "
        f"cancelled {_count(summary.get('cancelled'))} · unknown {_count(summary.get('unknown'))}"
    )
    lines.append(f"Cache: {_cache_counts(summary)} · hit rate {_hit_rate(summary)}")
    return lines


def _timeline_lines(invocation: dict[str, Any]) -> list[str]:
    timeline = _d(invocation.get("timeline"))
    if timeline.get("status") != "available":
        return [
            "Task timeline: unavailable — "
            + _text(timeline.get("reason") or "no task timestamps")
        ]
    return [
        "Task timeline: "
        f"span {_seconds(timeline.get('spanSeconds'))} · "
        f"peak concurrency {_count(timeline.get('peakConcurrency'))} · "
        f"summed task time {_seconds(timeline.get('summedTaskSeconds'))} · "
        f"unaccounted wall {_seconds(timeline.get('unaccountedWallSeconds'))}"
    ]


def _critical_lines(invocation: dict[str, Any]) -> list[str]:
    critical = _d(invocation.get("criticalPath"))
    if critical.get("status") != "available":
        return [
            "Critical path: unavailable — "
            + _text(critical.get("reason") or "no critical path evidence")
        ]
    line = (
        "Critical path: "
        f"{_seconds(critical.get('durationSeconds'))} "
        f"(basis {_text(critical.get('basis'))}, "
        f"{_count(critical.get('taskCount'))} tasks)"
    )
    path = [str(item) for item in _l(critical.get("path")) if item]
    if path:
        line += " via " + " -> ".join(_text(item, 120) for item in path[:12])
    return [line]


def _slowest_lines(aggregate: dict[str, Any], max_items: int) -> list[str]:
    slowest = [item for item in _l(aggregate.get("slowestTasks")) if isinstance(item, dict)]
    if not slowest:
        return ["Slowest tasks: unavailable — no measured task durations."]
    lines = [f"Slowest tasks (top {min(max_items, len(slowest))}; bounded report keeps 10):"]
    for index, item in enumerate(slowest[:max_items], start=1):
        lines.append(
            f"  {index}. {_text(item.get('id'), MAX_ID_CHARS)} — "
            f"{_seconds(item.get('durationSeconds'))} — "
            f"cache {_text(item.get('cache') or 'unknown')} — "
            f"status {_text(item.get('status') or 'unknown')}"
        )
    return lines


def _failed_lines(aggregate: dict[str, Any]) -> list[str]:
    failed = [item for item in _l(aggregate.get("failedTasks")) if isinstance(item, dict)]
    if not failed:
        return ["Failed tasks: none recorded."]
    lines = [f"Failed tasks ({min(len(failed), MAX_FAILED)} of {len(failed)}):"]
    for item in failed[:MAX_FAILED]:
        lines.append(
            f"  - {_text(item.get('id'), MAX_ID_CHARS)} — "
            f"{_seconds(item.get('durationSeconds'))} — "
            f"cache {_text(item.get('cache') or 'unknown')}"
        )
    return lines


def _scope_lines(report: dict[str, Any]) -> list[str]:
    scope = _d(report.get("scope"))
    if not scope:
        return []
    return [
        "Scope: "
        f"{_text(scope.get('mode'))} — {_text(scope.get('reason'))} · "
        f"validation {_text(scope.get('validationMode'))} — {_text(scope.get('validationReason'))} · "
        f"base {_text(scope.get('base'))} -> head {_text(scope.get('head'))}"
    ]


def render_validate_summary(
    report: dict[str, Any], *, max_slowest: int = DEFAULT_MAX_SLOWEST
) -> str:
    """Render a concise plain-text diagnostics block for a validate report."""
    evidence = _d(report.get("evidence"))
    nx = _d(evidence.get("nx"))
    if not nx:
        return "Nx validation diagnostics unavailable — validate report has no Nx evidence."
    invocations = [item for item in _l(nx.get("invocations")) if isinstance(item, dict)]
    invocation = invocations[0] if invocations else {}
    aggregate = _d(nx.get("aggregate"))
    summary = _d(invocation.get("summary"))
    lines = ["Nx validation diagnostics"]
    lines.extend(_scope_lines(report))
    lines.extend(_execution_lines(nx))
    lines.extend(_task_count_lines(invocation, summary))
    lines.extend(_timeline_lines(invocation))
    lines.extend(_critical_lines(invocation))
    lines.extend(_slowest_lines(aggregate, max(1, max_slowest)))
    lines.extend(_failed_lines(aggregate))
    return "\n".join(lines) + "\n"
