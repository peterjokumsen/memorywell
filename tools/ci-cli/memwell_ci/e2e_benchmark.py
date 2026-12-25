"""Measure hosted E2E serial-vs-project-parallel runs without inventing costs.

The analyzer consumes GitHub Actions run/jobs API payloads (or saved JSON
files) and optionally the canonical structured CI reports. It computes observed
wall/job durations, queued time, ceil-rounded per-job billed-minute estimates,
optional explicit-price cost estimates and test-count parity. Missing,
truncated or malformed evidence is reported as unavailable/unmeasured rather
than guessed; no rollout decision is automated.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from .validation import ValidationError, sanitize_text

SCHEMA_VERSION = 1
MAX_JOBS = 100
MAX_TEXT = 500
API_TIMEOUT_SECONDS = 60
ApiFetcher = Callable[[str], Any]


def _utc_now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def parse_timestamp(value: Any) -> dt.datetime | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValidationError("GitHub timestamp must be a string or null.")
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError as error:
        raise ValidationError(f"Invalid GitHub timestamp {value!r}.") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _duration_seconds(
    started: Any, completed: Any, *, label: str
) -> float | None:
    start = parse_timestamp(started)
    finish = parse_timestamp(completed)
    if start is None or finish is None:
        return None
    seconds = (finish - start).total_seconds()
    if seconds < 0:
        raise ValidationError(f"{label} completed before it started.")
    return round(seconds, 3)


def _billed_minute_estimate(duration: float | None) -> int | None:
    if duration is None:
        return None
    if duration <= 0:
        return 0
    return int(math.ceil(duration / 60.0))


def _job_summary(job: Any, index: int) -> dict[str, Any]:
    if not isinstance(job, dict):
        raise ValidationError(f"jobs[{index}] must be an object.")
    name = job.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValidationError(f"jobs[{index}] is missing a job name.")
    status = sanitize_text(str(job.get("status") or "unknown"), 50)
    conclusion = sanitize_text(str(job.get("conclusion") or ""), 50) or None
    skipped = conclusion == "skipped" or status == "skipped"
    external_check = (
        status == "completed" and not job.get("runner_name") and not job.get("steps")
    )
    duration = (
        None
        if skipped or external_check
        else _duration_seconds(
            job.get("started_at"),
            job.get("completed_at"),
            label=f"Job {name!r}",
        )
    )
    return {
        "id": job.get("id") if isinstance(job.get("id"), int) else None,
        "name": sanitize_text(name, MAX_TEXT),
        "status": status,
        "conclusion": conclusion,
        "runnerName": sanitize_text(str(job.get("runner_name") or ""), 200) or None,
        "externalCheck": external_check,
        "durationSeconds": duration,
        "billedMinutesEstimate": _billed_minute_estimate(duration),
    }


def _jobs_payload_list(payload: Any, label: str) -> tuple[list[Any], int | None]:
    if not isinstance(payload, dict):
        raise ValidationError(f"{label} jobs payload must be a JSON object.")
    jobs = payload.get("jobs")
    if not isinstance(jobs, list):
        raise ValidationError(f"{label} jobs payload is missing the jobs list.")
    if len(jobs) > MAX_JOBS:
        raise ValidationError(
            f"{label} jobs payload exceeds the {MAX_JOBS}-job analyzer bound."
        )
    total = payload.get("total_count")
    if total is not None and (not isinstance(total, int) or isinstance(total, bool)):
        raise ValidationError(f"{label} jobs total_count must be an integer.")
    if isinstance(total, int) and total > len(jobs):
        raise ValidationError(
            f"{label} jobs payload is truncated ({len(jobs)} of {total} jobs); "
            "save complete paginated results before benchmarking."
        )
    return jobs, total


def _run_payload_header_fields(payload: Any) -> dict[str, Any]:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValidationError("Run metadata payload must be a JSON object.")
    attempt = payload.get("run_attempt")
    return {
        "runId": str(payload.get("id") or ""),
        "runAttempt": attempt if isinstance(attempt, int) else None,
        "workflow": sanitize_text(str(payload.get("name") or ""), 200),
        "event": sanitize_text(str(payload.get("event") or ""), 100),
        "status": sanitize_text(str(payload.get("status") or ""), 50),
        "conclusion": sanitize_text(str(payload.get("conclusion") or ""), 50)
        or None,
        "headSha": sanitize_text(str(payload.get("head_sha") or ""), 40),
        "createdAt": payload.get("created_at"),
        "runStartedAt": payload.get("run_started_at"),
        "updatedAt": payload.get("updated_at"),
    }


def _run_header(
    run_payload: Any, repository: str, run_id: str
) -> dict[str, Any]:
    fields = _run_payload_header_fields(run_payload)
    resolved_id = str(fields.get("runId") or run_id)
    if not resolved_id:
        return {}
    header = {
        **fields,
        "repository": sanitize_text(repository, 200),
        "runId": sanitize_text(resolved_id, 100),
    }
    if repository:
        header["runUrl"] = (
            f"https://github.com/{repository}/actions/runs/{resolved_id}"
        )
    return header


def _run_timing_extras(run_header: dict[str, Any]) -> dict[str, Any]:
    created = parse_timestamp(run_header.get("createdAt"))
    started = parse_timestamp(run_header.get("runStartedAt"))
    updated = parse_timestamp(run_header.get("updatedAt"))
    queue = (
        round((started - created).total_seconds(), 3)
        if created is not None and started is not None
        else None
    )
    wall = (
        round((updated - started).total_seconds(), 3)
        if started is not None and updated is not None
        else None
    )
    return {"queueSeconds": queue, "runWallSeconds": wall}


def _aggregate_jobs(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    active = [
        job
        for job in jobs
        if job.get("conclusion") != "skipped"
        and job.get("status") != "skipped"
        and not job.get("externalCheck")
    ]
    durations = [
        job["durationSeconds"]
        for job in active
        if isinstance(job.get("durationSeconds"), (int, float))
    ]
    billed = [
        job["billedMinutesEstimate"]
        for job in active
        if isinstance(job.get("billedMinutesEstimate"), int)
    ]
    failed = [
        job["name"]
        for job in active
        if job.get("conclusion") not in {None, "", "success", "skipped", "neutral"}
    ]
    complete = len(durations) == len(active) and len(billed) == len(active)
    started = [parse_timestamp(job.get("started_at")) for job in active]
    completed = [parse_timestamp(job.get("completed_at")) for job in active]
    known_started = [item for item in started if item is not None]
    known_completed = [item for item in completed if item is not None]
    wall = (
        round((max(known_completed) - min(known_started)).total_seconds(), 3)
        if known_started and known_completed and complete
        else None
    )
    return {
        "jobCount": len(jobs),
        "activeJobCount": len(active),
        "skippedJobCount": sum(
            1
            for job in jobs
            if job.get("conclusion") == "skipped" or job.get("status") == "skipped"
        ),
        "externalCheckJobCount": sum(1 for job in jobs if job.get("externalCheck")),
        "completedJobCount": sum(
            1 for job in active if job.get("conclusion") not in {None, ""}
        ),
        "failedJobs": failed,
        "summedJobSeconds": round(sum(durations), 3) if complete else None,
        "billedMinutesEstimate": sum(billed) if complete else None,
        "jobsWallSeconds": wall,
        "allJobsComplete": complete,
    }


def _dispatch_queue_seconds(
    run_header: dict[str, Any], jobs: list[dict[str, Any]]
) -> float | None:
    created = parse_timestamp(run_header.get("createdAt"))
    starts = [
        parse_timestamp(job.get("started_at"))
        for job in jobs
        if job.get("conclusion") != "skipped"
        and job.get("status") != "skipped"
        and not job.get("externalCheck")
    ]
    known = [item for item in starts if item is not None]
    if created is None or not known:
        return None
    return round((min(known) - created).total_seconds(), 3)


def summarize_run(
    jobs_payload: Any,
    run_payload: Any = None,
    *,
    repository: str = "",
    run_id: str = "",
) -> dict[str, Any]:
    raw_jobs, total = _jobs_payload_list(jobs_payload, "run")
    jobs: list[dict[str, Any]] = []
    for index, job in enumerate(raw_jobs):
        summary_job = _job_summary(job, index)
        summary_job["started_at"] = job.get("started_at")
        summary_job["completed_at"] = job.get("completed_at")
        jobs.append(summary_job)
    header = _run_header(run_payload, repository, run_id)
    extras = _run_timing_extras(header)
    dispatch_queue = _dispatch_queue_seconds(header, jobs)
    summary = {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": _utc_now(),
        "run": header,
        "jobs": [
            {key: value for key, value in job.items() if key not in {"started_at", "completed_at"}}
            for job in jobs
        ],
        "jobsReportedTotal": total if total is not None else len(raw_jobs),
        **extras,
        "dispatchQueueSeconds": dispatch_queue,
        **_aggregate_jobs(jobs),
    }
    if run_payload is not None:
        summary["run"]["conclusion"] = header.get("conclusion")
    return summary


def _report_tests(payload: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValidationError("Structured report must be a JSON object.")
    evidence = payload.get("evidence")
    tests = evidence.get("tests") if isinstance(evidence, dict) else None
    if tests is None and payload.get("producer") in {"web-e2e", "bff-e2e"}:
        tests = []
    if not isinstance(tests, list):
        raise ValidationError("Structured report is missing test evidence.")
    selected: dict[str, dict[str, Any]] = {}
    for item in tests:
        if not isinstance(item, dict):
            continue
        producer = item.get("producer") or (
            payload.get("producer") if payload.get("producer") in {"web-e2e", "bff-e2e"} else ""
        )
        if producer not in {"web-e2e", "bff-e2e"}:
            continue
        selected[str(producer)] = {
            "status": item.get("status"),
            "total": item.get("total"),
            "passed": item.get("passed"),
            "failed": item.get("failed"),
            "skipped": item.get("skipped"),
            "projects": [
                {
                    "project": project.get("project"),
                    "status": project.get("status"),
                    "total": project.get("total"),
                    "passed": project.get("passed"),
                    "failed": project.get("failed"),
                    "skipped": project.get("skipped"),
                }
                for project in (item.get("projects") or [])
                if isinstance(project, dict)
            ],
        }
    return selected


def compare_test_reports(serial: Any, parallel: Any) -> dict[str, Any]:
    serial_tests = _report_tests(serial)
    parallel_tests = _report_tests(parallel)
    differences: list[str] = []
    for producer in sorted(set(serial_tests) | set(parallel_tests)):
        if producer not in serial_tests:
            differences.append(f"{producer}: missing in serial report")
            continue
        if producer not in parallel_tests:
            differences.append(f"{producer}: missing in parallel report")
            continue
        if serial_tests[producer] != parallel_tests[producer]:
            differences.append(f"{producer}: test counts/project breakdown differ")
    return {
        "available": True,
        "matches": not differences,
        "serialTests": serial_tests,
        "parallelTests": parallel_tests,
        "differences": differences,
    }


def _unavailable_parity(reason: str) -> dict[str, Any]:
    return {
        "available": False,
        "matches": None,
        "serialTests": {},
        "parallelTests": {},
        "differences": [],
        "reason": reason,
    }


def _safe_delta(left: float | int | None, right: float | int | None) -> float | int | None:
    if left is None or right is None:
        return None
    return round(right - left, 3) if isinstance(left, float) or isinstance(right, float) else right - left


def _percent_delta(serial: float | None, parallel: float | None) -> float | None:
    if serial is None or parallel is None or serial <= 0:
        return None
    return round((parallel - serial) / serial * 100.0, 2)


def _cost_summary(
    serial: dict[str, Any],
    parallel: dict[str, Any],
    price_per_minute: float | None,
) -> dict[str, Any]:
    if price_per_minute is None:
        return {
            "status": "unavailable",
            "reason": "No --price-per-minute supplied; provider billing/included-minute allowance is not inferred.",
            "pricePerMinuteUsd": None,
            "serialEstimateUsd": None,
            "parallelEstimateUsd": None,
            "deltaEstimateUsd": None,
        }
    if price_per_minute < 0:
        raise ValidationError("--price-per-minute must be non-negative.")
    serial_minutes = serial.get("billedMinutesEstimate")
    parallel_minutes = parallel.get("billedMinutesEstimate")
    if not isinstance(serial_minutes, int) or not isinstance(parallel_minutes, int):
        return {
            "status": "unavailable",
            "reason": "Billed-minute estimate unavailable because job timings are incomplete.",
            "pricePerMinuteUsd": price_per_minute,
            "serialEstimateUsd": None,
            "parallelEstimateUsd": None,
            "deltaEstimateUsd": None,
        }
    serial_cost = round(serial_minutes * price_per_minute, 2)
    parallel_cost = round(parallel_minutes * price_per_minute, 2)
    return {
        "status": "estimate",
        "basis": "Ceil-rounded per-job durations multiplied by explicit --price-per-minute; excludes storage/artifact/queue billing and free allowances.",
        "pricePerMinuteUsd": price_per_minute,
        "serialEstimateUsd": serial_cost,
        "parallelEstimateUsd": parallel_cost,
        "deltaEstimateUsd": round(parallel_cost - serial_cost, 2),
    }


def compare_runs(
    serial: dict[str, Any],
    parallel: dict[str, Any],
    *,
    price_per_minute: float | None = None,
    serial_report: Any = None,
    parallel_report: Any = None,
) -> dict[str, Any]:
    serial_run_wall = serial.get("runWallSeconds")
    parallel_run_wall = parallel.get("runWallSeconds")
    serial_wall = (
        serial.get("jobsWallSeconds")
        if serial.get("jobsWallSeconds") is not None
        else serial_run_wall
    )
    parallel_wall = (
        parallel.get("jobsWallSeconds")
        if parallel.get("jobsWallSeconds") is not None
        else parallel_run_wall
    )
    if serial_report is None or parallel_report is None:
        parity = _unavailable_parity(
            "Both --serial-report and --parallel-report are required to compare test parity."
        )
    else:
        parity = compare_test_reports(serial_report, parallel_report)
    comparable = bool(
        serial.get("allJobsComplete")
        and parallel.get("allJobsComplete")
        and not serial.get("failedJobs")
        and not parallel.get("failedJobs")
    )
    return {
        "serial": serial,
        "parallel": parallel,
        "comparison": {
            "comparable": comparable,
            "reason": ""
            if comparable
            else "One or more jobs are incomplete, missing timestamps or failed; measurements are not a clean A/B comparison.",
            "serialWallSeconds": serial_wall,
            "parallelWallSeconds": parallel_wall,
            "deltaWallSeconds": _safe_delta(serial_wall, parallel_wall),
            "deltaWallPercent": _percent_delta(serial_wall, parallel_wall),
            "deltaRunWallSeconds": _safe_delta(serial_run_wall, parallel_run_wall),
            "deltaSummedJobSeconds": _safe_delta(
                serial.get("summedJobSeconds"), parallel.get("summedJobSeconds")
            ),
            "deltaBilledMinutesEstimate": _safe_delta(
                serial.get("billedMinutesEstimate"),
                parallel.get("billedMinutesEstimate"),
            ),
            "deltaQueueSeconds": _safe_delta(
                serial.get("queueSeconds"), parallel.get("queueSeconds")
            ),
            "deltaDispatchQueueSeconds": _safe_delta(
                serial.get("dispatchQueueSeconds"),
                parallel.get("dispatchQueueSeconds"),
            ),
            "cost": _cost_summary(serial, parallel, price_per_minute),
            "testParity": parity,
        },
        "parity": parity,
    }


def _default_api_fetcher(path: str) -> Any:
    try:
        completed = subprocess.run(
            ["gh", "api", path],
            capture_output=True,
            text=True,
            timeout=API_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValidationError(f"gh api failed for {path}: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "unknown error"
        raise ValidationError(
            f"gh api failed for {path}: {sanitize_text(detail, 400)}"
        )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise ValidationError(f"gh api returned malformed JSON for {path}: {error}") from error


def _load_json_file(path: str, label: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValidationError(f"Could not read {label} {path}: {error}") from error


def _fetch_jobs_payload(
    repository: str, run_id: str, api: ApiFetcher
) -> dict[str, Any]:
    if not repository or "/" not in repository:
        raise ValidationError("Live benchmark fetch requires --repository owner/repo.")
    if not run_id.isdigit():
        raise ValidationError("Live benchmark fetch requires numeric --serial-run/--parallel-run.")
    all_jobs: list[Any] = []
    total = None
    for page in range(1, 11):
        path = (
            f"repos/{repository}/actions/runs/{run_id}/jobs"
            f"?per_page=100&filter=all&page={page}"
        )
        payload = api(path)
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise ValidationError(f"Jobs API response for run {run_id} is malformed.")
        all_jobs.extend(payload["jobs"])
        total = payload.get("total_count", total)
        if len(all_jobs) >= int(total or 0) or not payload["jobs"]:
            break
    return {"total_count": total or len(all_jobs), "jobs": all_jobs}


def _load_run_evidence(
    *,
    jobs_file: str,
    run_file: str,
    repository: str,
    run_id: str,
    api_fetcher: ApiFetcher,
) -> tuple[Any, Any]:
    if jobs_file:
        jobs_payload = _load_json_file(jobs_file, "jobs JSON")
    else:
        jobs_payload = _fetch_jobs_payload(repository, run_id, api_fetcher)
    if run_file:
        run_payload = _load_json_file(run_file, "run JSON")
    elif not jobs_file and run_id:
        run_payload = api_fetcher(
            f"repos/{repository}/actions/runs/{run_id}"
        )
    else:
        run_payload = None
    return jobs_payload, run_payload


def _format_seconds(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.1f}s"
    return "unavailable"


def _format_minutes(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return "unavailable"


def _run_links(summary: dict[str, Any]) -> str:
    url = summary.get("run", {}).get("runUrl")
    return f"[run]({url})" if isinstance(url, str) and url else "run unavailable"


def render_markdown(result: dict[str, Any]) -> str:
    serial = result["serial"]
    parallel = result["parallel"]
    comparison = result["comparison"]
    parity = result["parity"]
    cost = comparison["cost"]
    lines = [
        "## E2E serial vs project-parallel benchmark evidence",
        "",
        "| Metric | Serial | Parallel | Delta |",
        "| --- | --- | --- | --- |",
        f"| Run | {_run_links(serial)} | {_run_links(parallel)} | — |",
        f"| Active wall (jobs) | {_format_seconds(serial.get('jobsWallSeconds'))} | {_format_seconds(parallel.get('jobsWallSeconds'))} | {_format_seconds(comparison.get('deltaWallSeconds'))} |",
        f"| Run wall | {_format_seconds(serial.get('runWallSeconds'))} | {_format_seconds(parallel.get('runWallSeconds'))} | {_format_seconds(comparison.get('deltaRunWallSeconds'))} |",
        f"| Dispatch queue | {_format_seconds(serial.get('dispatchQueueSeconds'))} | {_format_seconds(parallel.get('dispatchQueueSeconds'))} | {_format_seconds(comparison.get('deltaDispatchQueueSeconds'))} |",
        f"| Queued | {_format_seconds(serial.get('queueSeconds'))} | {_format_seconds(parallel.get('queueSeconds'))} | {_format_seconds(comparison.get('deltaQueueSeconds'))} |",
        f"| Summed job time | {_format_seconds(serial.get('summedJobSeconds'))} | {_format_seconds(parallel.get('summedJobSeconds'))} | {_format_seconds(comparison.get('deltaSummedJobSeconds'))} |",
        f"| Billed minutes estimate | {_format_minutes(serial.get('billedMinutesEstimate'))} | {_format_minutes(parallel.get('billedMinutesEstimate'))} | {comparison.get('deltaBilledMinutesEstimate') if comparison.get('deltaBilledMinutesEstimate') is not None else 'unavailable'} |",
        f"| Failed jobs | {len(serial.get('failedJobs') or [])} | {len(parallel.get('failedJobs') or [])} | — |",
        "",
        f"- Comparable clean A/B: **{'yes' if comparison['comparable'] else 'no'}**"
        + (f" ({comparison['reason']})" if comparison.get("reason") else ""),
        f"- Test parity: **{'available' if parity['available'] else 'unavailable'}**"
        + (
            f" — matches={parity['matches']}"
            if parity["available"]
            else f" — {parity.get('reason', '')}"
        ),
        "- Billed minutes are ceil-rounded per-job estimates from timestamps, not an invoice.",
    ]
    if cost["status"] == "estimate":
        lines.append(
            f"- Cost estimate at ${cost['pricePerMinuteUsd']}/min: serial ${cost['serialEstimateUsd']}, "
            f"parallel ${cost['parallelEstimateUsd']}, delta ${cost['deltaEstimateUsd']} ({cost['basis']})"
        )
    else:
        lines.append(f"- Cost estimate: unavailable — {cost['reason']}")
    if parity["available"]:
        for difference in parity.get("differences", []):
            lines.append(f"  - Parity difference: {difference}")
    lines.append("")
    return "\n".join(lines)


def analyze(
    *,
    serial_jobs: Any,
    parallel_jobs: Any,
    serial_run: Any = None,
    parallel_run: Any = None,
    repository: str = "",
    serial_run_id: str = "",
    parallel_run_id: str = "",
    price_per_minute: float | None = None,
    serial_report: Any = None,
    parallel_report: Any = None,
) -> dict[str, Any]:
    serial = summarize_run(
        serial_jobs,
        serial_run,
        repository=repository,
        run_id=serial_run_id,
    )
    parallel = summarize_run(
        parallel_jobs,
        parallel_run,
        repository=repository,
        run_id=parallel_run_id,
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": _utc_now(),
        **compare_runs(
            serial,
            parallel,
            price_per_minute=price_per_minute,
            serial_report=serial_report,
            parallel_report=parallel_report,
        ),
    }


def _cmd_benchmark(args: argparse.Namespace) -> int:
    try:
        serial_jobs, serial_run = _load_run_evidence(
            jobs_file=args.serial_jobs_json,
            run_file=args.serial_run_json,
            repository=args.repository,
            run_id=args.serial_run,
            api_fetcher=_default_api_fetcher,
        )
        parallel_jobs, parallel_run = _load_run_evidence(
            jobs_file=args.parallel_jobs_json,
            run_file=args.parallel_run_json,
            repository=args.repository,
            run_id=args.parallel_run,
            api_fetcher=_default_api_fetcher,
        )
        serial_report = (
            _load_json_file(args.serial_report, "serial report")
            if args.serial_report
            else None
        )
        parallel_report = (
            _load_json_file(args.parallel_report, "parallel report")
            if args.parallel_report
            else None
        )
        result = analyze(
            serial_jobs=serial_jobs,
            parallel_jobs=parallel_jobs,
            serial_run=serial_run,
            parallel_run=parallel_run,
            repository=args.repository,
            serial_run_id=args.serial_run,
            parallel_run_id=args.parallel_run,
            price_per_minute=args.price_per_minute,
            serial_report=serial_report,
            parallel_report=parallel_report,
        )
    except ValidationError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        f"{json.dumps(result, indent=2, sort_keys=True)}\n", encoding="utf-8"
    )
    markdown = render_markdown(result)
    if args.markdown:
        markdown_path = Path(args.markdown)
        markdown_path.parent.mkdir(parents=True, exist_ok=True)
        markdown_path.write_text(markdown, encoding="utf-8")
    print(markdown, end="")
    return 0


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "e2e-benchmark",
        help="Measure hosted E2E serial/project-parallel runs and cost estimates from GitHub Actions data",
    )
    parser.add_argument("--serial-run", default="")
    parser.add_argument("--parallel-run", default="")
    parser.add_argument("--serial-jobs-json", default="")
    parser.add_argument("--parallel-jobs-json", default="")
    parser.add_argument("--serial-run-json", default="")
    parser.add_argument("--parallel-run-json", default="")
    parser.add_argument("--serial-report", default="")
    parser.add_argument("--parallel-report", default="")
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--price-per-minute", type=float, default=None)
    parser.add_argument("--output", default="ci-reports/e2e-benchmark.json")
    parser.add_argument("--markdown", default="")
    parser.set_defaults(func=_cmd_benchmark)
