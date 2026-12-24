"""Reproducible local parallelism benchmarks for unified Nx validation.

Records measured wall time, Nx run duration, task/cache counts, critical path,
observed task timeline/concurrency and host CPU/memory constraints for cold and
warm validation at several parallelism levels. Never invents metrics when Nx
metadata is unavailable.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from . import distributed, evidence
from .validation import ValidationError, sanitize_text

DEFAULT_PARALLELS = "3,4,6"
DEFAULT_TEMPERATURES = "cold,warm"
DEFAULT_TARGETS = "lint,build,format:check,test:coverage"
MAX_PARALLEL = 32
DEFAULT_REPORT_ROOT = "ci-reports/parallel-benchmark"
DEFAULT_OUTPUT = "ci-reports/parallel-benchmark.json"
SUMMARY_FIELDS = (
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
    "cacheHitRatePercent",
)


def parse_parallels(raw: str) -> list[int]:
    values = [item.strip() for item in str(raw or "").replace(" ", ",").split(",")]
    try:
        selected = [int(item) for item in values if item]
    except ValueError as error:
        raise ValidationError(f"Invalid parallelism value(s): {raw!r}") from error
    _validate_parallel_values(selected)
    return selected


def _validate_parallel_values(selected: list[int]) -> None:
    if not selected:
        raise ValidationError("At least one parallelism value is required.")
    if any(value < 1 or value > MAX_PARALLEL for value in selected):
        raise ValidationError(
            f"Parallelism values must be between 1 and {MAX_PARALLEL}."
        )
    if len(set(selected)) != len(selected):
        raise ValidationError("Parallelism values must be unique.")


def parse_temperatures(raw: str) -> list[str]:
    values = [item.strip().lower() for item in str(raw or "").split(",") if item.strip()]
    if not values:
        raise ValidationError("At least one temperature (cold or warm) is required.")
    invalid = [value for value in values if value not in {"cold", "warm"}]
    if invalid:
        raise ValidationError(f"Unsupported temperature value(s): {', '.join(invalid)}")
    if len(set(values)) != len(values):
        raise ValidationError("Temperature values must be unique.")
    return values


def _parse_cpu_part(part: str) -> set[int]:
    if "-" not in part:
        value = int(part)
        if value < 0:
            raise ValueError("negative CPU index")
        return {value}
    start_text, end_text = part.split("-", 1)
    start, end = int(start_text), int(end_text)
    if start < 0 or end < start:
        raise ValueError("invalid CPU range")
    return set(range(start, end + 1))


def parse_cpu_set(raw: str) -> set[int] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    cpus: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            cpus.update(_parse_cpu_part(part))
        except ValueError as error:
            raise ValidationError(f"Invalid CPU set value: {raw!r}") from error
    if not cpus:
        raise ValidationError("CPU set cannot be empty.")
    return cpus


def _memory_total_mib() -> float | None:
    try:
        lines = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return round(int(parts[1]) / 1024.0, 1)
    return None


def _affinity_count() -> int | None:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return None


def _child_max_rss_kib() -> int | None:
    try:
        import resource

        value = int(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        return value if value > 0 else None
    except (ImportError, OSError, ValueError):
        return None


def _system_snapshot(pinned: set[int] | None) -> dict[str, Any]:
    return {
        "cpuCount": os.cpu_count(),
        "affinityCount": _affinity_count(),
        "pinnedCpus": sorted(pinned) if pinned else None,
        "memoryTotalMiB": _memory_total_mib(),
    }


def _copy_run_json(cache_dir: Path, report_dir: Path) -> None:
    candidate = cache_dir / "run.json"
    if not candidate.is_file():
        return
    try:
        shutil.copyfile(candidate, report_dir / "nx-run.json")
    except OSError:
        return


def summarize_report_dir(report_dir: Path, cacheability: dict[str, Any]) -> dict[str, Any]:
    invocation = evidence.collect_nx_invocation(
        report_dir,
        cacheability,
        invocation_id="parallel-benchmark",
        log_path=report_dir / "nx-output.log",
        auto_discover=False,
    )
    available = bool(invocation.get("available"))
    summary = invocation.get("summary") if available and isinstance(invocation.get("summary"), dict) else {}
    counts = {
        field: summary.get(field) if available else None for field in SUMMARY_FIELDS
    }
    return {
        "taskMetadataAvailable": available,
        "unavailableReason": invocation.get("unavailableReason"),
        "counts": counts,
        "criticalPath": invocation.get("criticalPath"),
        "timeline": invocation.get("timeline"),
        "nxDurationSeconds": invocation.get("durationSeconds"),
        "command": invocation.get("command"),
    }


def _apply_affinity(cpus: set[int] | None) -> set[int] | None:
    if not cpus:
        return None
    try:
        previous = set(os.sched_getaffinity(0))
        os.sched_setaffinity(0, cpus)
        return previous
    except (AttributeError, OSError):
        return None


def _restore_affinity(previous: set[int] | None) -> None:
    if not previous:
        return
    try:
        os.sched_setaffinity(0, previous)
    except (AttributeError, OSError):
        return


def run_case(
    *,
    parallel: int,
    temperature: str,
    mode: str,
    base: str,
    head: str,
    targets: list[str],
    report_dir: Path,
    cache_dir: Path,
    cpus: set[int] | None,
    root: Path,
    validate: Callable[..., dict[str, Any]] = distributed.run_nx_validate,
    measure: bool = True,
) -> dict[str, Any]:
    report_dir = Path(report_dir)
    cache_dir = Path(cache_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["NX_NO_CLOUD"] = "true"
    env["NX_CACHE_DIRECTORY"] = str(cache_dir.resolve())
    env["NX_PARALLEL"] = str(parallel)
    system = _system_snapshot(cpus)
    previous_affinity = _apply_affinity(cpus)
    started = time.perf_counter()
    captured = io.StringIO()
    error: str | None = None
    try:
        with contextlib.redirect_stdout(captured):
            meta = validate(
                mode=mode,
                base=base,
                head=head,
                targets=targets,
                parallel=parallel,
                report_dir=report_dir,
                root=root,
                env=env,
                distribute=False,
                fresh=temperature == "cold",
                no_cloud=True,
            )
    except Exception as caught:  # noqa: BLE001 - benchmark must report failures
        meta = {"exitCode": 1, "executionMode": "unknown"}
        error = sanitize_text(str(caught), 300)
    finally:
        _restore_affinity(previous_affinity)
    wall = round(time.perf_counter() - started, 3)
    _copy_run_json(cache_dir, report_dir)
    cacheability = evidence.load_cacheability(root)
    summary = summarize_report_dir(report_dir, cacheability)
    system["maxChildRssKiB"] = _child_max_rss_kib()
    system["memoryBasis"] = (
        "resource.getrusage(RUSAGE_CHILDREN).ru_maxrss (maximum observed child RSS)"
    )
    result = {
        "parallel": parallel,
        "temperature": temperature,
        "mode": mode,
        "targets": list(targets),
        "measured": measure,
        "exitCode": meta.get("exitCode"),
        "wallSeconds": wall,
        "executionMode": meta.get("executionMode"),
        "cloudState": meta.get("cloudState"),
        "fallback": meta.get("fallback"),
        "criticalPath": summary["criticalPath"],
        "timeline": summary["timeline"],
        "nxDurationSeconds": summary["nxDurationSeconds"],
        "taskMetadataAvailable": summary["taskMetadataAvailable"],
        "unavailableReason": summary["unavailableReason"],
        "counts": summary["counts"],
        "command": summary["command"],
        "error": error,
        "system": system,
        "reportDir": str(report_dir),
    }
    return result


def _needs_warmup(cache_dir: Path) -> bool:
    if not cache_dir.is_dir():
        return True
    return not any(item.is_dir() for item in cache_dir.iterdir())


def run_matrix(
    *,
    parallels: list[int],
    temperatures: list[str],
    mode: str,
    base: str,
    head: str,
    targets: list[str],
    report_root: Path,
    cache_dir: Path,
    cpus: set[int] | None,
    root: Path,
    validate: Callable[..., dict[str, Any]] = distributed.run_nx_validate,
    warmup: bool = True,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if "warm" in temperatures and warmup and _needs_warmup(cache_dir):
        run_case(
            parallel=parallels[0],
            temperature="warm",
            mode=mode,
            base=base,
            head=head,
            targets=targets,
            report_dir=report_root / "warmup",
            cache_dir=cache_dir,
            cpus=cpus,
            root=root,
            validate=validate,
            measure=False,
        )
    for temperature in temperatures:
        for parallel in parallels:
            results.append(
                run_case(
                    parallel=parallel,
                    temperature=temperature,
                    mode=mode,
                    base=base,
                    head=head,
                    targets=targets,
                    report_dir=report_root / f"p{parallel}-{temperature}",
                    cache_dir=cache_dir,
                    cpus=cpus,
                    root=root,
                    validate=validate,
                )
            )
    return results


def _fmt_seconds(value: Any) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
        return "unavailable"
    return f"{float(value):.3f}s"


def _fmt_count(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return str(value)
    return "unavailable"


def _cache_cell(counts: dict[str, Any]) -> str:
    local = counts.get("localCacheHits")
    remote = counts.get("remoteCacheHits")
    misses = counts.get("cacheMisses")
    non_cacheable = counts.get("nonCacheable")
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in (local, remote, misses, non_cacheable)):
        return "unavailable"
    return f"{local + remote} hit / {misses} miss / {non_cacheable} n/a"


def _rate_cell(counts: dict[str, Any]) -> str:
    rate = counts.get("cacheHitRatePercent")
    if not isinstance(rate, (int, float)) or isinstance(rate, bool):
        return "unavailable"
    return f"{float(rate):.1f}%"


def _critical_cell(critical: Any) -> str:
    if not isinstance(critical, dict) or critical.get("status") != "available":
        return "unavailable"
    basis = critical.get("basis") or "unknown"
    return f"{_fmt_seconds(critical.get('durationSeconds'))} ({basis})"


def _peak_concurrency(timeline: Any) -> str:
    if not isinstance(timeline, dict) or timeline.get("status") != "available":
        return "unavailable"
    return _fmt_count(timeline.get("peakConcurrency"))


def _exit_cell(value: Any) -> str:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return "failed"
    return "0" if value == 0 else f"failed ({value})"


def render_results(results: list[dict[str, Any]]) -> str:
    lines = [
        "| Parallel | Temp | Wall | Nx duration | Tasks | Cache | Hit rate | Critical path | Peak conc | Exit |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        if item.get("measured") is False:
            continue
        counts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
        lines.append(
            "| "
            + " | ".join(
                [
                    _fmt_count(item.get("parallel")),
                    sanitize_text(str(item.get("temperature") or "unknown"), 20),
                    _fmt_seconds(item.get("wallSeconds")),
                    _fmt_seconds(item.get("nxDurationSeconds")),
                    _fmt_count(counts.get("total")),
                    _cache_cell(counts),
                    _rate_cell(counts),
                    _critical_cell(item.get("criticalPath")),
                    _peak_concurrency(item.get("timeline")),
                    _exit_cell(item.get("exitCode")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _cmd_benchmark(args: argparse.Namespace) -> int:
    parallels = parse_parallels(args.parallels)
    temperatures = parse_temperatures(args.temperatures)
    cpus = parse_cpu_set(args.cpus)
    targets = [item.strip() for item in str(args.targets).split(",") if item.strip()]
    if not targets:
        raise ValidationError("At least one Nx target is required.")
    if args.mode == "affected" and (not args.base or not args.head):
        raise ValidationError("Affected benchmark mode requires --base and --head.")
    report_root = Path(args.report_root)
    cache_dir = Path(args.cache_dir) if args.cache_dir else report_root / "nx-cache"
    root = Path.cwd().resolve()
    results = run_matrix(
        parallels=parallels,
        temperatures=temperatures,
        mode=args.mode,
        base=args.base,
        head=args.head,
        targets=targets,
        report_root=report_root,
        cache_dir=cache_dir,
        cpus=cpus,
        root=root,
        warmup=not args.no_warmup,
    )
    payload = {
        "schemaVersion": 1,
        "generatedAt": dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "mode": args.mode,
        "base": args.base,
        "head": args.head,
        "targets": targets,
        "parallels": parallels,
        "temperatures": temperatures,
        "cpus": sorted(cpus) if cpus else None,
        "system": _system_snapshot(cpus),
        "results": results,
    }
    _write_json(Path(args.output), payload)
    print(render_results(results), end="")
    print(f"Wrote benchmark evidence to {args.output}")
    failed = [item for item in results if item.get("measured") is not False and item.get("exitCode") not in (0, None)]
    return 1 if failed else 0


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "benchmark-parallel",
        help="Benchmark unified Nx validation at 3/4/6 parallelism with cold/warm cache",
    )
    parser.add_argument("--parallels", default=DEFAULT_PARALLELS)
    parser.add_argument("--temperatures", default=DEFAULT_TEMPERATURES)
    parser.add_argument("--mode", choices=("affected", "full"), default="full")
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--targets", default=DEFAULT_TARGETS)
    parser.add_argument("--cpus", default="", help="CPU set to pin (e.g. 0-3)")
    parser.add_argument("--report-root", default=DEFAULT_REPORT_ROOT)
    parser.add_argument("--cache-dir", default="")
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--no-warmup", action="store_true")
    parser.set_defaults(func=_cmd_benchmark)
