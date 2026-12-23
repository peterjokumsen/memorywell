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

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?$")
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
        if self.hash:
            record["hash"] = self.hash
        return record


def _parse_iso(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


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


def _nx_profile_tasks(profile_path: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not profile_path.is_file():
        return None, "missing"
    payload, error = load_json_file(profile_path)
    if error:
        return None, error
    if not isinstance(payload, list):
        return None, "invalid-profile"
    tasks: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict) or item.get("ph") != "X":
            continue
        name = str(item.get("name") or "")
        if not name or ":" not in name:
            continue
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        target = args.get("target") if isinstance(args.get("target"), dict) else {}
        duration_us = item.get("dur")
        duration = (
            round(float(duration_us) / 1_000_000, 3)
            if isinstance(duration_us, (int, float)) and not isinstance(duration_us, bool)
            else None
        )
        tasks.append(
            {
                "id": name,
                "project": str(target.get("project") or name.rsplit(":", 1)[0]),
                "target": str(target.get("target") or name.rsplit(":", 1)[1]),
                "rawStatus": str(args.get("status") or "unknown"),
                "durationSeconds": duration,
            }
        )
    return tasks, None


def _nx_run_tasks(run_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not run_path.is_file():
        return None, "missing"
    payload, error = load_json_file(run_path)
    if error:
        return None, error
    if not isinstance(payload, dict) or not isinstance(payload.get("tasks"), list):
        return None, "invalid-run"
    tasks: list[dict[str, Any]] = []
    for item in payload["tasks"]:
        if not isinstance(item, dict):
            continue
        task_id = str(item.get("taskId") or item.get("id") or "")
        if not task_id:
            continue
        tasks.append(item)
    run = payload.get("run") if isinstance(payload.get("run"), dict) else {}
    return {"run": run, "tasks": tasks}, None


def load_cacheability(root: Path) -> dict[str, Any]:
    """Read cacheability from nx.json targetDefaults and project configs.

    This mirrors the resolved configuration in the workspace without invoking
    Nx again. Targets with no explicit cache setting remain unknown.
    """
    target_defaults: dict[str, bool] = {}
    projects: dict[str, dict[str, bool]] = {}
    nx_json_path = root / "nx.json"
    payload, error = load_json_file(nx_json_path)
    if not error and isinstance(payload, dict):
        defaults = payload.get("targetDefaults")
        if isinstance(defaults, dict):
            for target, config in defaults.items():
                if isinstance(config, dict) and isinstance(config.get("cache"), bool):
                    target_defaults[str(target)] = bool(config["cache"])
    for dirpath, dirnames, filenames in _walk_project_dirs(root):
        if "project.json" not in filenames:
            continue
        project_path = dirpath / "project.json"
        data, project_error = load_json_file(project_path)
        if project_error or not isinstance(data, dict):
            continue
        name = str(data.get("name") or dirpath.relative_to(root).as_posix())
        targets = data.get("targets")
        overrides: dict[str, bool] = {}
        if isinstance(targets, dict):
            for target, config in targets.items():
                if isinstance(config, dict) and isinstance(config.get("cache"), bool):
                    overrides[str(target)] = bool(config["cache"])
        projects[name] = overrides
    return {"targetDefaults": target_defaults, "projects": projects}


def _walk_project_dirs(root: Path) -> Iterable[tuple[Path, list[str], list[str]]]:
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        dirnames: list[str] = []
        filenames: list[str] = []
        for entry in entries:
            if entry.is_dir():
                if entry.name not in SHALLOW_SKIP_DIRS and not entry.name.startswith("."):
                    dirnames.append(entry.name)
            elif entry.is_file():
                filenames.append(entry.name)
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
    if status in {"skipped", "cancelled", "unknown"}:
        return "none" if status in {"skipped", "cancelled"} else "unknown"
    if cacheable is False:
        return "non-cacheable"
    if cacheable is None:
        if cache in {"local-hit", "remote-hit"}:
            return cache
        return "unknown"
    return cache


def build_invocation_tasks(
    run_data: dict[str, Any] | None,
    profile_tasks: list[dict[str, Any]] | None,
    cacheability: dict[str, Any],
) -> list[ParsedTask]:
    tasks: dict[str, ParsedTask] = {}
    profile_by_id: dict[str, dict[str, Any]] = {}
    for item in profile_tasks or []:
        profile_by_id[item["id"]] = item
    if run_data is not None:
        for raw in run_data.get("tasks", []):
            task_id = str(raw.get("taskId") or raw.get("id") or "")
            if not task_id:
                continue
            project = str(raw.get("projectName") or task_id.rsplit(":", 1)[0])
            target = str(raw.get("target") or task_id.rsplit(":", 1)[1])
            cacheable = cacheable_for(cacheability, project, target)
            cache = _effective_cache(_run_cache(str(raw.get("cacheStatus") or "")), cacheable, _run_status(raw.get("status")))
            status = _run_status(raw.get("status"))
            profile_item = profile_by_id.get(task_id)
            duration = _duration_seconds(raw.get("startTime"), raw.get("endTime"))
            if duration is None and profile_item is not None:
                duration = profile_item.get("durationSeconds")
            tasks[task_id] = ParsedTask(
                task_id=task_id,
                project=project,
                target=target,
                status=status,
                cache=cache,
                cacheable=cacheable,
                duration_seconds=duration,
                hash=str(raw.get("hash") or ""),
            )
    for task_id, item in profile_by_id.items():
        if task_id in tasks:
            continue
        project = str(item.get("project") or task_id.rsplit(":", 1)[0])
        target = str(item.get("target") or task_id.rsplit(":", 1)[1])
        cacheable = cacheable_for(cacheability, project, target)
        status, cache = _profile_status(str(item.get("rawStatus") or "unknown"))
        cache = _effective_cache(cache, cacheable, status)
        tasks[task_id] = ParsedTask(
            task_id=task_id,
            project=project,
            target=target,
            status=status,
            cache=cache,
            cacheable=cacheable,
            duration_seconds=item.get("durationSeconds"),
        )
    ordered = list(tasks.values())
    if len(ordered) > MAX_TASKS_PER_INVOCATION:
        ordered = ordered[:MAX_TASKS_PER_INVOCATION]
    return ordered


def summarize_tasks(tasks: list[ParsedTask]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "total": len(tasks),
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
        "cacheHitRateDenominator": "cacheableObserved (localHits + remoteHits + cacheMisses)",
        "tasksTruncated": False,
    }
    for task in tasks:
        if task.status == "success":
            summary["passed"] += 1
        elif task.status == "failure":
            summary["failed"] += 1
        elif task.status == "skipped":
            summary["skipped"] += 1
        elif task.status == "cancelled":
            summary["cancelled"] += 1
        else:
            summary["unknown"] += 1
        if task.cache == "local-hit":
            summary["localCacheHits"] += 1
        elif task.cache == "remote-hit":
            summary["remoteCacheHits"] += 1
        elif task.cache == "miss":
            summary["cacheMisses"] += 1
        elif task.cache == "non-cacheable":
            summary["nonCacheable"] += 1
        elif task.cache == "unknown":
            summary["unknownCache"] += 1
    denominator = (
        summary["localCacheHits"] + summary["remoteCacheHits"] + summary["cacheMisses"]
    )
    summary["cacheableObserved"] = denominator
    if denominator > 0:
        hits = summary["localCacheHits"] + summary["remoteCacheHits"]
        summary["cacheHitRatePercent"] = round(hits / denominator * 100, 2)
    return summary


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
    profile_path = report_dir / "nx-profile.json"
    run_path = report_dir / "nx-run.json"
    if not run_path.is_file() and auto_discover:
        discovered, _ = discover_nx_run_json()
        if discovered is not None:
            try:
                run_path.write_text(
                    Path(discovered).read_text(encoding="utf-8"), encoding="utf-8"
                )
            except OSError:
                pass
    profile_tasks, profile_error = _nx_profile_tasks(profile_path)
    run_data, run_error = _nx_run_tasks(run_path)
    available = profile_tasks is not None or run_data is not None
    tasks = build_invocation_tasks(run_data, profile_tasks, cacheability) if available else []
    started_at = None
    finished_at = None
    command_value = command
    if run_data is not None:
        run = run_data.get("run", {})
        started_at = run.get("startTime") if isinstance(run.get("startTime"), str) else None
        finished_at = run.get("endTime") if isinstance(run.get("endTime"), str) else None
        if not command_value:
            command_value = str(run.get("command") or "")
    duration = _duration_seconds(started_at, finished_at)
    if duration is None and tasks:
        durations = [task.duration_seconds for task in tasks if task.duration_seconds is not None]
        if durations:
            duration = round(sum(durations), 3)
    summary = summarize_tasks(tasks)
    if len(tasks) >= MAX_TASKS_PER_INVOCATION:
        summary["tasksTruncated"] = True
    invocation: dict[str, Any] = {
        "id": invocation_id,
        "command": sanitize_text(command_value, 500),
        "mode": mode,
        "scope": scope,
        "available": available,
        "startedAt": started_at,
        "finishedAt": finished_at,
        "durationSeconds": duration,
        "exitCode": exit_code,
        "tasks": [task.as_dict() for task in tasks],
        "summary": summary,
    }
    if not available:
        invocation["unavailableReason"] = (
            "Nx profile/run metadata missing"
            if profile_error == "missing" and run_error == "missing"
            else f"invalid Nx metadata (profile={profile_error or 'ok'}, run={run_error or 'ok'})"
        )
    if log_path is not None and log_path.is_file():
        try:
            invocation["outputTail"] = sanitize_text_text(log_path.read_text(encoding="utf-8", errors="replace"), 4000)
        except OSError:
            pass
    return invocation


def sanitize_text_text(text: str, max_chars: int) -> str:
    return sanitize_text(text, max_chars)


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


def _group_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    metadata_groups: dict[str, dict[str, Any]] = {}
    metadata_processes: dict[str, dict[str, Any]] = {}
    group_stats: dict[str, dict[str, float]] = {}
    overall_stats = {
        "samples": 0.0,
        "cpuSum": 0.0,
        "cpuPeak": 0.0,
        "memSum": 0.0,
        "memPeak": 0.0,
    }
    first_ts: int | None = None
    last_ts: int | None = None
    seen_timestamps = 0
    for record in records:
        timestamp = record.get("timestamp")
        if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
            ts_int = int(timestamp)
            first_ts = ts_int if first_ts is None else min(first_ts, ts_int)
            last_ts = ts_int if last_ts is None else max(last_ts, ts_int)
        metadata = record.get("metadata")
        if isinstance(metadata, dict):
            groups = metadata.get("groups")
            if isinstance(groups, dict):
                for key, value in groups.items():
                    if isinstance(value, dict):
                        metadata_groups[str(key)] = value
            processes = metadata.get("processes")
            if isinstance(processes, dict):
                for key, value in processes.items():
                    if isinstance(value, dict):
                        metadata_processes[str(key)] = value
        rows = record.get("processes")
        if not isinstance(rows, list):
            continue
        by_pid: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            pid = str(row.get("pid") if row.get("pid") is not None else "")
            if not pid:
                continue
            by_pid[pid] = row
        if not by_pid:
            continue
        seen_timestamps += 1
        overall_stats["samples"] += 1
        group_cpu: dict[str, float] = {}
        group_mem: dict[str, float] = {}
        total_cpu = 0.0
        total_mem = 0.0
        for pid, row in by_pid.items():
            cpu = row.get("cpu")
            memory = row.get("memory")
            cpu_value = (
                float(cpu) / 100.0
                if isinstance(cpu, (int, float)) and not isinstance(cpu, bool)
                else 0.0
            )
            mem_value = (
                float(memory) if isinstance(memory, (int, float)) and not isinstance(memory, bool) else 0.0
            )
            process = metadata_processes.get(pid)
            group_id = str(process.get("groupId") or "__unattributed__") if isinstance(process, dict) else "__unattributed__"
            group_cpu[group_id] = group_cpu.get(group_id, 0.0) + cpu_value
            group_mem[group_id] = group_mem.get(group_id, 0.0) + mem_value
            total_cpu += cpu_value
            total_mem += mem_value
        for group_id, cpu_value in group_cpu.items():
            stats = group_stats.setdefault(
                group_id,
                {"samples": 0.0, "cpuSum": 0.0, "cpuPeak": 0.0, "memSum": 0.0, "memPeak": 0.0},
            )
            stats["samples"] += 1
            stats["cpuSum"] += cpu_value
            stats["cpuPeak"] = max(stats["cpuPeak"], cpu_value)
            mem_value = group_mem.get(group_id, 0.0)
            stats["memSum"] += mem_value
            stats["memPeak"] = max(stats["memPeak"], mem_value)
        overall_stats["cpuSum"] += total_cpu
        overall_stats["cpuPeak"] = max(overall_stats["cpuPeak"], total_cpu)
        overall_stats["memSum"] += total_mem
        overall_stats["memPeak"] = max(overall_stats["memPeak"], total_mem)
    samples = int(overall_stats["samples"])
    if seen_timestamps == 0 or samples == 0:
        return {"available": False, "reason": "metrics file contained no process samples"}
    groups: list[dict[str, Any]] = []
    for group_id, stats in sorted(group_stats.items()):
        definition = metadata_groups.get(group_id, {})
        group_type = str(definition.get("groupType") or "Unknown")
        group: dict[str, Any] = {
            "id": group_id,
            "groupType": group_type,
            "displayName": sanitize_text(str(definition.get("displayName") or group_id), 200),
            "samples": int(stats["samples"]),
            "averageCpuCores": round(stats["cpuSum"] / max(1, int(stats["samples"])), 3),
            "peakCpuCores": round(stats["cpuPeak"], 3),
            "averageMemoryMiB": round(stats["memSum"] / max(1, int(stats["samples"])) / 1_048_576, 2),
            "peakMemoryMiB": round(stats["memPeak"] / 1_048_576, 2),
        }
        task_ids = definition.get("taskIds")
        if isinstance(task_ids, list):
            group["taskIds"] = [str(item) for item in task_ids[:50]]
        if group_type == "Batch":
            group["taskAttribution"] = "batch"
        elif group_type == "Task":
            group["taskId"] = group_id
        groups.append(group)
    return {
        "available": True,
        "samples": samples,
        "firstTimestamp": first_ts,
        "lastTimestamp": last_ts,
        "durationSeconds": (
            round((last_ts - first_ts) / 1000, 3)
            if first_ts is not None and last_ts is not None and last_ts >= first_ts
            else None
        ),
        "averageCpuCores": round(overall_stats["cpuSum"] / samples, 3),
        "peakCpuCores": round(overall_stats["cpuPeak"], 3),
        "averageMemoryMiB": round(overall_stats["memSum"] / samples / 1_048_576, 2),
        "peakMemoryMiB": round(overall_stats["memPeak"] / 1_048_576, 2),
        "groups": groups,
    }


def parse_resource_metrics(metrics_dir: Path) -> dict[str, Any]:
    directory = Path(metrics_dir)
    files = _metrics_files(directory)
    if not files:
        return {
            "status": "unavailable",
            "reason": "No local Nx Cloud resource metrics were written (collection disabled, Nx Cloud unavailable/no-cloud, or no tasks ran).",
            "source": "nx-cloud-local-metrics",
        }
    records: list[dict[str, Any]] = []
    parse_errors = 0
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            parse_errors += 1
            continue
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if len(records) >= MAX_RESOURCE_SAMPLES:
                break
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError:
                parse_errors += 1
                continue
            if isinstance(value, dict):
                records.append(value)
        if len(records) >= MAX_RESOURCE_SAMPLES:
            break
    if parse_errors:
        return {
            "status": "invalid",
            "reason": f"{parse_errors} malformed resource metric record(s); metrics were not used.",
            "source": "nx-cloud-local-metrics",
        }
    parsed = _group_metrics(records)
    if not parsed.get("available"):
        return {
            "status": "unavailable",
            "reason": parsed.get("reason", "No resource samples available."),
            "source": "nx-cloud-local-metrics",
        }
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


def parse_junit(paths: list[Path]) -> dict[str, Any]:
    selected = [Path(path) for path in paths if Path(path).is_file()]
    if not selected:
        return {"status": "unavailable", "reason": "No JUnit XML reports were found."}
    if len(selected) > MAX_JUNIT_FILES:
        selected = selected[:MAX_JUNIT_FILES]
    total = failures = errors = skipped = 0
    duration = 0.0
    suites = 0
    invalid: list[str] = []
    for path in selected:
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError):
            invalid.append(path.name)
            continue

        if root.tag == "testsuites":
            children = root.findall("testsuite")
            nodes = children if children else [root]
        elif root.tag == "testsuite":
            nodes = [root]
        else:
            invalid.append(path.name)
            continue
        file_invalid = False
        for node in nodes:
            attrs = node.attrib
            try:
                total += int(float(attrs.get("tests", "0")))
                failures += int(float(attrs.get("failures", "0")))
                errors += int(float(attrs.get("errors", "0")))
                skipped += int(float(attrs.get("skipped", "0")))
                duration += float(attrs.get("time", "0"))
                suites += 1
            except (TypeError, ValueError):
                file_invalid = True
                break
        if file_invalid:
            invalid.append(path.name)
    valid = not invalid or (total > 0 or suites > 0)
    if not valid:
        return {
            "status": "invalid",
            "reason": f"Invalid JUnit XML: {', '.join(sorted(set(invalid))[:5])}",
        }
    if total == 0 and failures == 0 and errors == 0:
        return {
            "status": "empty",
            "reason": "JUnit XML contained zero tests.",
            "tests": 0,
            "passed": 0,
            "failed": 0,
            "skipped": skipped,
            "durationSeconds": round(duration, 3),
            "suites": suites,
            "invalidFiles": sorted(set(invalid))[:5],
        }
    passed = max(0, total - failures - errors - skipped)
    result_status = "failed" if failures + errors > 0 else "passed"
    return {
        "status": result_status,
        "tests": total,
        "passed": passed,
        "failed": failures + errors,
        "skipped": skipped,
        "durationSeconds": round(duration, 3),
        "suites": suites,
        "invalidFiles": sorted(set(invalid))[:5],
    }


def extract_nx_errors(log_text: str) -> list[str]:
    lines: list[str] = []
    for raw in sanitize_text(log_text, 20000).splitlines():
        line = raw.strip()
        if not line:
            continue
        lowered = line.lower()
        if any(
            marker in lowered
            for marker in (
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
        ):
            cleaned = sanitize_text(line, 320)
            if cleaned and cleaned not in lines:
                lines.append(cleaned)
            if len(lines) >= MAX_ERROR_LINES:
                break
    return lines


def classify_cloud_error(text: str) -> str | None:
    """Classify unambiguous Nx Cloud infrastructure failures."""
    lowered = (text or "").lower()
    quota_markers = ("credit", "quota", "billing", "payment", "usage limit", "allowance")
    if any(marker in lowered for marker in quota_markers):
        return "quota-exhausted"
    auth_markers = (
        "401",
        "403",
        "unauthorized",
        "not authorized",
        "sufficient access",
        "authentication",
        "invalid token",
        "access token",
    )
    if any(marker in lowered for marker in auth_markers):
        return "auth-failed"
    outage_markers = (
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
    if any(marker in lowered for marker in outage_markers):
        return "cloud-outage"
    return None


def load_coverage_group(
    path: Path, group_id: str, label: str
) -> dict[str, Any]:
    if not path.is_file():
        return {
            "id": group_id,
            "label": label,
            "status": "unavailable",
            "reason": "Coverage JSON summary was not produced.",
            "source": path.name,
            "reports": [],
            "totals": None,
        }
    payload, error = load_json_file(path)
    if error:
        return {
            "id": group_id,
            "label": label,
            "status": "invalid",
            "reason": f"Coverage summary is invalid JSON ({error}).",
            "source": path.name,
            "reports": [],
            "totals": None,
        }
    if not isinstance(payload, dict) or payload.get("schemaVersion") != 1:
        return {
            "id": group_id,
            "label": label,
            "status": "invalid",
            "reason": "Coverage summary has an unsupported schemaVersion.",
            "source": path.name,
            "reports": [],
            "totals": None,
        }
    reports = payload.get("reports")
    totals = payload.get("totals")
    if not isinstance(reports, list) or not isinstance(totals, dict):
        return {
            "id": group_id,
            "label": label,
            "status": "invalid",
            "reason": "Coverage summary is missing reports or totals.",
            "source": path.name,
            "reports": [],
            "totals": None,
        }
    return {
        "id": group_id,
        "label": label,
        "status": "available",
        "source": path.name,
        "reports": reports[:100],
        "totals": totals,
        "reportsTruncated": len(reports) > 100,
    }
