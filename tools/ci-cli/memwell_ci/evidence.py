"""Structured evidence collectors for CI reports.

These helpers read Nx's versioned run/profile outputs, Nx Cloud resource
metrics NDJSON, JUnit XML and the JSON coverage summary written by the Go
`memwell summarize-coverage` command. All parsing is bounded and returns
explicit unavailable/invalid evidence instead of fabricating zero values.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable

from .validation import sanitize_text

MAX_TASKS_PER_INVOCATION = 500
MAX_RESOURCE_SAMPLES = 20000
MAX_JUNIT_FILES = 100
MAX_METRICS_FILES = 16
MAX_ERROR_LINES = 10
MAX_CLI_SUMMARY_CHARS = 200000
MAX_GRAPH_NODES = 500
UTC_OFFSET = "+00:00"
DURATION_MULTIPLIERS = (("ms", 0.001), ("h", 3600.0), ("m", 60.0), ("s", 1.0))

SHALLOW_SKIP_DIRS = {
    ".git",
    ".nx",
    ".cache",
    "node_modules",
    "dist",
    "coverage",
    "build",
    "bin",
    "obj",
    "TestResults",
}

QUOTA_MARKERS = ("credit", "quota", "billing", "payment", "usage limit", "allowance")
AUTH_MARKERS = (
    "401",
    "403",
    "unauthorized",
    "not authorized",
    "sufficient access",
    "authentication",
    "invalid token",
    "access token",
)
STARTUP_MARKERS = (
    "worker failed",
    "worker initialization",
    "agent failed",
    "unable to start worker",
    "launch template",
    "start-workers",
    "provisioning failed",
)
OUTAGE_MARKERS = (
    "econnrefused",
    "econnreset",
    "etimedout",
    "enotfound",
    "socket hang up",
    "network error",
    "503",
    "502",
    "504",
    "unable to connect",
    "nx cloud encountered",
    "service unavailable",
)
CLOUD_CONTEXT_MARKERS = ("nx cloud", "cloud.nx.app", "nx-cloud")
ERROR_LINE_MARKERS = (
    "error",
    "failed",
    "failure",
    "exception",
    "cannot",
    "unable",
    "401",
    "403",
    "quota",
    "credit",
    "nx cloud",
)


@dataclasses.dataclass(frozen=True)
class ParsedTask:
    task_id: str
    project: str
    target: str
    status: str
    cache: str
    cacheable: bool | None
    duration_seconds: float | None
    hash: str = ""
    started_at: str | None = None
    finished_at: str | None = None

    def as_dict(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "id": self.task_id,
            "project": self.project,
            "target": self.target,
            "status": self.status,
            "cache": self.cache,
            "cacheable": self.cacheable,
            "durationSeconds": self.duration_seconds,
        }
        if self.started_at:
            record["startedAt"] = self.started_at
        if self.finished_at:
            record["finishedAt"] = self.finished_at
        if self.hash:
            record["hash"] = self.hash
        return record


def _parse_iso(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + UTC_OFFSET if value.endswith("Z") else value
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _iso_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped or _parse_iso(stripped) is None:
        return None
    return stripped


def _duration_seconds(start: Any, end: Any) -> float | None:
    start_dt = _parse_iso(start)
    end_dt = _parse_iso(end)
    if start_dt is None or end_dt is None:
        return None
    value = (end_dt - start_dt).total_seconds()
    if value < 0:
        return None
    return round(value, 3)


def load_json_file(path: Path) -> tuple[Any | None, str | None]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None, "missing"
    try:
        return json.loads(text), None
    except json.JSONDecodeError:
        return None, "invalid-json"


def _profile_duration(item: dict[str, Any]) -> float | None:
    duration_us = item.get("dur")
    if not isinstance(duration_us, (int, float)) or isinstance(duration_us, bool):
        return None
    return round(float(duration_us) / 1_000_000, 3)


def _profile_task(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or item.get("ph") != "X":
        return None
    name = str(item.get("name") or "")
    if not name or ":" not in name:
        return None
    args = item.get("args") if isinstance(item.get("args"), dict) else {}
    target = args.get("target") if isinstance(args.get("target"), dict) else {}
    project, target_name = name.rsplit(":", 1)
    return {
        "id": name,
        "project": str(target.get("project") or project),
        "target": str(target.get("target") or target_name),
        "rawStatus": str(args.get("status") or "unknown"),
        "durationSeconds": _profile_duration(item),
    }


def _nx_profile_tasks(profile_path: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not profile_path.is_file():
        return None, "missing"
    payload, error = load_json_file(profile_path)
    if error:
        return None, error
    if not isinstance(payload, list):
        return None, "invalid-profile"
    tasks = [task for item in payload if (task := _profile_task(item)) is not None]
    return tasks, None


def _nx_run_tasks(run_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not run_path.is_file():
        return None, "missing"
    payload, error = load_json_file(run_path)
    if error:
        return None, error
    if not isinstance(payload, dict) or not isinstance(payload.get("tasks"), list):
        return None, "invalid-run"
    tasks = [
        item
        for item in payload["tasks"]
        if isinstance(item, dict) and str(item.get("taskId") or item.get("id") or "")
    ]
    run = payload.get("run") if isinstance(payload.get("run"), dict) else {}
    return {"run": run, "tasks": tasks}, None


def _target_cache_values(targets: Any) -> dict[str, bool]:
    if not isinstance(targets, dict):
        return {}
    values: dict[str, bool] = {}
    for target, config in targets.items():
        if isinstance(config, dict) and isinstance(config.get("cache"), bool):
            values[str(target)] = bool(config["cache"])
    return values


def _project_cache_overrides(root: Path) -> dict[str, dict[str, bool]]:
    projects: dict[str, dict[str, bool]] = {}
    for dirpath, _, filenames in _walk_project_dirs(root):
        if "project.json" not in filenames:
            continue
        data, project_error = load_json_file(dirpath / "project.json")
        if project_error or not isinstance(data, dict):
            continue
        name = str(data.get("name") or dirpath.relative_to(root).as_posix())
        projects[name] = _target_cache_values(data.get("targets"))
    return projects


def load_cacheability(root: Path) -> dict[str, Any]:
    """Read cacheability from nx.json targetDefaults and project configs.

    This mirrors the resolved configuration in the workspace without invoking
    Nx again. Targets with no explicit cache setting remain unknown.
    """
    payload, error = load_json_file(root / "nx.json")
    defaults_payload = payload.get("targetDefaults") if not error and isinstance(payload, dict) else None
    return {
        "targetDefaults": _target_cache_values(defaults_payload),
        "projects": _project_cache_overrides(root),
    }


def _is_project_directory(entry: Path) -> bool:
    return entry.name not in SHALLOW_SKIP_DIRS and not entry.name.startswith(".")


def _split_directory_entries(entries: list[Path]) -> tuple[list[str], list[str]]:
    dirnames: list[str] = []
    filenames: list[str] = []
    for entry in entries:
        if entry.is_dir() and _is_project_directory(entry):
            dirnames.append(entry.name)
        elif entry.is_file():
            filenames.append(entry.name)
    return dirnames, filenames


def _walk_project_dirs(root: Path) -> Iterable[tuple[Path, list[str], list[str]]]:
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        dirnames, filenames = _split_directory_entries(entries)
        yield current, dirnames, filenames
        stack.extend(current / name for name in reversed(dirnames))


def cacheable_for(cacheability: dict[str, Any], project: str, target: str) -> bool | None:
    overrides = cacheability.get("projects", {}).get(project)
    if isinstance(overrides, dict) and isinstance(overrides.get(target), bool):
        return bool(overrides[target])
    defaults = cacheability.get("targetDefaults", {})
    if isinstance(defaults.get(target), bool):
        return bool(defaults[target])
    return None


def _profile_status(raw: str) -> tuple[str, str]:
    mapping = {
        "success": ("success", "miss"),
        "failure": ("failure", "miss"),
        "remote-cache": ("success", "remote-hit"),
        "local-cache": ("success", "local-hit"),
        "local-cache-kept-existing": ("success", "local-hit"),
        "skipped": ("skipped", "none"),
        "stopped": ("cancelled", "none"),
    }
    return mapping.get(raw, ("unknown", "unknown"))


def _run_cache(raw: str) -> str:
    return {
        "remote-cache-hit": "remote-hit",
        "local-cache-hit": "local-hit",
        "cache-miss": "miss",
    }.get(raw, "unknown")


def _run_status(value: Any) -> str:
    if value is None:
        return "unknown"
    if value == 0:
        return "success"
    return "failure"


def _effective_cache(cache: str, cacheable: bool | None, status: str) -> str:
    if status == "skipped" or status == "cancelled":
        return "none"
    if status == "unknown":
        return "unknown"
    if cacheable is False:
        return "non-cacheable"
    if cacheable is None and cache not in {"local-hit", "remote-hit"}:
        return "unknown"
    return cache


def _task_project_target(task_id: str, raw: dict[str, Any], *, profile: bool = False) -> tuple[str, str]:
    default_project, default_target = task_id.rsplit(":", 1)
    if profile:
        return (
            str(raw.get("project") or default_project),
            str(raw.get("target") or default_target),
        )
    return (
        str(raw.get("projectName") or default_project),
        str(raw.get("target") or default_target),
    )


def _task_from_run(
    raw: dict[str, Any],
    cacheability: dict[str, Any],
    profile_by_id: dict[str, dict[str, Any]],
) -> ParsedTask | None:
    task_id = str(raw.get("taskId") or raw.get("id") or "")
    if not task_id:
        return None
    project, target = _task_project_target(task_id, raw)
    profile_item = profile_by_id.get(task_id)
    profile_duration = profile_item.get("durationSeconds") if profile_item else None
    duration = _duration_seconds(raw.get("startTime"), raw.get("endTime"))
    if duration is None:
        duration = profile_duration
    cacheable = cacheable_for(cacheability, project, target)
    status = _run_status(raw.get("status"))
    cache = _effective_cache(_run_cache(str(raw.get("cacheStatus") or "")), cacheable, status)
    return ParsedTask(
        task_id=task_id,
        project=project,
        target=target,
        status=status,
        cache=cache,
        cacheable=cacheable,
        duration_seconds=duration,
        hash=str(raw.get("hash") or ""),
        started_at=_iso_text(raw.get("startTime")),
        finished_at=_iso_text(raw.get("endTime")),
    )


def _task_from_profile(
    task_id: str, item: dict[str, Any], cacheability: dict[str, Any]
) -> ParsedTask:
    project, target = _task_project_target(task_id, item, profile=True)
    cacheable = cacheable_for(cacheability, project, target)
    status, cache = _profile_status(str(item.get("rawStatus") or "unknown"))
    return ParsedTask(
        task_id=task_id,
        project=project,
        target=target,
        status=status,
        cache=_effective_cache(cache, cacheable, status),
        cacheable=cacheable,
        duration_seconds=item.get("durationSeconds"),
    )


def build_invocation_tasks(
    run_data: dict[str, Any] | None,
    profile_tasks: list[dict[str, Any]] | None,
    cacheability: dict[str, Any],
) -> list[ParsedTask]:
    tasks: dict[str, ParsedTask] = {}
    profile_by_id = {item["id"]: item for item in (profile_tasks or [])}
    run_tasks = run_data.get("tasks", []) if run_data is not None else []
    for raw in run_tasks:
        task = _task_from_run(raw, cacheability, profile_by_id) if isinstance(raw, dict) else None
        if task is not None:
            tasks[task.task_id] = task
    for task_id, item in profile_by_id.items():
        if task_id not in tasks:
            tasks[task_id] = _task_from_profile(task_id, item, cacheability)
    return list(tasks.values())[:MAX_TASKS_PER_INVOCATION]


def compute_task_timeline(tasks: list[ParsedTask]) -> dict[str, Any]:
    """Measure observed task span/concurrency from real task timestamps."""
    intervals: list[tuple[dt.datetime, dt.datetime, float]] = []
    for task in tasks:
        start = _parse_iso(task.started_at)
        end = _parse_iso(task.finished_at)
        if start is None or end is None or end < start:
            continue
        duration = task.duration_seconds
        if duration is None:
            duration = round((end - start).total_seconds(), 3)
        intervals.append((start, end, float(duration)))
    if not intervals:
        return {
            "status": "unavailable",
            "basis": None,
            "firstTaskStartedAt": None,
            "lastTaskFinishedAt": None,
            "spanSeconds": None,
            "peakConcurrency": None,
            "summedTaskSeconds": None,
            "overlapRatio": None,
            "reason": "No task start/end timestamps were available.",
        }
    events: list[tuple[dt.datetime, int]] = []
    for start, end, _ in intervals:
        events.append((start, 1))
        events.append((end, -1))
    events.sort(key=lambda item: (item[0], item[1]))
    active = 0
    peak = 0
    for _, delta in events:
        active += delta
        peak = max(peak, active)
    first_start = min(item[0] for item in intervals)
    last_end = max(item[1] for item in intervals)
    span = round((last_end - first_start).total_seconds(), 3)
    summed = round(sum(item[2] for item in intervals), 3)
    ratio = round(summed / span, 2) if span > 0 else None
    return {
        "status": "available",
        "basis": "task-timestamps",
        "firstTaskStartedAt": first_start.isoformat().replace(UTC_OFFSET, "Z"),
        "lastTaskFinishedAt": last_end.isoformat().replace(UTC_OFFSET, "Z"),
        "spanSeconds": span,
        "peakConcurrency": peak,
        "summedTaskSeconds": summed,
        "overlapRatio": ratio,
        "reason": None,
    }


def _parse_duration_token(token: str) -> float | None:
    text = token.strip()
    if not text:
        return None
    below_one = text.startswith("<")
    if below_one:
        text = text[1:]
    for unit, multiplier in DURATION_MULTIPLIERS:
        if not text.endswith(unit):
            continue
        number = text[: -len(unit)]
        if not number:
            return None
        try:
            value = 0.0 if below_one else float(number)
        except ValueError:
            return None
        return value * multiplier
    return None


def _parse_duration_text(value: str) -> float | None:
    total = 0.0
    parsed = False
    for token in (value or "").split():
        seconds = _parse_duration_token(token)
        if seconds is None:
            return None
        total += seconds
        parsed = True
    return round(total, 3) if parsed else None


def _summary_line_value(lines: list[str], label: str) -> str | None:
    prefix = f"{label}:"
    found: str | None = None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(prefix):
            found = stripped[len(prefix) :].strip()
    return found


def _parse_critical_summary(value: str) -> tuple[float | None, int | None]:
    text = value.strip()
    task_count: int | None = None
    if text.endswith(")"):
        start = text.rfind("(")
        inside = text[start + 1 : -1].strip().split() if start >= 0 else []
        if len(inside) == 2 and inside[0].isdigit() and inside[1] in {"task", "tasks"}:
            task_count = int(inside[0])
            text = text[:start].strip()
    return _parse_duration_text(text), task_count


def parse_nx_cli_summary(text: str) -> dict[str, Any]:
    """Parse only numeric summaries from Nx's bounded terminal performance report."""
    cleaned = sanitize_text((text or "")[-MAX_CLI_SUMMARY_CHARS:], MAX_CLI_SUMMARY_CHARS)
    lines = cleaned.splitlines()
    run_value = _summary_line_value(lines, "Run duration")
    critical_value = _summary_line_value(lines, "Critical path")
    run_duration = _parse_duration_text(run_value) if run_value else None
    critical_path = None
    critical_tasks = None
    if critical_value:
        critical_path, critical_tasks = _parse_critical_summary(critical_value)
    available = critical_path is not None or run_duration is not None
    return {
        "status": "available" if available else "unavailable",
        "source": "nx-cli-summary",
        "runDurationSeconds": run_duration,
        "criticalPathSeconds": critical_path,
        "criticalPathTaskCount": critical_tasks,
        "reason": None if available else "Nx CLI performance summary was not present.",
    }


def _critical_path_unavailable(reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "basis": "nx-task-graph",
        "durationSeconds": None,
        "taskCount": None,
        "path": None,
        "reason": reason,
    }


def _load_task_dependencies(graph_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not graph_path.is_file():
        return None, "Nx task graph artifact was not present."
    payload, error = load_json_file(graph_path)
    if error or not isinstance(payload, dict):
        return None, f"Nx task graph artifact was {error or 'invalid'}."
    tasks_root = payload.get("tasks")
    dependencies = tasks_root.get("dependencies") if isinstance(tasks_root, dict) else None
    if not isinstance(dependencies, dict):
        return None, "Nx task graph artifact contained no task dependencies."
    return dependencies, None


def _task_dependency_map(
    dependencies: dict[str, Any], durations: dict[str, float]
) -> dict[str, list[str]]:
    limited = {
        str(key): value
        for key, value in list(dependencies.items())[:MAX_GRAPH_NODES]
    }
    deps_map: dict[str, list[str]] = {}
    for node, raw_deps in limited.items():
        if node not in durations:
            continue
        if not isinstance(raw_deps, list):
            deps_map[node] = []
            continue
        deps_map[node] = [
            str(dep)
            for dep in raw_deps
            if str(dep) in durations and str(dep) in limited
        ]
    return deps_map


def _longest_dependency_path(
    deps_map: dict[str, list[str]], durations: dict[str, float]
) -> tuple[float, tuple[str, ...]]:
    memo: dict[str, tuple[float, tuple[str, ...]]] = {}

    def best_path(node: str, visiting: frozenset[str]) -> tuple[float, tuple[str, ...]]:
        if node in memo:
            return memo[node]
        if node in visiting:
            return 0.0, ()
        best_dep = (0.0, ())
        for dep in deps_map.get(node, []):
            candidate = best_path(dep, visiting | {node})
            if candidate[0] > best_dep[0]:
                best_dep = candidate
        result = (round(durations[node] + best_dep[0], 3), (*best_dep[1], node))
        memo[node] = result
        return result

    return max(
        (best_path(node, frozenset()) for node in sorted(deps_map)),
        key=lambda item: (item[0], len(item[1])),
    )


def compute_graph_critical_path(
    graph_path: Path, tasks: list[ParsedTask]
) -> dict[str, Any]:
    """Compute the longest dependency chain from a real Nx task graph artifact."""
    dependencies, reason = _load_task_dependencies(graph_path)
    if reason is not None or dependencies is None:
        return _critical_path_unavailable(reason or "Nx task graph was invalid.")
    durations = {
        task.task_id: float(task.duration_seconds)
        for task in tasks
        if task.duration_seconds is not None
    }
    deps_map = _task_dependency_map(dependencies, durations)
    if not deps_map:
        return _critical_path_unavailable("No measured tasks matched the Nx task graph.")
    best_duration, best_tasks = _longest_dependency_path(deps_map, durations)
    return {
        "status": "available",
        "basis": "nx-task-graph",
        "durationSeconds": best_duration,
        "taskCount": len(best_tasks),
        "path": list(best_tasks[:50]),
        "reason": None,
    }


def _critical_path_evidence(
    report_dir: Path, tasks: list[ParsedTask], cli_summary: dict[str, Any]
) -> dict[str, Any]:
    graph = compute_graph_critical_path(report_dir / "nx-task-graph.json", tasks)
    if graph["status"] == "available":
        return graph
    critical = cli_summary.get("criticalPathSeconds")
    if isinstance(critical, (int, float)) and not isinstance(critical, bool):
        return {
            "status": "available",
            "basis": "nx-cli-summary",
            "durationSeconds": round(float(critical), 3),
            "taskCount": cli_summary.get("criticalPathTaskCount"),
            "path": None,
            "reason": None,
        }
    return {
        "status": "unavailable",
        "basis": None,
        "durationSeconds": None,
        "taskCount": None,
        "path": None,
        "reason": graph.get("reason") or "No Nx critical path evidence was available.",
    }


def _read_summary_text(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-MAX_CLI_SUMMARY_CHARS:]
    except OSError:
        return ""


TASK_SUMMARY_KEYS = (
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
STATUS_SUMMARY_KEYS = {
    "success": "passed",
    "failure": "failed",
    "skipped": "skipped",
    "cancelled": "cancelled",
}
CACHE_SUMMARY_KEYS = {
    "local-hit": "localCacheHits",
    "remote-hit": "remoteCacheHits",
    "miss": "cacheMisses",
    "non-cacheable": "nonCacheable",
    "unknown": "unknownCache",
}


def _empty_task_summary(total: int) -> dict[str, Any]:
    summary: dict[str, Any] = {"total": total}
    summary.update(dict.fromkeys(TASK_SUMMARY_KEYS, 0))
    summary.update(
        {
            "cacheableObserved": 0,
            "cacheHitRatePercent": None,
            "cacheHitRateDenominator": "cacheableObserved (localHits + remoteHits + cacheMisses)",
            "tasksTruncated": False,
        }
    )
    return summary


def _count_task(summary: dict[str, Any], task: ParsedTask) -> None:
    status_key = STATUS_SUMMARY_KEYS.get(task.status, "unknown")
    summary[status_key] += 1
    cache_key = CACHE_SUMMARY_KEYS.get(task.cache)
    if cache_key:
        summary[cache_key] += 1


def _finish_summary(summary: dict[str, Any]) -> None:
    denominator = summary["localCacheHits"] + summary["remoteCacheHits"] + summary["cacheMisses"]
    summary["cacheableObserved"] = denominator
    if denominator > 0:
        hits = summary["localCacheHits"] + summary["remoteCacheHits"]
        summary["cacheHitRatePercent"] = round(hits / denominator * 100, 2)


def summarize_tasks(tasks: list[ParsedTask]) -> dict[str, Any]:
    summary = _empty_task_summary(len(tasks))
    for task in tasks:
        _count_task(summary, task)
    _finish_summary(summary)
    return summary


def _copy_discovered_run_json(run_path: Path) -> None:
    discovered, _ = discover_nx_run_json()
    if discovered is None:
        return
    try:
        run_path.write_text(Path(discovered).read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        return


def _load_nx_metadata(
    report_dir: Path, auto_discover: bool
) -> tuple[list[dict[str, Any]] | None, str | None, dict[str, Any] | None, str | None]:
    profile_path = report_dir / "nx-profile.json"
    run_path = report_dir / "nx-run.json"
    if auto_discover and not run_path.is_file():
        _copy_discovered_run_json(run_path)
    profile_tasks, profile_error = _nx_profile_tasks(profile_path)
    run_data, run_error = _nx_run_tasks(run_path)
    return profile_tasks, profile_error, run_data, run_error


def _run_times(run_data: dict[str, Any] | None, command: str) -> tuple[str | None, str | None, str]:
    if run_data is None:
        return None, None, command
    run = run_data.get("run", {})
    started_at = run.get("startTime") if isinstance(run.get("startTime"), str) else None
    finished_at = run.get("endTime") if isinstance(run.get("endTime"), str) else None
    command_value = command or str(run.get("command") or "")
    return started_at, finished_at, command_value


def _task_duration_fallback(tasks: list[ParsedTask]) -> float | None:
    durations = [task.duration_seconds for task in tasks if task.duration_seconds is not None]
    if not durations:
        return None
    return round(sum(durations), 3)


def _invocation_reason(profile_error: str | None, run_error: str | None) -> str:
    if profile_error == "missing" and run_error == "missing":
        return "Nx profile/run metadata missing"
    return f"invalid Nx metadata (profile={profile_error or 'ok'}, run={run_error or 'ok'})"


def _output_tail(log_path: Path | None) -> str | None:
    if log_path is None or not log_path.is_file():
        return None
    try:
        raw = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return sanitize_text(raw, 4000)


def collect_nx_invocation(
    report_dir: Path,
    cacheability: dict[str, Any],
    *,
    invocation_id: str = "nx-validation",
    command: str = "",
    exit_code: int | None = None,
    scope: str = "affected",
    mode: str = "local",
    log_path: Path | None = None,
    auto_discover: bool = True,
) -> dict[str, Any]:
    report_dir = Path(report_dir)
    profile_tasks, profile_error, run_data, run_error = _load_nx_metadata(
        report_dir, auto_discover
    )
    available = profile_tasks is not None or run_data is not None
    tasks = build_invocation_tasks(run_data, profile_tasks, cacheability) if available else []
    started_at, finished_at, command_value = _run_times(run_data, command)
    duration = _duration_seconds(started_at, finished_at)
    if duration is None:
        duration = _task_duration_fallback(tasks)
    summary = summarize_tasks(tasks)
    if len(tasks) >= MAX_TASKS_PER_INVOCATION:
        summary["tasksTruncated"] = True
    timeline = compute_task_timeline(tasks)
    if timeline["status"] == "available" and duration is not None:
        span = timeline.get("spanSeconds")
        timeline["invocationWallSeconds"] = duration
        timeline["unaccountedWallSeconds"] = (
            round(max(0.0, duration - float(span)), 3)
            if isinstance(span, (int, float)) and not isinstance(span, bool)
            else None
        )
    cli_summary = parse_nx_cli_summary(_read_summary_text(log_path))
    invocation: dict[str, Any] = {
        "id": invocation_id,
        "command": sanitize_text(command_value, 500),
        "mode": mode,
        "scope": scope,
        "available": available,
        "metadataComplete": profile_tasks is not None and run_data is not None,
        "startedAt": started_at,
        "finishedAt": finished_at,
        "durationSeconds": duration,
        "exitCode": exit_code,
        "tasks": [task.as_dict() for task in tasks],
        "timeline": timeline,
        "criticalPath": _critical_path_evidence(report_dir, tasks, cli_summary),
        "cliSummary": cli_summary,
        "summary": summary,
    }
    if not available:
        invocation["unavailableReason"] = _invocation_reason(profile_error, run_error)
    output_tail = _output_tail(log_path)
    if output_tail is not None:
        invocation["outputTail"] = output_tail
    return invocation


def discover_nx_run_json() -> tuple[str | None, str | None]:
    """Best-effort location of Nx's cache run.json using the installed Nx."""
    import subprocess

    try:
        completed = subprocess.run(
            [
                "node",
                "-e",
                "const c=require('nx/src/utils/cache-directory');process.stdout.write(String(c.cacheDir))",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, str(error)
    if completed.returncode != 0 or not completed.stdout.strip():
        return None, "nx-cache-dir-unavailable"
    candidate = Path(completed.stdout.strip()) / "run.json"
    if candidate.is_file():
        return str(candidate), None
    return None, "run.json-missing"


def _metrics_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files: list[Path] = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.name.endswith(".complete"):
            continue
        files.append(path)
        if len(files) >= MAX_METRICS_FILES:
            break
    return files


def _numeric(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


def _merge_metadata_map(target: dict[str, dict[str, Any]], source: Any) -> None:
    if not isinstance(source, dict):
        return
    for key, value in source.items():
        if isinstance(value, dict):
            target[str(key)] = value


def _merge_record_metadata(
    record: dict[str, Any],
    groups: dict[str, dict[str, Any]],
    processes: dict[str, dict[str, Any]],
) -> None:
    metadata = record.get("metadata")
    if not isinstance(metadata, dict):
        return
    _merge_metadata_map(groups, metadata.get("groups"))
    _merge_metadata_map(processes, metadata.get("processes"))


def _timestamp_value(record: dict[str, Any]) -> int | None:
    timestamp = record.get("timestamp")
    if not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool):
        return None
    return int(timestamp)


def _time_bounds(
    first: int | None, last: int | None, timestamp: int | None
) -> tuple[int | None, int | None]:
    if timestamp is None:
        return first, last
    new_first = timestamp if first is None else min(first, timestamp)
    new_last = timestamp if last is None else max(last, timestamp)
    return new_first, new_last


def _rows_by_pid(rows: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(rows, list):
        return {}
    by_pid: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        pid = str(row.get("pid") if row.get("pid") is not None else "")
        if pid:
            by_pid[pid] = row
    return by_pid


def _process_group_id(process: Any) -> str:
    if isinstance(process, dict):
        return str(process.get("groupId") or "__unattributed__")
    return "__unattributed__"


def _aggregate_process_groups(
    by_pid: dict[str, dict[str, Any]],
    metadata_processes: dict[str, dict[str, Any]],
) -> tuple[dict[str, float], dict[str, float], float, float]:
    group_cpu: dict[str, float] = {}
    group_mem: dict[str, float] = {}
    total_cpu = 0.0
    total_mem = 0.0
    for pid, row in by_pid.items():
        cpu_value = _numeric(row.get("cpu")) / 100.0
        mem_value = _numeric(row.get("memory"))
        group_id = _process_group_id(metadata_processes.get(pid))
        group_cpu[group_id] = group_cpu.get(group_id, 0.0) + cpu_value
        group_mem[group_id] = group_mem.get(group_id, 0.0) + mem_value
        total_cpu += cpu_value
        total_mem += mem_value
    return group_cpu, group_mem, total_cpu, total_mem


def _new_group_stats() -> dict[str, float]:
    return {"samples": 0.0, "cpuSum": 0.0, "cpuPeak": 0.0, "memSum": 0.0, "memPeak": 0.0}


def _update_group_stats(
    group_stats: dict[str, dict[str, float]],
    group_cpu: dict[str, float],
    group_mem: dict[str, float],
) -> None:
    for group_id, cpu_value in group_cpu.items():
        stats = group_stats.setdefault(group_id, _new_group_stats())
        mem_value = group_mem.get(group_id, 0.0)
        stats["samples"] += 1
        stats["cpuSum"] += cpu_value
        stats["cpuPeak"] = max(stats["cpuPeak"], cpu_value)
        stats["memSum"] += mem_value
        stats["memPeak"] = max(stats["memPeak"], mem_value)


def _update_overall_stats(
    overall: dict[str, float], total_cpu: float, total_mem: float
) -> None:
    overall["samples"] += 1
    overall["cpuSum"] += total_cpu
    overall["cpuPeak"] = max(overall["cpuPeak"], total_cpu)
    overall["memSum"] += total_mem
    overall["memPeak"] = max(overall["memPeak"], total_mem)


def _group_record(
    group_id: str, stats: dict[str, float], metadata_groups: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    definition = metadata_groups.get(group_id, {})
    group_type = str(definition.get("groupType") or "Unknown")
    samples = max(1, int(stats["samples"]))
    group: dict[str, Any] = {
        "id": group_id,
        "groupType": group_type,
        "displayName": sanitize_text(str(definition.get("displayName") or group_id), 200),
        "samples": int(stats["samples"]),
        "averageCpuCores": round(stats["cpuSum"] / samples, 3),
        "peakCpuCores": round(stats["cpuPeak"], 3),
        "averageMemoryMiB": round(stats["memSum"] / samples / 1_048_576, 2),
        "peakMemoryMiB": round(stats["memPeak"] / 1_048_576, 2),
    }
    task_ids = definition.get("taskIds")
    if isinstance(task_ids, list):
        group["taskIds"] = [str(item) for item in task_ids[:50]]
    if group_type == "Batch":
        group["taskAttribution"] = "batch"
    elif group_type == "Task":
        group["taskId"] = group_id
    return group


def _duration_from_bounds(first_ts: int | None, last_ts: int | None) -> float | None:
    if first_ts is None or last_ts is None or last_ts < first_ts:
        return None
    return round((last_ts - first_ts) / 1000, 3)


def _group_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    metadata_groups: dict[str, dict[str, Any]] = {}
    metadata_processes: dict[str, dict[str, Any]] = {}
    group_stats: dict[str, dict[str, float]] = {}
    overall = {
        "samples": 0.0,
        "cpuSum": 0.0,
        "cpuPeak": 0.0,
        "memSum": 0.0,
        "memPeak": 0.0,
    }
    first_ts: int | None = None
    last_ts: int | None = None
    for record in records:
        first_ts, last_ts = _time_bounds(first_ts, last_ts, _timestamp_value(record))
        _merge_record_metadata(record, metadata_groups, metadata_processes)
        by_pid = _rows_by_pid(record.get("processes"))
        if not by_pid:
            continue
        group_cpu, group_mem, total_cpu, total_mem = _aggregate_process_groups(
            by_pid, metadata_processes
        )
        _update_overall_stats(overall, total_cpu, total_mem)
        _update_group_stats(group_stats, group_cpu, group_mem)
    samples = int(overall["samples"])
    if samples == 0:
        return {"available": False, "reason": "metrics file contained no process samples"}
    groups = [
        _group_record(group_id, stats, metadata_groups)
        for group_id, stats in sorted(group_stats.items())
    ]
    return {
        "available": True,
        "samples": samples,
        "firstTimestamp": first_ts,
        "lastTimestamp": last_ts,
        "durationSeconds": _duration_from_bounds(first_ts, last_ts),
        "averageCpuCores": round(overall["cpuSum"] / samples, 3),
        "peakCpuCores": round(overall["cpuPeak"], 3),
        "averageMemoryMiB": round(overall["memSum"] / samples / 1_048_576, 2),
        "peakMemoryMiB": round(overall["memPeak"] / 1_048_576, 2),
        "groups": groups,
    }


def _unavailable_resource(reason: str, *, status: str = "unavailable") -> dict[str, Any]:
    return {"status": status, "reason": reason, "source": "nx-cloud-local-metrics"}


def _read_metric_file(path: Path, budget: int) -> tuple[list[dict[str, Any]], int]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], 1
    records: list[dict[str, Any]] = []
    errors = 0
    for line in lines:
        if len(records) >= budget:
            break
        stripped = line.strip()
        if not stripped:
            continue
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError:
            errors += 1
            continue
        if isinstance(value, dict):
            records.append(value)
    return records, errors


def parse_resource_metrics(metrics_dir: Path) -> dict[str, Any]:
    files = _metrics_files(Path(metrics_dir))
    if not files:
        return _unavailable_resource(
            "No local Nx Cloud resource metrics were written (collection disabled, Nx Cloud unavailable/no-cloud, or no tasks ran)."
        )
    records: list[dict[str, Any]] = []
    parse_errors = 0
    for path in files:
        file_records, file_errors = _read_metric_file(path, MAX_RESOURCE_SAMPLES - len(records))
        records.extend(file_records)
        parse_errors += file_errors
    if parse_errors:
        return _unavailable_resource(
            f"{parse_errors} malformed resource metric record(s); metrics were not used.",
            status="invalid",
        )
    parsed = _group_metrics(records)
    if not parsed.get("available"):
        return _unavailable_resource(parsed.get("reason", "No resource samples available."))
    parsed.pop("available", None)
    return {
        "status": "available",
        "source": "nx-cloud-local-metrics",
        "unit": {
            "cpu": "cores (100 sampled CPU = one fully used core; 1 core = 100 CPU units / 100)",
            "memory": "MiB resident set size sampled across tracked processes",
        },
        **parsed,
    }


def _junit_nodes(root: ET.Element) -> list[ET.Element] | None:
    if root.tag == "testsuites":
        children = root.findall("testsuite")
        return children if children else [root]
    if root.tag == "testsuite":
        return [root]
    return None


def _junit_node_counts(node: ET.Element) -> tuple[int, int, int, int, float] | None:
    attrs = node.attrib
    try:
        return (
            int(float(attrs.get("tests", "0"))),
            int(float(attrs.get("failures", "0"))),
            int(float(attrs.get("errors", "0"))),
            int(float(attrs.get("skipped", "0"))),
            float(attrs.get("time", "0")),
        )
    except (TypeError, ValueError):
        return None


def _junit_file_counts(path: Path) -> dict[str, Any] | None:
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None
    nodes = _junit_nodes(root)
    if nodes is None:
        return None
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "suites": 0, "time": 0.0}
    for node in nodes:
        counts = _junit_node_counts(node)
        if counts is None:
            return None
        totals["tests"] += counts[0]
        totals["failures"] += counts[1]
        totals["errors"] += counts[2]
        totals["skipped"] += counts[3]
        totals["time"] += counts[4]
        totals["suites"] += 1
    return totals


def _empty_junit_result(
    totals: dict[str, Any], invalid: list[str]
) -> dict[str, Any]:
    return {
        "status": "empty",
        "reason": "JUnit XML contained zero tests.",
        "tests": 0,
        "passed": 0,
        "failed": 0,
        "skipped": totals["skipped"],
        "durationSeconds": round(totals["time"], 3),
        "suites": totals["suites"],
        "invalidFiles": sorted(set(invalid))[:5],
    }


def parse_junit(paths: list[Path]) -> dict[str, Any]:
    selected = [Path(path) for path in paths if Path(path).is_file()][:MAX_JUNIT_FILES]
    if not selected:
        return {"status": "unavailable", "reason": "No JUnit XML reports were found."}
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "suites": 0, "time": 0.0}
    invalid: list[str] = []
    for path in selected:
        counts = _junit_file_counts(path)
        if counts is None:
            invalid.append(path.name)
            continue
        for key in totals:
            totals[key] += counts[key]
    if invalid and totals["tests"] == 0 and totals["suites"] == 0:
        return {
            "status": "invalid",
            "reason": f"Invalid JUnit XML: {', '.join(sorted(set(invalid))[:5])}",
        }
    if totals["tests"] == 0 and totals["failures"] == 0 and totals["errors"] == 0:
        return _empty_junit_result(totals, invalid)
    failed = totals["failures"] + totals["errors"]
    passed = max(0, totals["tests"] - failed - totals["skipped"])
    return {
        "status": "failed" if failed > 0 else "passed",
        "tests": totals["tests"],
        "passed": passed,
        "failed": failed,
        "skipped": totals["skipped"],
        "durationSeconds": round(totals["time"], 3),
        "suites": totals["suites"],
        "invalidFiles": sorted(set(invalid))[:5],
    }


def _error_candidate(line: str) -> str | None:
    stripped = line.strip()
    if not stripped:
        return None
    if not any(marker in stripped.lower() for marker in ERROR_LINE_MARKERS):
        return None
    return sanitize_text(stripped, 320)


def extract_nx_errors(log_text: str) -> list[str]:
    lines: list[str] = []
    for raw in sanitize_text(log_text, 20000).splitlines():
        cleaned = _error_candidate(raw)
        if cleaned and cleaned not in lines:
            lines.append(cleaned)
        if len(lines) >= MAX_ERROR_LINES:
            break
    return lines


def _contains_any(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def _cloud_context_lines(text: str, trusted_source: bool) -> list[str]:
    lines = [line.strip().lower() for line in (text or "").splitlines() if line.strip()]
    if trusted_source:
        return lines
    return [line for line in lines if _contains_any(line, CLOUD_CONTEXT_MARKERS)]


def _classify_cloud_markers(lines: list[str]) -> str | None:
    checks = (
        ("quota-exhausted", QUOTA_MARKERS),
        ("auth-failed", AUTH_MARKERS),
        ("worker-startup-failed", STARTUP_MARKERS),
        ("cloud-outage", OUTAGE_MARKERS),
    )
    for state, markers in checks:
        if any(_contains_any(line, markers) for line in lines):
            return state
    return None


def classify_cloud_error(text: str, *, trusted_source: bool = False) -> str | None:
    """Classify Nx Cloud infrastructure failures from cloud-specific evidence.

    ``trusted_source`` is used only for output emitted directly by an
    ``nx-cloud`` subcommand (for example ``start-workers``); arbitrary Nx task
    output requires an explicit Nx Cloud context line to avoid misclassifying
    task logs as infrastructure failures.
    """
    lines = _cloud_context_lines(text, trusted_source)
    return _classify_cloud_markers(lines)


def _coverage_group_base(
    group_id: str, label: str, path: Path, status: str, reason: str
) -> dict[str, Any]:
    return {
        "id": group_id,
        "label": label,
        "status": status,
        "reason": reason,
        "source": path.name,
        "reports": [],
        "totals": None,
    }


def load_coverage_group(
    path: Path, group_id: str, label: str
) -> dict[str, Any]:
    if not path.is_file():
        return _coverage_group_base(
            group_id, label, path, "unavailable", "Coverage JSON summary was not produced."
        )
    payload, error = load_json_file(path)
    if error:
        return _coverage_group_base(
            group_id, label, path, "invalid", f"Coverage summary is invalid JSON ({error})."
        )
    if not isinstance(payload, dict) or payload.get("schemaVersion") != 1:
        return _coverage_group_base(
            group_id,
            label,
            path,
            "invalid",
            "Coverage summary has an unsupported schemaVersion.",
        )
    reports = payload.get("reports")
    totals = payload.get("totals")
    if not isinstance(reports, list) or not isinstance(totals, dict):
        return _coverage_group_base(
            group_id, label, path, "invalid", "Coverage summary is missing reports or totals."
        )
    if not reports:
        return _coverage_group_base(
            group_id,
            label,
            path,
            "unavailable",
            "Coverage summary contains no report entries.",
        )
    return {
        "id": group_id,
        "label": label,
        "status": "available",
        "source": path.name,
        "reports": reports[:100],
        "totals": totals,
        "reportsTruncated": len(reports) > 100,
    }


def _append_run_failures(run_data: dict[str, Any], failed: list[str]) -> None:
    for raw in run_data.get("tasks", []):
        task_id = str(raw.get("taskId") or raw.get("id") or "")
        if task_id and _run_status(raw.get("status")) == "failure":
            failed.append(task_id)


def _append_profile_failures(
    profile_tasks: list[dict[str, Any]], failed: list[str]
) -> None:
    for item in profile_tasks:
        status, _ = _profile_status(str(item.get("rawStatus") or "unknown"))
        if status == "failure" and item["id"] not in failed:
            failed.append(item["id"])


def _unknown_run_ids(run_data: dict[str, Any]) -> list[str]:
    return [
        task_id
        for raw in run_data.get("tasks", [])
        if (task_id := str(raw.get("taskId") or raw.get("id") or ""))
        and _run_status(raw.get("status")) == "unknown"
    ]


def _unknown_profile_ids(profile_tasks: list[dict[str, Any]]) -> list[str]:
    return [
        item["id"]
        for item in profile_tasks
        if _profile_status(str(item.get("rawStatus") or "unknown"))[0] == "unknown"
    ]


def _append_unknown_ids(
    run_data: dict[str, Any] | None,
    profile_tasks: list[dict[str, Any]] | None,
    unknown: list[str],
) -> None:
    run_unknown = _unknown_run_ids(run_data) if run_data is not None else []
    for task_id in run_unknown + _unknown_profile_ids(profile_tasks or []):
        if task_id not in unknown:
            unknown.append(task_id)


def nx_task_failure_evidence(report_dir: Path) -> dict[str, Any]:
    """Inspect current-invocation task outputs and report ambiguity explicitly."""
    report_dir = Path(report_dir)
    run_data, run_error = _nx_run_tasks(report_dir / "nx-run.json")
    profile_tasks, profile_error = _nx_profile_tasks(report_dir / "nx-profile.json")
    failed: list[str] = []
    if run_data is not None:
        _append_run_failures(run_data, failed)
    _append_profile_failures(profile_tasks or [], failed)
    unknown: list[str] = []
    _append_unknown_ids(run_data, profile_tasks, unknown)
    errors = [err for err in (run_error, profile_error) if err not in (None, "missing")]
    run_count = len(run_data.get("tasks", [])) if run_data is not None else 0
    profile_count = len(profile_tasks or [])
    truncated = max(run_count, profile_count) >= MAX_TASKS_PER_INVOCATION
    return {
        "failedTaskIds": failed,
        "unknownTaskIds": unknown,
        "taskMetadataAvailable": run_data is not None or profile_tasks is not None,
        "taskMetadataAmbiguous": bool(errors) or truncated or bool(unknown),
        "errors": errors[:5],
    }


def nx_failed_task_ids(report_dir: Path) -> list[str]:
    """Return task IDs with recorded failure status from Nx profile/run outputs."""
    return nx_task_failure_evidence(report_dir)["failedTaskIds"]
