"""Deterministic failure-first Markdown renderer for the aggregated CI report.

The renderer consumes only the validated ``ci-workflow-report`` contract v1.
It never recalculates gate outcomes or turns missing evidence into success;
measured values, estimates and unavailable metrics are kept distinct, and all
untrusted text/link values are sanitized and bounded.
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Iterable

from .validation import sanitize_text

DEFAULT_MAX_CHARS = 20000
MAX_TABLE_ITEMS = 100
MAX_SUMMARY_DETAIL_ITEMS = 10
MAX_ATTENTION_ITEMS = 20
MAX_DIAGNOSTIC_ITEMS = 20
MAX_TEXT_CHARS = 500
DETAILS_CLOSE = "</details>"
NEEDS_ATTENTION = "### Needs attention"

JOB_NAME_PATTERNS = {
    "preflight": (
        "Validate Nx affected dependencies",
        "Validate affected dependencies",
    ),
    "validate": ("Validate workspace", "Validate Nx workspace"),
    "web-e2e": ("E2E (web)",),
    "bff-e2e": ("E2E (BFF)",),
    "sonar": ("SonarCloud analysis",),
    "ci-image": ("CI Image validation", "CI image validation", "Workspace image"),
    "required": ("Required",),
}
JOB_LABELS = {
    "preflight": "Validate Nx affected dependencies",
    "validate": "Validate Nx workspace",
    "web-e2e": "E2E (web)",
    "bff-e2e": "E2E (BFF)",
    "sonar": "SonarCloud analysis",
    "ci-image": "CI image validation",
    "required": "Required",
}


def _md(value: Any, max_chars: int = MAX_TEXT_CHARS) -> str:
    cleaned = sanitize_text("" if value is None else str(value), max_chars)
    cleaned = cleaned.replace("\\", "\\\\")
    cleaned = cleaned.replace("|", "\\|").replace("\n", " ")
    cleaned = cleaned.replace("<", "&lt;").replace(">", "&gt;")
    return cleaned or "unavailable"


def _code(value: Any, max_chars: int = 300) -> str:
    cleaned = sanitize_text("" if value is None else str(value), max_chars)
    cleaned = cleaned.replace("`", "'").replace("\n", " ").replace("\r", " ")
    if not cleaned:
        return "-"
    return f"`{cleaned}`"


def _safe_url(value: Any) -> str:
    raw = sanitize_text("" if value is None else str(value), 2000)
    if not raw or any(char.isspace() for char in raw):
        return ""
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return raw.replace("(", "%28").replace(")", "%29")


def _link(label: Any, url: Any) -> str:
    safe = _safe_url(url)
    text = _md(label, 200)
    if not safe:
        return text
    return f"[{text}]({safe})"


def _fmt_duration(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds < 0:
        return "unavailable"
    if seconds < 60:
        return f"{seconds:.1f}s" if seconds % 1 else f"{int(seconds)}s"
    minutes = int(seconds // 60)
    remainder = seconds - minutes * 60
    return f"{minutes}m {remainder:.0f}s"


def _fmt_percent(value: Any) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "unavailable"
    return f"{value:.1f}%"


def _fmt_number(value: Any, unit: str = "") -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "unavailable"
    rendered = f"{value:.1f}" if isinstance(value, float) else str(value)
    return f"{rendered}{unit}" if unit else rendered


def _fmt_int(value: Any) -> str:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return "unavailable"
    return str(value)


def _fmt_optional(value: Any, suffix: str = "") -> str:
    if value is None or value == "":
        return "unavailable"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value}{suffix}"
    return f"{_md(value)}{suffix}" if suffix else _md(value)


def _status_text(status: Any) -> str:
    value = str(status or "unknown")
    if value in {"failure", "failed", "unknown", "unavailable", "invalid", "blocked", "cancelled"}:
        return f"**{_md(value)}**"
    return _md(value)


def _bool_text(value: Any) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "unavailable"


def _table(headers: list[str], rows: Iterable[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return lines


def _details(summary: str, body: list[str]) -> list[str]:
    return [f"<details><summary>{_md(summary, 300)}</summary>", "", *body, "", DETAILS_CLOSE]


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _run_info(report: dict[str, Any]) -> dict[str, Any]:
    return _dict(report.get("run"))


def _candidate(report: dict[str, Any]) -> dict[str, Any]:
    return _dict(_run_info(report).get("candidate"))


def _nx(report: dict[str, Any]) -> dict[str, Any]:
    return _dict(_dict(report.get("evidence")).get("nx"))


def _timing_jobs(report: dict[str, Any]) -> list[dict[str, Any]]:
    timings = _dict(report.get("timings"))
    if timings.get("status") != "available":
        return []
    return [item for item in _list(timings.get("jobs")) if isinstance(item, dict)]


def _find_timing_job(report: dict[str, Any], producer: str) -> dict[str, Any]:
    patterns = JOB_NAME_PATTERNS.get(producer, (JOB_LABELS.get(producer, producer),))
    for job in _timing_jobs(report):
        name = str(job.get("name") or "")
        if any(pattern.casefold() in name.casefold() for pattern in patterns):
            return job
    return {}


def _job_link(report: dict[str, Any], producer: str) -> str:
    job = _find_timing_job(report, producer)
    url = _safe_url(job.get("url"))
    if url:
        return _link(JOB_LABELS.get(producer, producer), url)
    return _md(JOB_LABELS.get(producer, producer))


def _overall_word(report: dict[str, Any]) -> str:
    status = str(report.get("status") or "unknown")
    if status == "success":
        return "PASS"
    if status == "cancelled":
        return "CANCELLED"
    if status == "failure":
        return "FAIL"
    return "UNKNOWN"


def _reporting_detail(report: dict[str, Any]) -> str:
    missing = [_md(item) for item in _list(report.get("missingProducers"))]
    invalid = _list(report.get("invalidProducers"))
    parts: list[str] = []
    if missing:
        parts.append("missing: " + ", ".join(missing))
    if invalid:
        names = [_md(_dict(item).get("producer") or "unknown") for item in invalid]
        parts.append("invalid: " + ", ".join(names))
    return "; ".join(parts)


def _reporting_note(report: dict[str, Any]) -> str | None:
    reporting = str(report.get("reportingStatus") or "unknown")
    if reporting == "complete":
        return None
    detail = _reporting_detail(report)
    suffix = f" ({detail})" if detail else ""
    return (
        f"> **Reporting status:** {_md(reporting)}{suffix}. "
        "Gate status is authoritative."
    )


def _render_header(report: dict[str, Any]) -> list[str]:
    word = _overall_word(report)
    status = str(report.get("status") or "unknown")
    lines = [f"## CI Dashboard — **{word}**"]
    note = _reporting_note(report)
    if note:
        lines.append(note)
    if status == "cancelled":
        lines.append(
            "> Required gate was cancelled; this run did not validate the candidate "
            "and must not be treated as passing."
        )
    elif status not in {"success", "failure"}:
        lines.append(
            "> Authoritative `Required` report is unavailable or invalid; do not treat this run as validated."
        )
    lines.append(
        f"> Schema v{_md(report.get('schemaVersion'))} · reporting {_md(report.get('reportingStatus'))} · generated {_code(report.get('generatedAt'))} · consolidated report"
    )
    return lines


def _blocked_reason(gate_results: list[Any], result: dict[str, Any]) -> str | None:
    job = str(result.get("job") or "")
    if result.get("result") != "skipped":
        return None
    validate_failed = any(
        isinstance(item, dict)
        and item.get("job") == "validate"
        and item.get("result") != "success"
        for item in gate_results
    )
    if job == "sonar" and validate_failed:
        return "Blocked by upstream validate failure."
    return None


def _gate_attention(report: dict[str, Any], results: list[dict[str, Any]]) -> list[str]:
    status = str(report.get("status") or "unknown")
    if status == "success":
        return []
    if status == "cancelled":
        return [
            "**Required gate cancelled** — mandatory dependencies were cancelled; "
            "no validation result was produced and the run is non-passing."
        ]
    failed = [
        str(item.get("job"))
        for item in results
        if item.get("result") != "success"
        and item.get("status") not in {"not-applicable", "blocked"}
    ]
    if failed:
        shown = failed[:MAX_SUMMARY_DETAIL_ITEMS]
        remainder = len(failed) - len(shown)
        note = f" (+{remainder} more in `ci-report-workflow` JSON)" if remainder else ""
        return [
            "**Required gate failed** for: "
            + ", ".join(_md(job) for job in shown)
            + "."
            + note
        ]
    return [
        "**Required gate result is unavailable/unknown**; see missing report details below."
    ]


def _result_attention(
    report: dict[str, Any], results: list[dict[str, Any]]
) -> list[str]:
    items: list[str] = []
    omitted = 0
    for result in results:
        if result.get("result") == "success" or result.get("status") in {
            "not-applicable",
            "blocked",
        }:
            continue
        if len(items) >= MAX_ATTENTION_ITEMS:
            omitted += 1
            continue
        blocked = _blocked_reason(results, result)
        reason = blocked or result.get("reason") or f"result: {result.get('result') or 'missing'}"
        label = JOB_LABELS.get(str(result.get("job")), str(result.get("job")))
        items.append(
            f"- **{_md(label)}**: {_status_text(result.get('status'))} — {_md(reason)} ({_job_link(report, str(result.get('job')))})"
        )
    if omitted:
        items.append(f"- _{omitted} more dependency results in `ci-report-workflow` JSON._")
    return items


def _check_attention(report: dict[str, Any]) -> list[str]:
    items: list[str] = []
    omitted = 0
    failing = {"failure", "cancelled", "unavailable", "unknown"}
    for check in _list(report.get("checks")):
        if not isinstance(check, dict):
            continue
        if check.get("required") and check.get("status") in failing:
            if len(items) >= MAX_ATTENTION_ITEMS:
                omitted += 1
                continue
            label = _md(check.get("label") or check.get("id"))
            reason = _md(check.get("reason") or "no reason recorded")
            items.append(
                f"- **{label}** ({_md(check.get('producer'))}): {_status_text(check.get('status'))} — {reason}"
            )
    if omitted:
        items.append(f"- _{omitted} more failing checks in `ci-report-workflow` JSON._")
    return items


def _task_attention(report: dict[str, Any]) -> list[str]:
    failed_tasks = _list(_dict(_nx(report).get("aggregate")).get("failedTasks"))
    if not failed_tasks:
        return []
    ids = [
        _code(_dict(task).get("id"))
        for task in failed_tasks[:10]
        if isinstance(task, dict)
    ]
    return ["- **Failed Nx tasks**: " + ", ".join(ids)]


def _diagnostic_attention(report: dict[str, Any]) -> list[str]:
    items: list[str] = []
    for diag in _list(report.get("diagnostics")):
        if not isinstance(diag, dict) or diag.get("severity") != "error":
            continue
        url = _safe_url(diag.get("url"))
        suffix = f" ([details]({url}))" if url else ""
        items.append(
            f"- **{_md(diag.get('code') or 'error')}**: {_md(diag.get('message') or 'error')}{suffix}"
        )
        if len(items) >= MAX_DIAGNOSTIC_ITEMS:
            break
    return items


def _attention_items(report: dict[str, Any]) -> list[str]:
    gate = _dict(report.get("gate"))
    results = [item for item in _list(gate.get("results")) if isinstance(item, dict)]
    return [
        *_gate_attention(report, results),
        *_result_attention(report, results),
        *_check_attention(report),
        *_task_attention(report),
        *_diagnostic_attention(report),
    ]


def _diagnostic_commands(report: dict[str, Any]) -> list[str]:
    lines = ["**Next diagnostic commands:**"]
    run = _run_info(report)
    candidate = _candidate(report)
    run_id = run.get("runId")
    run_url = str(run.get("url") or "")
    if run_url:
        lines.append(f"- Workflow logs: {_code(f'gh run view {run_id} --log-failed')}")
    pr = candidate.get("pullRequest")
    if isinstance(pr, int) and pr > 0:
        lines.append(f"- PR checks watcher: {_code(f'./tools/shims/ci_pr-watch --pr {pr}')}")
        lines.append(f"- PR diagnostics: {_code(f'./tools/shims/ci_pr-diagnose --pr {pr}')}")
    for job in _timing_jobs(report)[:5]:
        job_id = job.get("id")
        if job.get("conclusion") != "success" and isinstance(job_id, int):
            command = f"gh run view {run_id} --job {job_id} --log-failed"
            lines.append(f"- Failed job {_code(job.get('name'))}: {_code(command)}")
    lines.append("- Remediation workflow: `docs/REMEDIATION.md`")
    return lines


def _warning_lines(report: dict[str, Any]) -> list[str]:
    warnings = [
        item
        for item in _list(report.get("diagnostics"))
        if isinstance(item, dict) and item.get("severity") == "warning"
    ]
    if not warnings:
        return []
    lines = ["**Warnings / reporting notes:**"]
    for diag in warnings[:10]:
        lines.append(
            f"- {_md(diag.get('code') or 'warning')}: {_md(diag.get('message') or 'warning')}"
        )
    return lines


def _has_attention_content(
    items: list[str], warnings: list[str], reporting: str
) -> bool:
    if items or warnings:
        return True
    return reporting != "complete"


def _render_attention(report: dict[str, Any]) -> list[str]:
    items = _attention_items(report)
    warnings = _warning_lines(report)
    reporting = str(report.get("reportingStatus") or "unknown")
    if not _has_attention_content(items, warnings, reporting):
        return []
    lines = [NEEDS_ATTENTION]
    if items:
        lines.extend(items)
    else:
        lines.append("No failed required checks; reporting notes below.")
    if warnings and (items or reporting != "complete"):
        lines.append("")
        lines.extend(warnings)
    if report.get("status") != "success" or reporting != "complete":
        lines.append("")
        lines.extend(_diagnostic_commands(report))
    return lines


def _scope_summary(scope: dict[str, Any]) -> str:
    mode = scope.get("mode") or "unknown"
    reason = scope.get("reason") or "unknown"
    return f"{_md(mode)} ({_md(reason)})"


def _scope_ref(value: Any, scope: dict[str, Any]) -> str:
    text = str(value or "").strip()
    if text:
        return _code(text)
    if scope.get("mode") == "full" or scope.get("validationMode") == "full":
        return "unavailable (full validation)"
    return "unavailable"


def _scope_refs_line(scope: dict[str, Any]) -> str:
    return (
        "- **Scope refs:** "
        f"base {_scope_ref(scope.get('base'), scope)} · "
        f"head {_scope_ref(scope.get('head'), scope)} · "
        f"incremental base {_scope_ref(scope.get('incrementalBase'), scope)} · "
        f"cumulative base {_scope_ref(scope.get('cumulativeBase'), scope)}"
    )


def _scope_projects_text(side: dict[str, Any]) -> str:
    if side.get("affectedProjectsKnown") is False:
        return "unknown/partial"
    projects = [str(item) for item in _list(side.get("affectedProjects")) if item]
    if not projects:
        return "none" if side.get("affectedProjectCount") == 0 else "unavailable"
    shown = projects[:30]
    rendered = ", ".join(_code(item, 160) for item in shown)
    count = side.get("affectedProjectCount")
    if len(projects) > len(shown) or (
        isinstance(count, int) and count > len(shown)
    ):
        rendered += f" … (+{max(0, (count if isinstance(count, int) else len(projects)) - len(shown))} more)"
    return rendered


def _context_plan_lines(plan: dict[str, Any]) -> list[str]:
    if not plan:
        return []
    incremental = _dict(plan.get("incremental"))
    cumulative = _dict(plan.get("cumulative"))
    plan_scope = _dict(plan.get("scope"))
    incremental_scope = _dict(plan_scope.get("incremental"))
    cumulative_scope = _dict(plan_scope.get("cumulative"))
    incremental_validation = _dict(incremental.get("validation"))
    cumulative_validation = _dict(cumulative.get("validation"))
    e2e = _dict(incremental.get("e2e"))
    web = _dict(e2e.get("web"))
    bff = _dict(e2e.get("bff"))
    lines = [
        f"- **Candidate plan:** {_md(plan.get('status'))} · incremental projects {_fmt_int(incremental.get('affectedProjectCount'))} · cumulative projects {_fmt_int(cumulative.get('affectedProjectCount'))} · Web E2E {_md(web.get('status'))} · BFF E2E {_md(bff.get('status'))}",
        "- **Affected projects:** incremental "
        f"{_scope_projects_text(incremental)} · cumulative {_scope_projects_text(cumulative)}",
    ]
    inc_targets = incremental_validation.get("targets") or incremental.get("targets") or []
    cum_targets = cumulative_validation.get("targets") or cumulative.get("targets") or []
    lines.append(
        "- **Incremental scope:** "
        f"{_md(incremental_scope.get('mode'))} ({_md(incremental_scope.get('reason'))}) · "
        f"base {_code(incremental_scope.get('base'))} → head {_code(plan_scope.get('head'))} · "
        f"plan {_md(incremental_scope.get('status'))} · "
        f"targets {_md(', '.join(str(item) for item in inc_targets) or 'none')} · "
        f"tasks {_fmt_int(incremental_validation.get('taskCount'))}"
    )
    lines.append(
        "- **Cumulative scope:** "
        f"{_md(cumulative_scope.get('mode'))} ({_md(cumulative_scope.get('reason'))}) · "
        f"base {_code(cumulative_scope.get('base'))} → head {_code(plan_scope.get('head'))} · "
        f"plan {_md(cumulative_scope.get('status'))} · "
        f"targets {_md(', '.join(str(item) for item in cum_targets) or 'none')} · "
        f"tasks {_fmt_int(cumulative_validation.get('taskCount'))} · "
        f".NET coverage tasks {_bool_text(cumulative.get('hasDotnetTasks'))}"
    )
    comparison = _dict(plan.get("comparison"))
    if comparison.get("available"):
        lines.append(
            "- **Scope overlap:** "
            f"shared {_fmt_int(comparison.get('overlapProjectCount'))} · "
            f"cumulative-only {_fmt_int(comparison.get('cumulativeOnlyProjectCount'))} "
            f"(not selected incrementally: {_md(', '.join(str(item) for item in _list(comparison.get('cumulativeOnlyProjects'))) or 'none')})"
        )
    return lines


def _context_timing_line(report: dict[str, Any]) -> str:
    timings = _dict(report.get("timings"))
    if timings.get("status") == "available":
        elapsed = _fmt_duration(timings.get("elapsedSeconds"))
        return (
            f"- **Elapsed (measured):** {elapsed} through report generation "
            "(not final workflow wall time); completed job time "
            f"{_fmt_duration(timings.get('completedJobSeconds'))}"
        )
    return (
        f"- **Elapsed:** unavailable — {_md(timings.get('reason') or 'run timings not collected')}"
    )


def _render_context(report: dict[str, Any]) -> list[str]:
    run = _run_info(report)
    candidate = _candidate(report)
    scope = _dict(report.get("scope"))
    repo = str(run.get("repository") or "unknown/unknown")
    pr = candidate.get("pullRequest")
    pr_text = "unavailable"
    if isinstance(pr, int) and pr > 0:
        pr_text = _link(f"#{pr}", f"https://github.com/{repo}/pull/{pr}")
    run_label = f"{run.get('runId')} (attempt {run.get('runAttempt')})"
    lines = [
        "### Run context",
        "",
        f"- **Candidate:** {_code(candidate.get('sha'))} · ref {_code(candidate.get('ref'))} · PR {pr_text}",
        f"- **Base:** {_code(candidate.get('baseSha'))} · ref {_code(candidate.get('baseRef'))}",
        f"- **Scope:** {_scope_summary(scope)} · validation: {_md(scope.get('validationMode'))} ({_md(scope.get('validationReason'))})",
        _scope_refs_line(scope),
        f"- **No affected tasks:** {_bool_text(report.get('noAffected'))}",
        f"- **Workflow run:** {_link(run_label, run.get('url'))} · event {_code(run.get('event'))}",
    ]
    plan = _dict(_dict(report.get("evidence")).get("plan"))
    lines.extend(_context_plan_lines(plan))
    lines.append(_context_timing_line(report))
    return lines


def _job_detail_cell(report: dict[str, Any], result: dict[str, Any], gate_results: list[Any]) -> str:
    job = str(result.get("job") or "")
    reason = _blocked_reason(gate_results, result) or result.get("reason")
    detail = _job_link(report, job)
    if reason:
        detail += f" — {_md(reason)}"
    return detail


def _gate_row(report: dict[str, Any], result: dict[str, Any], results: list[Any]) -> list[str]:
    job = str(result.get("job") or "")
    timing = _find_timing_job(report, job)
    return [
        _md(JOB_LABELS.get(job, job)),
        "required",
        _status_text(result.get("status")),
        _fmt_duration(timing.get("durationSeconds")),
        _job_detail_cell(report, result, results),
    ]


def _check_rows(checks: list[Any]) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in checks[:MAX_TABLE_ITEMS]:
        rows.append(
            [
                _md(item.get("label") or item.get("id")),
                _md(item.get("producer")),
                "required" if item.get("required") else "informational",
                _status_text(item.get("status")),
                _md(item.get("reason") or "-"),
            ]
        )
    return rows


def _recorded_check_summary(checks: list[dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    for item in checks:
        status = str(item.get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    parts = [f"{counts[name]} {name}" for name in sorted(counts)]
    return f"All recorded checks ({len(checks)}): " + " · ".join(parts)


def _render_recorded_checks(checks: list[dict[str, Any]]) -> list[str]:
    if not checks:
        return []
    summary = _recorded_check_summary(checks)
    notable = [
        item
        for item in checks
        if str(item.get("status") or "unknown") not in {"success", "not-applicable"}
    ]
    if not notable:
        body = [
            "All recorded checks succeeded or were not applicable; full per-producer "
            "check rows are in `ci-report-workflow` JSON."
        ]
    else:
        body = _table(
            ["Check", "Producer", "Requirement", "Status", "Reason"],
            _check_rows(notable),
        )
    return ["", *_details(summary, body)]


def _render_check_matrix(report: dict[str, Any]) -> list[str]:
    lines = ["### Check matrix", "", "**Required checks (authoritative `Required` gate)**", ""]
    gate = _dict(report.get("gate"))
    results = [item for item in _list(gate.get("results")) if isinstance(item, dict)]
    if not results:
        lines.append("Required dependency results unavailable — do not treat as success.")
    else:
        rows = [_gate_row(report, result, results) for result in results]
        lines.extend(_table(["Check", "Requirement", "Status", "Duration", "Details"], rows))
    lines.append("")
    lines.append(f"**Gate decision:** {_status_text(report.get('status'))} (authoritative)")
    checks = [item for item in _list(report.get("checks")) if isinstance(item, dict)]
    lines.extend(_render_recorded_checks(checks))
    return lines


def _nx_state_line(nx: dict[str, Any]) -> str:
    cloud = _dict(nx.get("cloud"))
    state = str(cloud.get("state") or "unknown")
    link = _link("Nx Cloud run", cloud.get("runUrl"))
    if cloud.get("runUrl"):
        return f"- **Nx Cloud:** {_md(state)} — {_md(cloud.get('reason') or 'no reason')} · {link}"
    return f"- **Nx Cloud:** {_md(state)} — {_md(cloud.get('reason') or 'no reason')}"


def _invocation_tasks_text(invocation: dict[str, Any], summary: dict[str, Any]) -> str:
    if invocation.get("available") is False:
        reason = _md(invocation.get("unavailableReason") or "no task evidence")
        return f"unavailable — {reason}"
    text = _fmt_int(summary.get("total"))
    notes: list[str] = []
    if invocation.get("metadataComplete") is False:
        notes.append("partial metadata")
    if summary.get("tasksTruncated"):
        notes.append("truncated")
    return f"{text} ({'; '.join(notes)})" if notes else text


def _invocation_cache_text(invocation: dict[str, Any], summary: dict[str, Any]) -> str:
    if invocation.get("available") is False:
        return "unavailable"
    return (
        f"{_fmt_int(summary.get('remoteCacheHits'))} remote / "
        f"{_fmt_int(summary.get('localCacheHits'))} local / "
        f"{_fmt_int(summary.get('cacheMisses'))} miss"
    )


def _nx_invocation_rows(invocations: list[Any]) -> list[list[str]]:
    rows: list[list[str]] = []
    for invocation in invocations:
        if not isinstance(invocation, dict):
            continue
        summary = _dict(invocation.get("summary"))
        rows.append(
            [
                _code(invocation.get("id")),
                _md(invocation.get("mode")),
                _md(invocation.get("scope")),
                _code(invocation.get("command"), 160),
                _fmt_duration(invocation.get("durationSeconds")),
                _fmt_int(invocation.get("exitCode")),
                _invocation_tasks_text(invocation, summary),
                _invocation_cache_text(invocation, summary),
            ]
        )
    return rows


def _nx_metadata_state(aggregate: dict[str, Any]) -> str:
    available = aggregate.get("availableInvocations")
    if not isinstance(available, int) or isinstance(available, bool):
        available = 0
    complete = (
        aggregate.get("tasksAvailable") is True
        and aggregate.get("incompatibleData") is not True
    )
    if complete and available > 0:
        return "available"
    if available > 0:
        return "partial"
    return "unavailable"


def _nx_metadata_line(aggregate: dict[str, Any]) -> str:
    state = _nx_metadata_state(aggregate)
    counts = (
        f"available invocations {_fmt_int(aggregate.get('availableInvocations'))} · "
        f"unavailable {_fmt_int(aggregate.get('unavailableInvocations'))} · "
        f"incomplete {_fmt_int(aggregate.get('incompleteInvocations'))}"
    )
    if state == "available":
        return f"- **Nx task metadata:** available — {counts}"
    if state == "partial":
        return (
            f"- **Nx task metadata:** **partial** — {counts}; totals cover recorded "
            "metadata only and do not imply complete coverage."
        )
    return (
        f"- **Nx task metadata:** **unavailable** — {counts}; task counts and "
        "cache values were not inferred."
    )


def _nx_rate_text(aggregate: dict[str, Any], denominator: str) -> str:
    rate = aggregate.get("cacheHitRatePercent")
    if not isinstance(rate, (int, float)) or isinstance(rate, bool):
        return "unavailable"
    remote = aggregate.get("remoteCacheHits")
    local = aggregate.get("localCacheHits")
    hits = (remote if isinstance(remote, int) and not isinstance(remote, bool) else 0) + (
        local if isinstance(local, int) and not isinstance(local, bool) else 0
    )
    return f"{_fmt_int(hits)}/{denominator} ({_fmt_percent(rate)})"


def _nx_cache_detail_lines(aggregate: dict[str, Any]) -> list[str]:
    return [
        f"- **Tasks:** total {_fmt_int(aggregate.get('total'))} · passed {_fmt_int(aggregate.get('passed'))} · failed {_fmt_int(aggregate.get('failed'))} · skipped {_fmt_int(aggregate.get('skipped'))} · cancelled {_fmt_int(aggregate.get('cancelled'))} · unknown {_fmt_int(aggregate.get('unknown'))}",
        f"- **Cache breakdown:** remote hits {_fmt_int(aggregate.get('remoteCacheHits'))} · local hits {_fmt_int(aggregate.get('localCacheHits'))} · misses {_fmt_int(aggregate.get('cacheMisses'))} · non-cacheable {_fmt_int(aggregate.get('nonCacheable'))} · unknown cache {_fmt_int(aggregate.get('unknownCache'))}",
    ]


def _nx_cache_lines(aggregate: dict[str, Any]) -> list[str]:
    denied = _dict(aggregate)
    metadata = _nx_metadata_line(denied)
    if _nx_metadata_state(denied) == "unavailable":
        return [
            metadata,
            "- **Cache hit rate:** unavailable — no trustworthy Nx task metadata",
            "- **Tasks:** unavailable — no task totals recorded",
            "- **Cache breakdown:** unavailable — no cache measurements recorded",
        ]
    denominator = _fmt_int(denied.get("cacheableObserved"))
    rate_text = _nx_rate_text(denied, denominator)
    denominator_label = _md(
        denied.get("cacheHitRateDenominator")
        or "cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)"
    )
    return [
        metadata,
        f"- **Cache hit rate:** {rate_text} — measured denominator: {denominator_label}",
        *_nx_cache_detail_lines(denied),
    ]


def _nx_invocation_lines(nx: dict[str, Any]) -> list[str]:
    rows = _nx_invocation_rows(_list(nx.get("invocations")))
    if not rows:
        return []
    body = _table(
        ["Invocation", "Mode", "Scope", "Command", "Duration", "Exit", "Tasks", "Cache"],
        rows[:MAX_TABLE_ITEMS],
    )
    return ["", *_details(f"Nx invocations ({len(rows)})", body)]


def _nx_slowest_lines(aggregate: dict[str, Any]) -> list[str]:
    slowest = _list(aggregate.get("slowestTasks"))
    if not slowest:
        return []
    rows = [
        [
            _code(_dict(item).get("id")),
            _md(_dict(item).get("project")),
            _md(_dict(item).get("target")),
            _md(_dict(item).get("cache") or "unknown"),
            _fmt_duration(_dict(item).get("durationSeconds")),
        ]
        for item in slowest[:MAX_SUMMARY_DETAIL_ITEMS]
    ]
    return [
        "",
        *_details(
            f"Slowest Nx tasks (top {len(rows)})",
            _table(["Task", "Project", "Target", "Cache", "Duration"], rows),
        ),
    ]


def _summary_count(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _ordered_breakdown(items: list[Any]) -> list[dict[str, Any]]:
    entries = [item for item in items if isinstance(item, dict)]
    return sorted(
        entries,
        key=lambda item: (
            -_summary_count(item.get("failed")),
            -_summary_count(item.get("tasks")),
        ),
    )


def _nx_target_lines(aggregate: dict[str, Any]) -> list[str]:
    by_target = _ordered_breakdown(_list(aggregate.get("byTarget")))
    if not by_target:
        return []
    rows = [
        [
            _md(_dict(item).get("target")),
            _fmt_int(_dict(item).get("tasks")),
            _fmt_int(_dict(item).get("failed")),
            _fmt_int(_dict(item).get("cacheHits")),
            _fmt_int(_dict(item).get("cacheMisses")),
        ]
        for item in by_target[:MAX_SUMMARY_DETAIL_ITEMS]
    ]
    body = _table(["Target", "Tasks", "Failed", "Cache hits", "Cache misses"], rows)
    if len(by_target) > len(rows):
        body.append(
            f"\n_Showing {len(rows)} of {len(by_target)} targets (failed first); full "
            "breakdown in `ci-report-workflow` JSON._"
        )
    return ["", *_details("Target breakdown", body)]


def _nx_project_lines(aggregate: dict[str, Any]) -> list[str]:
    by_project = _ordered_breakdown(_list(aggregate.get("byProject")))
    if not by_project:
        return []
    selected = by_project[:MAX_SUMMARY_DETAIL_ITEMS]
    rows = [
        [
            _md(_dict(item).get("project")),
            _fmt_int(_dict(item).get("tasks")),
            _fmt_int(_dict(item).get("failed")),
            _fmt_int(_dict(item).get("cacheHits")),
            _fmt_int(_dict(item).get("cacheMisses")),
        ]
        for item in selected
    ]
    body = _table(["Project", "Tasks", "Failed", "Cache hits", "Cache misses"], rows)
    if len(by_project) > len(rows):
        body.append(
            f"\n_Showing {len(rows)} of {len(by_project)} projects (failed first); full "
            "breakdown in `ci-report-workflow` JSON._"
        )
    return ["", *_details(f"Project breakdown ({len(by_project)})", body)]


def _ordered_tasks(invocations: list[Any]) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for invocation in invocations:
        if not isinstance(invocation, dict):
            continue
        for task in _list(invocation.get("tasks")):
            if isinstance(task, dict):
                tasks.append(task)
    return sorted(tasks, key=lambda task: str(task.get("status") or "") != "failure")


def _collect_task_rows(invocations: list[Any]) -> tuple[list[list[str]], int]:
    tasks = _ordered_tasks(invocations)
    task_rows = [
        [
            _code(task.get("id")),
            _status_text(task.get("status")),
            _md(task.get("cache")),
            _fmt_duration(task.get("durationSeconds")),
        ]
        for task in tasks[:MAX_SUMMARY_DETAIL_ITEMS]
    ]
    return task_rows, len(tasks)


def _nx_task_lines(nx: dict[str, Any]) -> list[str]:
    task_rows, task_count = _collect_task_rows(_list(nx.get("invocations")))
    if not task_rows:
        return []
    body = _table(["Task", "Status", "Cache", "Duration"], task_rows)
    if task_count > len(task_rows):
        body.append(
            f"\n_Showing {len(task_rows)} of {task_count} tasks (failed first); full task "
            "evidence is in `ci-report-workflow` JSON._"
        )
    return ["", *_details(f"Nx tasks ({task_count})", body)]


def _nx_fallback_lines(nx: dict[str, Any]) -> list[str]:
    fallback = _dict(nx.get("fallback"))
    if not fallback:
        return []
    used = fallback.get("used")
    classification = fallback.get("classification") or ("used" if used is True else "not-used")
    reason = fallback.get("reason") or "no fallback reason recorded"
    return [f"- **Cache fallback:** {_md(classification)} — {_md(reason)}"]


def _nx_timeline_lines(nx: dict[str, Any]) -> list[str]:
    invocations = [item for item in _list(nx.get("invocations")) if isinstance(item, dict)]
    if not invocations:
        return []
    invocation = invocations[0]
    lines: list[str] = []
    if "timeline" in invocation:
        timeline = _dict(invocation.get("timeline"))
        if timeline.get("status") == "available":
            lines.append(
                "- **Task timeline:** "
                f"span {_fmt_duration(timeline.get('spanSeconds'))} · "
                f"peak concurrency {_fmt_int(timeline.get('peakConcurrency'))} · "
                f"summed task time {_fmt_duration(timeline.get('summedTaskSeconds'))} · "
                f"unaccounted wall {_fmt_duration(timeline.get('unaccountedWallSeconds'))}"
            )
        else:
            lines.append(
                "- **Task timeline:** unavailable — "
                f"{_md(timeline.get('reason') or 'no task timestamps')}"
            )
    if "criticalPath" in invocation:
        critical = _dict(invocation.get("criticalPath"))
        if critical.get("status") == "available":
            lines.append(
                "- **Critical path:** "
                f"{_fmt_duration(critical.get('durationSeconds'))} "
                f"(basis {_md(critical.get('basis') or 'unknown')}, "
                f"{_fmt_int(critical.get('taskCount'))} tasks)"
            )
        else:
            lines.append(
                "- **Critical path:** unavailable — "
                f"{_md(critical.get('reason') or 'no critical path evidence')}"
            )
    return lines


def _render_nx(report: dict[str, Any]) -> list[str]:
    lines = ["### Nx execution and cache"]
    nx = _nx(report)
    if not nx:
        lines.append(
            "Nx evidence unavailable — validate producer report is missing/invalid; no task/cache values were inferred."
        )
        return lines
    lines.append(
        f"- **Execution mode:** {_md(nx.get('executionMode'))} — {_md(nx.get('executionReason') or 'no reason')}"
    )
    lines.append(_nx_state_line(nx))
    lines.extend(_nx_fallback_lines(nx))
    lines.extend(_nx_invocation_lines(nx))
    lines.extend(_nx_timeline_lines(nx))
    aggregate = _dict(nx.get("aggregate"))
    lines.append("")
    lines.extend(_nx_cache_lines(aggregate))
    lines.extend(_nx_slowest_lines(aggregate))
    lines.extend(_nx_target_lines(aggregate))
    lines.extend(_nx_project_lines(aggregate))
    lines.extend(_nx_task_lines(nx))
    return lines


def _test_rows(tests: list[Any]) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in tests[:MAX_TABLE_ITEMS]:
        if not isinstance(item, dict):
            continue
        rows.append(
            [
                _md(item.get("label") or item.get("id")),
                _md(item.get("platform")),
                _status_text(item.get("status")),
                _fmt_int(item.get("passed")),
                _fmt_int(item.get("failed")),
                _fmt_int(item.get("skipped")),
                _fmt_int(item.get("total")),
                _fmt_duration(item.get("durationSeconds")),
                _link("report", item.get("reportUrl")) if item.get("reportUrl") else _md(item.get("reason") or "-"),
            ]
        )
    return rows


def _coverage_rows(groups: list[Any]) -> list[list[str]]:
    rows: list[list[str]] = []
    for group in groups[:MAX_TABLE_ITEMS]:
        if not isinstance(group, dict):
            continue
        totals = _dict(group.get("totals"))
        reports = _list(group.get("reports"))
        rows.append(
            [
                _md(group.get("label") or group.get("id")),
                _status_text(group.get("status")),
                _fmt_percent(totals.get("linePercent")),
                _fmt_percent(totals.get("branchPercent")),
                str(len(reports)) if reports else "0",
                _md(group.get("source")),
                _md(group.get("reason") or "-"),
            ]
        )
    return rows


def _test_section_lines(evidence: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    tests = _list(evidence.get("tests"))
    if not tests:
        lines.append("No structured test evidence recorded (unavailable).")
        return lines
    rows = _test_rows(tests)
    lines.extend(
        _table(
            ["Suite", "Platform", "Status", "Passed", "Failed", "Skipped", "Total", "Duration", "Report"],
            rows,
        )
    )
    lines.extend(
        [
            "",
            "_Zero tests (`empty`), missing reports (`not-collected`/`unavailable`) and genuine passes are reported distinctly._",
        ]
    )
    return lines


def _coverage_section_lines(coverage: dict[str, Any]) -> list[str]:
    if not coverage:
        return ["Coverage evidence unavailable — no validation coverage report was recorded."]
    verification = _dict(coverage.get("verification"))
    lines = [
        f"- **Status:** {_status_text(coverage.get('status'))} · verification {_status_text(verification.get('status'))} · required {_bool_text(verification.get('required'))}"
    ]
    if coverage.get("reason"):
        lines.append(f"- **Reason:** {_md(coverage.get('reason'))}")
    groups = _list(coverage.get("groups"))
    rows = _coverage_rows(groups)
    if rows:
        lines.append("")
        lines.extend(
            _table(
                ["Coverage group", "Status", "Lines", "Branches", "Reports", "Source", "Reason"],
                rows,
            )
        )
    messages = [_md(item) for item in _list(verification.get("messages"))[:MAX_SUMMARY_DETAIL_ITEMS]]
    if messages:
        total_messages = len(_list(verification.get("messages")))
        if total_messages > len(messages):
            remaining = total_messages - len(messages)
            suffix = "message" if remaining == 1 else "messages"
            messages.append(
                f"_{remaining} more {suffix} in `ci-report-workflow` JSON._"
            )
        lines.extend(
            ["", *_details("Coverage verification messages", [f"- {item}" for item in messages])]
        )
    return lines


def _render_tests_coverage(report: dict[str, Any]) -> list[str]:
    evidence = _dict(report.get("evidence"))
    lines = ["### Tests, coverage and visual evidence", "", "**Tests**", ""]
    lines.extend(_test_section_lines(evidence))
    lines.extend(["", "**Coverage**", ""])
    lines.extend(_coverage_section_lines(_dict(evidence.get("coverage"))))
    return lines


def _worker_counts_text(workers: dict[str, Any]) -> str:
    raw = _dict(workers.get("counts"))
    source = _dict(raw.get("counts")) or raw
    parts = [
        f"{_md(key)}={_fmt_int(value)}"
        for key, value in source.items()
        if key in {"small", "medium", "large", "workers"}
    ]
    meta = _dict(raw)
    if meta.get("kind"):
        parts.append(f"kind {_md(meta['kind'])}")
    if isinstance(meta.get("maxWorkers"), int):
        parts.append(f"max {meta['maxWorkers']}")
    return ", ".join(parts) or "unavailable"


def _worker_state_lines(nx: dict[str, Any]) -> list[str]:
    workers = _dict(nx.get("workers"))
    if not workers:
        mode = str(nx.get("executionMode") or "unknown")
        if mode == "distributed":
            return [
                "- **Workers:** unavailable — distributed run did not record worker lifecycle metadata."
            ]
        return [f"- **Workers:** not used (execution mode {_md(mode)})."]
    count_text = _worker_counts_text(workers)
    cleanup = "attempted" if workers.get("cleanupAttempted") else "not attempted"
    return [
        f"- **Workers:** template {_code(workers.get('template'))} · counts {count_text} · started {_bool_text(workers.get('started'))} · cleanup {cleanup} · stop reason {_md(workers.get('stopReason') or 'unavailable')}"
    ]


def _fallback_lines(nx: dict[str, Any]) -> list[str]:
    fallback = _dict(nx.get("fallback"))
    if fallback.get("used"):
        classification = _md(fallback.get("classification") or "unknown")
        reason = _md(fallback.get("reason") or "fallback reason unavailable")
        return [f"- **Local fallback:** used ({classification}) — {reason}"]
    if fallback:
        return [
            f"- **Local fallback:** not used ({_md(fallback.get('classification') or 'none')})."
        ]
    return []


def _worker_summary_lines(nx: dict[str, Any]) -> list[str]:
    return [*_worker_state_lines(nx), *_fallback_lines(nx)]


def _resource_group_metric(item: Any, key: str) -> float:
    value = _dict(item).get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


def _resource_group_lines(groups: list[Any]) -> list[str]:
    if not groups:
        return []
    ordered = sorted(
        [item for item in groups if isinstance(item, dict)],
        key=lambda item: (
            -_resource_group_metric(item, "peakMemoryMiB"),
            -_resource_group_metric(item, "peakCpuCores"),
            str(item.get("id") or ""),
        ),
    )
    selected = ordered[:MAX_SUMMARY_DETAIL_ITEMS]
    rows = [
        [
            _md(item.get("id")),
            _md(item.get("groupType")),
            _fmt_number(item.get("averageCpuCores"), " cores"),
            _fmt_number(item.get("peakCpuCores"), " cores"),
            _fmt_number(item.get("peakMemoryMiB"), " MiB"),
            _fmt_int(item.get("samples")),
        ]
        for item in selected
    ]
    body = _table(["Group", "Type", "Avg CPU", "Peak CPU", "Peak memory", "Samples"], rows)
    if len(ordered) > len(selected):
        body.append(
            f"\n_Showing top {len(selected)} of {len(ordered)} resource groups by peak memory; "
            "full groups are in `ci-report-workflow` JSON and Nx Cloud._"
        )
    return [
        "",
        *_details(f"Resource groups ({len(ordered)})", body),
    ]


def _resource_lines(resource: dict[str, Any]) -> list[str]:
    if not resource:
        return ["- **Resource usage:** unavailable — no resource evidence recorded."]
    if resource.get("status") != "available":
        lines = [
            f"- **Resource usage:** {_status_text(resource.get('status'))} — {_md(resource.get('reason') or 'no reason')}"
        ]
        if resource.get("runUrl"):
            lines.append(
                f"  - Nx Cloud resource view: {_link('open run Resource usage tab', resource.get('runUrl'))}"
            )
        return lines
    lines = [
        f"- **Resource usage (measured):** mode {_md(resource.get('mode'))} · samples {_fmt_int(resource.get('samples'))} · duration {_fmt_duration(resource.get('durationSeconds'))} · CPU avg/peak {_fmt_number(resource.get('averageCpuCores'), ' cores')} / {_fmt_number(resource.get('peakCpuCores'), ' cores')} · memory avg/peak {_fmt_number(resource.get('averageMemoryMiB'), ' MiB')} / {_fmt_number(resource.get('peakMemoryMiB'), ' MiB')}"
    ]
    units = _dict(resource.get("unit"))
    if units:
        lines.append(f"  - Units: CPU {_md(units.get('cpu'))}; memory {_md(units.get('memory'))}")
    lines.extend(_resource_group_lines(_list(resource.get("groups"))))
    return lines


def _credit_lines(resource: dict[str, Any]) -> list[str]:
    credit_info = _dict(resource.get("credits"))
    if not credit_info:
        return []
    lines = [
        f"- **Credits (measured):** {_status_text(credit_info.get('status'))} — {_md(credit_info.get('reason') or 'not exposed to CI')}"
    ]
    estimate = _dict(credit_info.get("estimate"))
    if estimate:
        lines.append(
            f"- **Credits (estimate, not billed):** {_fmt_int(estimate.get('credits'))} credits — {_md(estimate.get('basis') or credit_info.get('estimateBasis') or 'estimate basis unavailable')}"
        )
    else:
        lines.append(
            f"- **Credits (estimate):** unavailable — {_md(credit_info.get('estimateBasis') or credit_info.get('reason') or 'no estimate issued')}"
        )
    return lines


def _render_workers_resources(report: dict[str, Any]) -> list[str]:
    lines = ["### Workers, resources and credits"]
    nx = _nx(report)
    if not nx:
        lines.append("Worker/resource metrics unavailable — validate report is missing/invalid.")
        return lines
    lines.extend(_worker_summary_lines(nx))
    resource = _dict(nx.get("resourceUsage"))
    lines.extend(_resource_lines(resource))
    lines.extend(_credit_lines(resource))
    return lines


def _visual_baseline_lines(visual: dict[str, Any]) -> list[str]:
    baseline = _dict(visual.get("baseline"))
    provenance = _dict(baseline.get("provenance"))
    lines = [
        f"- **Baseline:** {_status_text(baseline.get('status'))} — {_md(baseline.get('reason') or 'no reason recorded')} · label {_md(baseline.get('label'))}"
    ]
    if provenance:
        lines.append(
            f"  - Provenance: run {_link(str(provenance.get('runId') or 'unavailable'), provenance.get('runUrl'))} · commit {_code(provenance.get('commit'))} · branch {_md(provenance.get('branch'))} · captured {_md(provenance.get('capturedAt'))}"
        )
    else:
        lines.append("  - Provenance: unavailable")
    return lines


def _visual_comparison_lines(visual: dict[str, Any]) -> list[str]:
    comparison = _dict(visual.get("comparison"))
    capture = _dict(visual.get("capture"))
    lines = [
        f"- **Capture:** {_status_text(capture.get('status'))} · scope {_md(capture.get('scope'))}",
        f"- **Comparison:** {_status_text(comparison.get('status'))} · complete {_bool_text(comparison.get('complete'))} · comparable {_bool_text(comparison.get('comparable'))}",
    ]
    counts = _dict(visual.get("counts"))
    if comparison.get("comparable") is True and counts:
        lines.append(
            f"- **Compared screenshots (measured):** changed {_fmt_int(counts.get('changed'))} · new {_fmt_int(counts.get('new'))} · removed {_fmt_int(counts.get('removed'))} · unchanged {_fmt_int(counts.get('unchanged'))}"
        )
    else:
        reason = comparison.get("reason") or "baseline/comparison is not valid or comparable"
        lines.append(
            f"- **Screenshot comparison counts:** unavailable — {_md(reason)} (no regression comparison is implied)"
        )
    return lines


def _render_visual(report: dict[str, Any]) -> list[str]:
    evidence = _dict(report.get("evidence"))
    visual = _dict(evidence.get("visual"))
    lines = ["", "**Visual regression evidence**", ""]
    if not visual:
        lines.append("Visual evidence unavailable/not recorded for this run.")
        return lines
    lines.extend(_visual_baseline_lines(visual))
    lines.extend(_visual_comparison_lines(visual))
    provenance = _dict(visual.get("provenance"))
    current = _dict(provenance.get("current"))
    if current:
        lines.append(
            f"- **Current capture provenance:** run {_link(str(current.get('runId') or 'unavailable'), current.get('runUrl'))} · commit {_code(current.get('commit'))} · captured {_md(current.get('capturedAt'))}"
        )
    return lines


def _sonar_condition_rows(conditions: list[Any]) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in conditions[:20]:
        rows.append(
            [
                _md(item.get("metric")),
                _md(item.get("actualValue")),
                _md(item.get("comparator")),
                _md(item.get("errorThreshold")),
                _status_text(item.get("status")),
            ]
        )
    return rows


def _sonar_scanner_lines(scanner: dict[str, Any]) -> list[str]:
    build_required = "yes" if scanner.get("buildRequired") is True else "no"
    eligible = "yes" if scanner.get("buildFreeEligible") is True else "no"
    lines = [
        f"  - Scanner mode: {_md(scanner.get('mode'))} · classification {_md(scanner.get('classification'))} · .NET build required {build_required} · build-free eligible {eligible} · fallback {_md(scanner.get('fallbackReason'))}"
    ]
    proof = _dict(scanner.get("proof"))
    changed = _dict(proof.get("changedFiles"))
    matched = ", ".join(_code(item) for item in _list(changed.get("matchedInputs"))[:5])
    count = changed.get("count")
    if changed.get("status"):
        lines.append(
            f"    - Changed files: {_md(changed.get('status'))} ({_fmt_int(count)} cumulative) · matched .NET/shared inputs: {matched or 'none'}"
        )
    return lines


def _sonar_phase_timing_lines(sonar: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    phase_timings = _dict(sonar.get("phaseTimings"))
    if phase_timings:
        phases = [item for item in _list(phase_timings.get("phases")) if isinstance(item, dict)]
        parts = [
            f"{_md(item.get('id'))} {_fmt_duration(item.get('durationSeconds'))}"
            for item in phases[:20]
        ]
        total = phase_timings.get("totalSeconds")
        if total is not None:
            parts.append(f"total {_fmt_duration(total)}")
        if parts:
            suffix = ""
            if phase_timings.get("status") != "available" and phase_timings.get("reason"):
                suffix = f" · incomplete: {_md(phase_timings.get('reason'))}"
            lines.append(f"  - Phase timings (measured): {' · '.join(parts)}{suffix}")
        elif phase_timings.get("reason"):
            lines.append(f"  - Phase timings: unavailable — {_md(phase_timings.get('reason'))}")
    verifier = _dict(sonar.get("verifierTimings"))
    if verifier and any(verifier.get(key) is not None for key in verifier):
        lines.append(
            "  - Verify timing (measured): "
            f"CE wait {_fmt_duration(verifier.get('ceTaskWaitSeconds'))} · "
            f"polls {_fmt_int(verifier.get('pollCount'))} · "
            f"gate query {_fmt_duration(verifier.get('gateQuerySeconds'))} · "
            f"verifier total {_fmt_duration(verifier.get('totalSeconds'))}"
        )
    return lines


def _sonar_section_lines(report: dict[str, Any], evidence: dict[str, Any]) -> list[str]:
    sonar = _dict(evidence.get("sonar"))
    if not sonar:
        return [
            "- **SonarCloud:** unavailable — no `sonar` producer evidence (for example skipped fork PR)."
        ]
    lines = [
        f"- **SonarCloud:** {_status_text(sonar.get('status'))} · gate {_status_text(sonar.get('gateStatus'))} · analysis {_code(sonar.get('analysisId'))} · project {_code(sonar.get('projectKey'))}"
    ]
    if sonar.get("reason"):
        lines.append(f"  - Reason: {_md(sonar.get('reason'))}")
    scanner = _dict(sonar.get("scanner"))
    if scanner:
        lines.extend(_sonar_scanner_lines(scanner))
    lines.extend(_sonar_phase_timing_lines(sonar))
    conditions = [item for item in _list(sonar.get("conditions")) if isinstance(item, dict)]
    if conditions:
        rows = _sonar_condition_rows(conditions)
        lines.extend(
            [
                "",
                *_details(
                    "SonarCloud quality gate conditions",
                    _table(["Metric", "Actual", "Comparator", "Threshold", "Status"], rows),
                ),
            ]
        )
    sonar_links = [
        link
        for link in _list(report.get("links"))
        if isinstance(link, dict) and "sonarcloud" in str(link.get("url") or "").lower()
    ]
    for link in sonar_links[:3]:
        lines.append(f"  - {_link(link.get('label'), link.get('url'))}")
    return lines


def _image_section_lines(evidence: dict[str, Any]) -> list[str]:
    image = _dict(evidence.get("image"))
    if not image:
        return ["- **Workspace image:** unavailable — no `ci-image` producer evidence."]
    matched = ", ".join(_code(item) for item in _list(image.get("matchedInputs"))) or "none"
    return [
        f"- **Workspace image:** {_status_text(image.get('status'))} · mode {_md(image.get('mode'))} · reason {_md(image.get('reason'))}",
        f"  - Matched inputs: {matched} · candidate {_code(image.get('candidateRef'))} · image ID {_code(image.get('imageId'))}",
    ]


def _render_sonar_image(report: dict[str, Any]) -> list[str]:
    evidence = _dict(report.get("evidence"))
    lines = ["### SonarCloud and workspace image validation", ""]
    lines.extend(_sonar_section_lines(report, evidence))
    lines.append("")
    lines.extend(_image_section_lines(evidence))
    return lines


def _links_table_lines(report: dict[str, Any]) -> list[str]:
    links = [item for item in _list(report.get("links")) if isinstance(item, dict)]
    if not links:
        return ["No direct links recorded."]
    lines = [f"<details><summary>Direct links ({len(links)})</summary>", ""]
    for link in links[:MAX_TABLE_ITEMS]:
        lines.append(f"- {_link(link.get('label') or 'link', link.get('url'))} ({_md(link.get('kind'))})")
    if len(links) > MAX_TABLE_ITEMS:
        lines.append(f"\n_Showing {MAX_TABLE_ITEMS} of {len(links)} links._")
    lines.extend(["", DETAILS_CLOSE])
    return lines


def _artifact_lines(report: dict[str, Any]) -> list[str]:
    producers = [item for item in _list(report.get("producers")) if isinstance(item, dict)]
    if not producers:
        return []
    names = ", ".join(_code(f"ci-report-{item.get('producer')}") for item in producers)
    return [
        "",
        f"- **Report artifacts:** `ci-report-workflow` (`ci-report.json`, `ci-report.md`); producer reports: {names}.",
        "- **Raw evidence:** job logs, `coverage` artifact, Playwright report/test-output/screenshot artifacts, and Nx Cloud run/resource views linked above.",
    ]


def _diagnostic_detail_lines(report: dict[str, Any]) -> list[str]:
    diagnostics = [item for item in _list(report.get("diagnostics")) if isinstance(item, dict)]
    if not diagnostics:
        return []
    rows = [
        [
            _md(item.get("severity")),
            _md(item.get("code")),
            _md(item.get("message"), 500),
        ]
        for item in diagnostics[:MAX_DIAGNOSTIC_ITEMS]
    ]
    return [
        "",
        *_details(
            f"Diagnostics ({len(diagnostics)})",
            _table(["Severity", "Code", "Message"], rows),
        ),
    ]


def _render_links_drilldown(report: dict[str, Any]) -> list[str]:
    lines = ["### Links and drill-down", ""]
    lines.extend(_links_table_lines(report))
    lines.extend(_artifact_lines(report))
    lines.extend(_diagnostic_detail_lines(report))
    lines.extend(
        [
            "",
            "- **Contract/docs:** `docs/CI_REPORTING.md`, `docs/CI_WORKERS.md`, `docs/REMEDIATION.md`.",
            "- **Next step:** human review and merge remain required; reporting never replaces the authoritative `Required` or `SonarCloud Code Analysis` checks.",
        ]
    )
    return lines


def _truncate_prefix(text: str, budget: int) -> str:
    if budget <= 0:
        return ""
    prefix = text[:budget]
    if len(prefix) < len(text) and "\n" in prefix:
        prefix = prefix.rsplit("\n", 1)[0]
    return prefix.rstrip()


def _open_details_suffix(prefix: str) -> str:
    opens = prefix.count("<details>")
    closes = prefix.count(DETAILS_CLOSE)
    return "".join(f"\n{DETAILS_CLOSE}" for _ in range(max(0, opens - closes)))


def _bound_markdown(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        max_chars = DEFAULT_MAX_CHARS
    if len(text) <= max_chars:
        return text
    notice = "\n\n> Consolidated dashboard truncated to stay within the configured output bound. See `ci-report-workflow` for the complete structured report.\n"
    if max_chars <= len(notice):
        return notice[:max_chars]
    prefix = text[: max_chars - len(notice)]
    suffix = _open_details_suffix(prefix)
    for _ in range(4):
        budget = max(0, max_chars - len(notice) - len(suffix))
        prefix = _truncate_prefix(text, budget)
        updated = _open_details_suffix(prefix)
        if updated == suffix:
            break
        suffix = updated
    if len(prefix) + len(suffix) + len(notice) > max_chars:
        budget = max(0, max_chars - len(notice) - len(suffix))
        prefix = _truncate_prefix(text, budget)
        suffix = _open_details_suffix(prefix)
    return prefix + suffix + notice


def render_workflow_report(
    report: dict[str, Any], *, max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    """Render a validated workflow report as failure-first Markdown."""
    if not isinstance(report, dict):
        return render_error_markdown("workflow report is not a JSON object", max_chars=max_chars)
    sections: list[str] = ["\n".join(_render_header(report))]
    attention = _render_attention(report)
    if attention:
        sections.append("\n".join(attention))
    sections.extend(
        "\n".join(lines)
        for lines in (
            _render_context(report),
            _render_check_matrix(report),
            _render_nx(report),
            _render_workers_resources(report),
            _render_tests_coverage(report),
            _render_visual(report),
            _render_sonar_image(report),
            _render_links_drilldown(report),
        )
    )
    return _bound_markdown("\n\n".join(part for part in sections if part), max_chars)


def render_error_markdown(
    message: str, *, max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    lines = [
        "## CI Dashboard — **UNKNOWN**",
        "",
        NEEDS_ATTENTION,
        f"- **Structured workflow report unavailable:** {_md(message, 500)}",
        "- Reporting failure is explicit; do not treat this run as validated. Existing job logs and native checks remain authoritative.",
        "- Inspect the `required` job logs and `ci-report-*` artifacts, then rerun the workflow if needed.",
    ]
    return _bound_markdown("\n".join(lines), max_chars)


def render_invalid_markdown(
    errors: list[str], *, max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    lines = [
        "## CI Dashboard — **UNKNOWN**",
        "",
        NEEDS_ATTENTION,
        "- **Structured workflow report failed contract validation:**",
    ]
    for error in errors[:10]:
        lines.append(f"  - {_md(error, 300)}")
    lines.append(
        "- Reporting failure is explicit; do not treat this run as validated. Existing job logs and native checks remain authoritative."
    )
    return _bound_markdown("\n".join(lines), max_chars)
