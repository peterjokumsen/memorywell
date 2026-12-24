"""Agent-driven PR validation, CI failure diagnostics and attempt accounting.

The implementing agent remains responsible for its pull request until required CI
checks and the SonarCloud quality gate pass on the latest candidate commit.
These commands wrap the blocking ``gh pr checks --watch --fail-fast`` command,
collect actionable failure logs, and persist the per-PR three-attempt limit
across commits and session handovers. They use only the existing ``gh`` CLI
authentication and require no new secrets, Apps or workflow automation.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Iterator

DEFAULT_TIMEOUT_SECONDS = 1800
DEFAULT_REGISTRATION_GRACE_SECONDS = 1800
DEFAULT_REGISTRATION_INTERVAL_SECONDS = 5
DEFAULT_LOG_CHARS = 6000
DEFAULT_TOTAL_LOG_CHARS = 24000
MAX_ATTEMPTS = 3
DEFAULT_REQUIRED_CHECKS = ("Required", "SonarCloud Code Analysis")
PR_VIEW_FIELDS = (
    "number,url,state,isDraft,headRefName,headRefOid,"
    "baseRefName,baseRefOid,statusCheckRollup"
)
CHECK_FIELDS = "name,bucket,state,link,description,workflow,event"
ATTEMPTS_SCHEMA_VERSION = 1
ACTIONS_LINK_RE = re.compile(r"/actions/runs/(\d+)(?:/job/(\d+))?")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
OUTCOME_RE = re.compile(r"^[a-z0-9-]{1,32}$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
PEM_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
SECRET_PATTERNS = (
    re.compile(r"(?i)bearer\s+[a-z0-9._~/+-]+=*"),
    re.compile(r"\b(?:ghs|ghp|gho|ghu|ghr)_[a-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_\w{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(
        r"(?i)\b(token|password|passwd|secret|api[_-]?key|authorization)"
        r"(\s*[:=]\s*)([^\s,;]+)"
    ),
)
ERROR_LINE_RE = re.compile(
    r"(?i)(::error::|##\[error\]|error:|failed|failure|assertion|"
    r"expected|received|fatal|exit code|timed out)"
)


class ValidationError(RuntimeError):
    """Expected CLI/validation failure with a stable process exit code."""

    exit_code = 2


class PrClosedError(ValidationError):
    exit_code = 3


class StaleHeadError(ValidationError):
    exit_code = 4


class BaseChangedError(ValidationError):
    exit_code = 5


class ChecksNotRegisteredError(ValidationError):
    exit_code = 6


class AttemptLimitError(ValidationError):
    exit_code = 7


class WatchTimeoutError(ValidationError):
    exit_code = 124


class CancelledError(ValidationError):
    exit_code = 130


@dataclasses.dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


GhRunner = Callable[[list[str], int | None], CommandResult]


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_text(text: str, max_chars: int = 0) -> str:
    cleaned = ANSI_RE.sub("", text or "")
    cleaned = PEM_RE.sub("[REDACTED_PRIVATE_KEY]", cleaned)
    for pattern in SECRET_PATTERNS:
        if pattern.groups >= 3:
            cleaned = pattern.sub(lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    cleaned = CONTROL_RE.sub("", cleaned).replace("\r\n", "\n").replace("\r", "\n")
    if max_chars > 0 and len(cleaned) > max_chars:
        marker = "\n...[truncated]...\n"
        remaining = max_chars - len(marker)
        if remaining > 2:
            head = remaining * 2 // 3
            tail = remaining - head
            suffix = cleaned[-tail:] if tail > 0 else ""
            cleaned = f"{cleaned[:head]}{marker}{suffix}"
        else:
            cleaned = cleaned[:max_chars]
    return cleaned.strip()


def _decode(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value


def run_command(args: list[str], timeout: float | None = None) -> CommandResult:
    try:
        completed = subprocess.run(args, capture_output=True, text=True, check=False, timeout=timeout)
    except FileNotFoundError as error:
        raise ValidationError(f"Required command not found: {args[0]}") from error
    except subprocess.TimeoutExpired as error:
        return CommandResult(124, _decode(error.stdout), _decode(error.stderr))
    return CommandResult(completed.returncode, completed.stdout or "", completed.stderr or "")


def run_gh(args: list[str], timeout: int | None = None) -> CommandResult:
    return run_command(["gh", *args], timeout)


def _repo_args(repo: str | None) -> list[str]:
    return ["--repo", repo] if repo else []


def _parse_json(result: CommandResult, context: str) -> Any:
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ValidationError(f"{context} returned invalid JSON: {sanitize_text(result.stderr, 300)}") from error


def pr_snapshot(
    runner: GhRunner, pr: int, repo: str | None = None, timeout: int = 60
) -> dict[str, Any]:
    args = [
        "pr",
        "view",
        str(pr),
        "--json",
        PR_VIEW_FIELDS,
        *_repo_args(repo),
    ]
    result = runner(args, timeout)
    if result.returncode != 0:
        detail = sanitize_text(result.stderr or result.stdout, 300)
        raise ValidationError(f"gh pr view failed for PR #{pr}: {detail}")
    payload = _parse_json(result, "gh pr view")
    return payload if isinstance(payload, dict) else {}


def _ensure_open(snapshot: dict[str, Any]) -> None:
    if str(snapshot.get("state") or "").upper() != "OPEN":
        raise PrClosedError(f"PR is not open (state: {snapshot.get('state') or 'unknown'})")


def _check_candidate(before: dict[str, Any], after: dict[str, Any]) -> None:
    _ensure_open(after)
    if str(after.get("headRefOid") or "") != str(before.get("headRefOid") or ""):
        raise StaleHeadError(
            f"PR head moved from {str(before.get('headRefOid') or '')[:12]} "
            f"to {str(after.get('headRefOid') or '')[:12]}; revalidate the latest candidate"
        )
    if (
        str(after.get("baseRefName") or "") != str(before.get("baseRefName") or "")
        or str(after.get("baseRefOid") or "") != str(before.get("baseRefOid") or "")
    ):
        raise BaseChangedError(
            "PR base branch/commit changed; restack or retarget validation for the current base"
        )


def list_checks(
    runner: GhRunner,
    pr: int,
    repo: str | None = None,
    required_only: bool = False,
    timeout: int = 60,
) -> list[dict[str, Any]]:
    args = [
        "pr",
        "checks",
        str(pr),
        *_repo_args(repo),
        "--json",
        CHECK_FIELDS,
    ]
    if required_only:
        args.append("--required")
    result = runner(args, timeout)
    stdout = result.stdout.strip()
    if not stdout:
        if result.returncode == 0 or "no checks" in (result.stderr or "").lower():
            return []
        raise ValidationError(
            f"gh pr checks failed for PR #{pr}: {sanitize_text(result.stderr or result.stdout, 300)}"
        )
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as error:
        raise ValidationError("gh pr checks returned invalid JSON") from error
    if not isinstance(payload, list):
        raise ValidationError("gh pr checks returned an unexpected payload")
    return [item for item in payload if isinstance(item, dict)]


def _required_names(require_checks: tuple[str, ...]) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    for raw in (*DEFAULT_REQUIRED_CHECKS, *require_checks):
        name = raw.strip()
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        names.append(name)
    return tuple(names)


def _missing_required(checks: list[dict[str, Any]], required: tuple[str, ...]) -> list[str]:
    names = {str(item.get("name") or "").casefold() for item in checks}
    return [name for name in required if name.casefold() not in names]


def _check_passed(check: dict[str, Any]) -> bool:
    bucket = str(check.get("bucket") or "").lower()
    state = str(check.get("state") or "").upper()
    return bucket == "pass" and state == "SUCCESS"


PENDING_CHECK_STATES = frozenset({"PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"})


def _check_terminal(check: dict[str, Any]) -> bool:
    bucket = str(check.get("bucket") or "").lower()
    state = str(check.get("state") or "").upper()
    return bucket not in {"", "pending"} and state not in PENDING_CHECK_STATES


def _has_terminal_required_failure(
    checks: list[dict[str, Any]], required: tuple[str, ...]
) -> bool:
    required_names = {name.casefold() for name in required}
    return any(
        str(item.get("name") or "").casefold() in required_names
        and _check_terminal(item)
        and not _check_passed(item)
        for item in checks
    )


def _required_not_passed(
    checks: list[dict[str, Any]], required: tuple[str, ...]
) -> list[dict[str, Any]]:
    by_name = {
        str(item.get("name") or "").casefold(): item for item in checks
    }
    failures: list[dict[str, Any]] = []
    for name in required:
        item = by_name.get(name.casefold())
        if item is None or _check_passed(item):
            continue
        failures.append(
            {
                "name": str(item.get("name") or name),
                "bucket": str(item.get("bucket") or ""),
                "state": str(item.get("state") or ""),
                "link": str(item.get("link") or ""),
                "description": sanitize_text(str(item.get("description") or ""), 500),
            }
        )
    return failures


def wait_for_checks_registered(
    runner: GhRunner,
    pr: int,
    repo: str | None,
    initial: dict[str, Any],
    require_checks: tuple[str, ...] = (),
    grace_seconds: int = DEFAULT_REGISTRATION_GRACE_SECONDS,
    interval_seconds: int = DEFAULT_REGISTRATION_INTERVAL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    required = _required_names(require_checks)
    deadline = clock() + max(0, grace_seconds)
    while True:
        current = pr_snapshot(runner, pr, repo)
        _check_candidate(initial, current)
        checks = list_checks(runner, pr, repo)
        missing = _missing_required(checks, required)
        if checks and (
            not missing or _has_terminal_required_failure(checks, required)
        ):
            return checks
        if clock() >= deadline:
            found = sorted(str(item.get("name") or "") for item in checks)
            raise ChecksNotRegisteredError(
                f"Expected checks did not register for {str(initial.get('headRefOid') or '')[:12]} "
                f"within {grace_seconds}s (found={found}, missing={missing})"
            )
        sleep(min(max(0.1, float(interval_seconds)), max(0.1, deadline - clock())))


def extract_error_lines(raw: str, max_lines: int = 15, max_chars: int = 320) -> list[str]:
    lines: list[str] = []
    cleaned = sanitize_text(raw)
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped or not ERROR_LINE_RE.search(stripped):
            continue
        rendered = sanitize_text(stripped, max_chars)
        if rendered not in lines:
            lines.append(rendered)
        if len(lines) >= max_lines:
            break
    return lines


def _failure_reason(check: dict[str, Any]) -> bool:
    bucket = str(check.get("bucket") or "").lower()
    state = str(check.get("state") or "").upper()
    return bucket == "fail" or state in {"FAILURE", "FAILED", "ERROR", "TIMED_OUT"}


def _actions_ids(link: str) -> tuple[str, str]:
    match = ACTIONS_LINK_RE.search(link)
    if not match:
        return "", ""
    return match.group(1), match.group(2) or ""


def _check_summary(checks: list[dict[str, Any]]) -> dict[str, int]:
    summary = {"total": len(checks), "passed": 0, "failed": 0, "pending": 0, "skipped": 0}
    for check in checks:
        bucket = str(check.get("bucket") or "pending").lower()
        if bucket in {"pass", "fail", "pending", "skipping"}:
            key = "skipped" if bucket == "skipping" else {"pass": "passed", "fail": "failed"}.get(bucket, "pending")
            summary[key] += 1
        else:
            summary["pending"] += 1
    return summary


def _log_excerpt(
    runner: GhRunner,
    run_id: str,
    job_id: str,
    repo: str | None,
    timeout: int,
    cache: dict[tuple[str, str], tuple[bool, str, str]],
) -> tuple[bool, str, str]:
    key = (run_id, job_id)
    if key not in cache:
        result = runner(
            ["run", "view", run_id, "--job", job_id, "--log-failed", *_repo_args(repo)],
            timeout,
        )
        raw = result.stdout if result.returncode == 0 else f"{result.stdout}\n{result.stderr}"
        cache[key] = (result.returncode == 0, sanitize_text(raw), sanitize_text(result.stderr, 300))
    return cache[key]


def _failure_record(
    check: dict[str, Any],
    runner: GhRunner,
    repo: str | None,
    timeout: int,
    max_log_chars: int,
    cache: dict[tuple[str, str], tuple[bool, str, str]],
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "name": str(check.get("name") or "unnamed"),
        "state": str(check.get("state") or ""),
        "bucket": str(check.get("bucket") or ""),
        "link": str(check.get("link") or ""),
        "workflow": str(check.get("workflow") or ""),
        "description": sanitize_text(str(check.get("description") or ""), 500),
    }
    run_id, job_id = _actions_ids(record["link"])
    if not run_id or not job_id:
        record["note"] = "No GitHub Actions job link; inspect the check link directly (for example SonarCloud)."
        return record
    retrieved, raw, stderr = _log_excerpt(runner, run_id, job_id, repo, timeout, cache)
    record.update(
        {
            "runId": run_id,
            "jobId": job_id,
            "logRetrieved": retrieved,
            "errorLines": extract_error_lines(raw),
            "logExcerpt": sanitize_text(raw, max_log_chars),
        }
    )
    if not retrieved and stderr:
        record["note"] = stderr
    return record


def _failed_required_check(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": item["name"],
        "bucket": item["bucket"],
        "state": item["state"],
        "link": item["link"],
        "description": item["description"] or "Required check did not pass",
        "workflow": "",
    }


def _diagnose_candidates(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    failed = [check for check in checks if _failure_reason(check)]
    names = {str(item.get("name") or "").casefold() for item in failed}
    for item in _required_not_passed(checks, _required_names(())):
        if item["name"].casefold() not in names:
            failed.append(_failed_required_check(item))
    return failed


def _annotate_failure(record: dict[str, Any], check: dict[str, Any]) -> dict[str, Any]:
    if _check_passed(check):
        return record
    required_note = (
        f"Required check is {record.get('state') or 'unknown'}/"
        f"{record.get('bucket') or 'unknown'}, not SUCCESS."
    )
    existing = record.get("note")
    record["note"] = f"{existing} {required_note}" if existing else required_note
    return record


def _collect_failures(
    runner: GhRunner,
    failed_checks: list[dict[str, Any]],
    repo: str | None,
    timeout: int,
    max_log_chars: int,
    max_total_chars: int,
) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    cache: dict[tuple[str, str], tuple[bool, str, str]] = {}
    remaining = max_total_chars
    for check in failed_checks:
        record = _failure_record(
            check,
            runner,
            repo,
            timeout,
            min(max_log_chars, max(0, remaining)) if remaining > 0 else 0,
            cache,
        )
        failures.append(_annotate_failure(record, check))
        if record.get("logExcerpt"):
            remaining = max(0, remaining - len(record["logExcerpt"]))
    return failures


def diagnose_pr(
    runner: GhRunner,
    pr: int,
    repo: str | None = None,
    max_log_chars: int = DEFAULT_LOG_CHARS,
    max_total_chars: int = DEFAULT_TOTAL_LOG_CHARS,
    timeout: int = 60,
) -> dict[str, Any]:
    before = pr_snapshot(runner, pr, repo)
    _ensure_open(before)
    checks = list_checks(runner, pr, repo)
    failures = _collect_failures(
        runner,
        _diagnose_candidates(checks),
        repo,
        timeout,
        max_log_chars,
        max_total_chars,
    )
    after = pr_snapshot(runner, pr, repo)
    _check_candidate(before, after)
    return {
        "schemaVersion": 1,
        "generatedAt": utc_now(),
        "pr": pr,
        **_candidate_identity(after),
        "summary": _check_summary(checks),
        "failures": failures,
    }


def _watch_args(pr: int, repo: str | None, required_only: bool) -> list[str]:
    args = ["pr", "checks", str(pr), *_repo_args(repo), "--watch", "--fail-fast"]
    if required_only:
        args.append("--required")
    return args


def _watch_outcome(
    result: CommandResult,
) -> None:
    if result.returncode == 130:
        raise CancelledError("CI watch was cancelled")
    if result.returncode == 124:
        raise WatchTimeoutError("CI watch timed out before checks completed")


def _candidate_identity(snapshot: dict[str, Any]) -> dict[str, str]:
    return {
        "url": str(snapshot.get("url") or ""),
        "headSha": str(snapshot.get("headRefOid") or ""),
        "headRefName": str(snapshot.get("headRefName") or ""),
        "baseRefName": str(snapshot.get("baseRefName") or ""),
        "baseSha": str(snapshot.get("baseRefOid") or ""),
    }


def _base_result(pr: int, snapshot: dict[str, Any]) -> dict[str, Any]:
    return {"schemaVersion": 1, "pr": pr, **_candidate_identity(snapshot)}


def _check_records(checks: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {
            "name": str(item.get("name") or ""),
            "bucket": str(item.get("bucket") or ""),
            "state": str(item.get("state") or ""),
            "link": str(item.get("link") or ""),
        }
        for item in checks
    ]


def _required_failure_output(required_failures: list[dict[str, Any]]) -> str:
    return "Required checks did not pass: " + ", ".join(
        f"{item['name']}={item['state'] or item['bucket']}"
        for item in required_failures
    )


def _failed_watch_result(
    base_result: dict[str, Any],
    watch_result: CommandResult,
    runner: GhRunner,
    pr: int,
    repo: str | None,
    diagnose_on_failure: bool,
    max_log_chars: int,
) -> dict[str, Any]:
    diagnostic = (
        diagnose_pr(runner, pr, repo, max_log_chars=max_log_chars)
        if diagnose_on_failure
        else None
    )
    return {
        **base_result,
        "status": "checks-failed",
        "exit_code": 1,
        "watchOutput": sanitize_text(watch_result.stdout or watch_result.stderr, 2000),
        "diagnostic": diagnostic,
    }


def _required_failed_result(
    base_result: dict[str, Any],
    checks: list[dict[str, Any]],
    required_failures: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        **base_result,
        "status": "checks-failed",
        "exit_code": 1,
        "requiredFailures": required_failures,
        "watchOutput": _required_failure_output(required_failures),
        "summary": _check_summary(checks),
        "checks": _check_records(checks),
    }


def _passed_watch_result(
    base_result: dict[str, Any], checks: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        **base_result,
        "status": "passed",
        "exit_code": 0,
        "summary": _check_summary(checks),
        "checks": _check_records(checks),
    }


def watch_pr(
    runner: GhRunner,
    pr: int,
    repo: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    registration_grace: int = DEFAULT_REGISTRATION_GRACE_SECONDS,
    registration_interval: int = DEFAULT_REGISTRATION_INTERVAL_SECONDS,
    require_checks: tuple[str, ...] = (),
    required_only: bool = False,
    diagnose_on_failure: bool = True,
    max_log_chars: int = DEFAULT_LOG_CHARS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    started = clock()
    snapshot = pr_snapshot(runner, pr, repo)
    _ensure_open(snapshot)
    wait_for_checks_registered(
        runner,
        pr,
        repo,
        snapshot,
        require_checks=require_checks,
        grace_seconds=registration_grace,
        interval_seconds=registration_interval,
        clock=clock,
        sleep=sleep,
    )
    remaining = int(timeout - (clock() - started))
    if remaining <= 0:
        raise WatchTimeoutError(f"CI watch exceeded {timeout}s before checks completed")
    watch_result = runner(_watch_args(pr, repo, required_only), remaining)
    _watch_outcome(watch_result)
    after = pr_snapshot(runner, pr, repo)
    _check_candidate(snapshot, after)
    base_result = _base_result(pr, after)
    if watch_result.returncode != 0:
        return _failed_watch_result(
            base_result,
            watch_result,
            runner,
            pr,
            repo,
            diagnose_on_failure,
            max_log_chars,
        )
    checks = list_checks(runner, pr, repo)
    required = _required_names(require_checks)
    missing = _missing_required(checks, required)
    if missing:
        raise ChecksNotRegisteredError(
            f"Required checks did not register for {str(after.get('headRefOid') or '')[:12]} "
            f"after watch completed (missing={missing})"
        )
    required_failures = _required_not_passed(checks, required)
    if required_failures:
        return _required_failed_result(base_result, checks, required_failures)
    return _passed_watch_result(base_result, checks)


def format_diagnostic_text(diagnostic: dict[str, Any]) -> str:
    summary = diagnostic.get("summary", {})
    lines = [
        f"PR #{diagnostic.get('pr')} {str(diagnostic.get('headSha') or '')[:12]} "
        f"({diagnostic.get('baseRefName') or '?'}@{str(diagnostic.get('baseSha') or '')[:12]}): "
        f"failed={summary.get('failed', 0)} passed={summary.get('passed', 0)} "
        f"pending={summary.get('pending', 0)}"
    ]
    for failure in diagnostic.get("failures", []):
        lines.append(f"- {failure.get('name')}: {failure.get('link')}")
        error_lines = failure.get("errorLines") or []
        for line in error_lines[:10]:
            lines.append(f"  {str(line)[:350]}")
        if not error_lines and failure.get("logExcerpt"):
            excerpt = str(failure["logExcerpt"]).replace("\n", " | ")
            lines.append(f"  {excerpt[:600]}")
        if failure.get("note"):
            lines.append(f"  {failure['note']}")
    return "\n".join(lines)


def format_watch_text(result: dict[str, Any]) -> str:
    header = (
        f"PR #{result.get('pr')} {str(result.get('headSha') or '')[:12]} "
        f"({result.get('baseRefName') or '?'}@{str(result.get('baseSha') or '')[:12]}): "
        f"{result.get('status')}"
    )
    lines = [header]
    for failure in result.get("requiredFailures", []) or []:
        lines.append(
            f"- required check {failure.get('name')}: "
            f"{failure.get('state') or failure.get('bucket') or 'unknown'} {failure.get('link') or ''}".rstrip()
        )
    if result.get("diagnostic"):
        lines.append(format_diagnostic_text(result["diagnostic"]))
    elif result.get("watchOutput"):
        lines.append(sanitize_text(str(result["watchOutput"]), 1200))
    return "\n".join(lines)


def _default_state_file() -> Path:
    override = os.environ.get("MEMWELL_CI_STATE_FILE")
    if override:
        return Path(override).expanduser()
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is not None and result.returncode == 0 and result.stdout.strip():
        common = Path(result.stdout.strip())
        if not common.is_absolute():
            common = (Path.cwd() / common).resolve()
        return common / "memorywell-ci" / "attempts.json"
    return Path.cwd() / ".memorywell-ci" / "attempts.json"


@contextlib.contextmanager
def _locked_state(path: Path, exclusive: bool) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f"{path.name}.lock")
    with open(lock_path, "a+", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def _read_attempt_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"schemaVersion": ATTEMPTS_SCHEMA_VERSION, "prs": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValidationError(f"Could not read attempt state {path}: {error}") from error
    if (
        not isinstance(payload, dict)
        or payload.get("schemaVersion") != ATTEMPTS_SCHEMA_VERSION
        or not isinstance(payload.get("prs"), dict)
    ):
        raise ValidationError(f"Attempt state {path} has an unsupported format")
    return payload


def _write_attempt_state(path: Path, state: dict[str, Any]) -> None:
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)


def _attempt_key(repo: str, pr: int) -> str:
    return f"{repo}#{pr}"


def _attempt_status_payload(key: str, entry: dict[str, Any]) -> dict[str, Any]:
    attempts = entry.get("attempts") if isinstance(entry.get("attempts"), list) else []
    return {
        "key": key,
        "limit": MAX_ATTEMPTS,
        "used": len(attempts),
        "remaining": max(0, MAX_ATTEMPTS - len(attempts)),
        "exhausted": len(attempts) >= MAX_ATTEMPTS,
        "attempts": attempts,
    }


def attempts_status(state_file: Path, repo: str, pr: int) -> dict[str, Any]:
    key = _attempt_key(repo, pr)
    with _locked_state(state_file, exclusive=False):
        state = _read_attempt_state(state_file)
    entry = state["prs"].get(key) if isinstance(state["prs"].get(key), dict) else {}
    return _attempt_status_payload(key, entry)


def record_attempt(
    state_file: Path,
    repo: str,
    pr: int,
    head_sha: str,
    outcome: str,
    note: str = "",
) -> dict[str, Any]:
    if not SHA_RE.fullmatch(head_sha):
        raise ValidationError("Attempt head SHA must be a full 40-character lowercase commit SHA")
    normalized_outcome = outcome.strip().lower()
    if not OUTCOME_RE.fullmatch(normalized_outcome):
        raise ValidationError("Attempt outcome must be a short lowercase label such as failed or handover")
    key = _attempt_key(repo, pr)
    with _locked_state(state_file, exclusive=True):
        state = _read_attempt_state(state_file)
        entry = state["prs"].get(key)
        entry = entry if isinstance(entry, dict) else {"attempts": []}
        attempts = entry.get("attempts") if isinstance(entry.get("attempts"), list) else []
        if len(attempts) >= MAX_ATTEMPTS:
            raise AttemptLimitError(
                f"Attempt limit reached: PR #{pr} already used {len(attempts)}/{MAX_ATTEMPTS} "
                "remediation attempts; stop automatic fixes and hand over with evidence"
            )
        attempts.append(
            {
                "attempt": len(attempts) + 1,
                "headSha": head_sha,
                "outcome": normalized_outcome,
                "note": sanitize_text(note, 500),
                "recordedAt": utc_now(),
            }
        )
        state["prs"][key] = {"attempts": attempts}
        _write_attempt_state(state_file, state)
    return _attempt_status_payload(key, {"attempts": attempts})


def _resolve_repo(runner: GhRunner, repo: str | None) -> str:
    if repo:
        return repo
    env_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if env_repo:
        return env_repo
    result = runner(["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"], 30)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    raise ValidationError("Could not resolve repository; pass --repo owner/name")


def _write_json_output(payload: dict[str, Any], output: str | None) -> None:
    rendered = json.dumps(payload, indent=2, sort_keys=True)
    if output:
        Path(output).write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


def _cmd_pr_watch(args: argparse.Namespace) -> int:
    try:
        result = watch_pr(
            run_gh,
            args.pr,
            repo=args.repo,
            timeout=args.timeout,
            registration_grace=args.registration_grace,
            registration_interval=args.interval,
            require_checks=tuple(args.require_check or ()),
            required_only=args.required_only,
            diagnose_on_failure=not args.no_diagnose,
            max_log_chars=args.max_log_chars,
        )
    except KeyboardInterrupt:
        print("::error::CI watch cancelled", flush=True)
        return CancelledError.exit_code
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(format_watch_text(result))
    return int(result["exit_code"])


def _cmd_pr_diagnose(args: argparse.Namespace) -> int:
    try:
        diagnostic = diagnose_pr(
            run_gh,
            args.pr,
            repo=args.repo,
            max_log_chars=args.max_log_chars,
            max_total_chars=args.max_total_chars,
        )
    except KeyboardInterrupt:
        print("::error::Diagnostics cancelled", flush=True)
        return CancelledError.exit_code
    _write_json_output(diagnostic, args.output)
    return 0


def _cmd_attempts_status(args: argparse.Namespace) -> int:
    state_file = Path(args.state_file).expanduser() if args.state_file else _default_state_file()
    repo = _resolve_repo(run_gh, args.repo)
    payload = attempts_status(state_file, repo, args.pr)
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def _cmd_attempts_record(args: argparse.Namespace) -> int:
    state_file = Path(args.state_file).expanduser() if args.state_file else _default_state_file()
    repo = _resolve_repo(run_gh, args.repo)
    payload = record_attempt(state_file, repo, args.pr, args.head_sha, args.outcome, args.note)
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def configure_parser(subparsers: Any) -> None:
    watch = subparsers.add_parser(
        "pr-watch",
        help="Watch latest candidate PR checks with blocking gh watch and automatic failure logs",
    )
    watch.add_argument("--pr", type=int, required=True)
    watch.add_argument("--repo", default=None)
    watch.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    watch.add_argument("--registration-grace", type=int, default=DEFAULT_REGISTRATION_GRACE_SECONDS)
    watch.add_argument("--interval", type=int, default=DEFAULT_REGISTRATION_INTERVAL_SECONDS)
    watch.add_argument("--require-check", action="append", default=[])
    watch.add_argument("--required-only", action="store_true")
    watch.add_argument("--no-diagnose", action="store_true")
    watch.add_argument("--max-log-chars", type=int, default=DEFAULT_LOG_CHARS)
    watch.add_argument("--json", action="store_true")
    watch.set_defaults(func=_cmd_pr_watch)

    diagnose = subparsers.add_parser(
        "pr-diagnose",
        help="Collect sanitized actionable logs for failed checks on the current PR head",
    )
    diagnose.add_argument("--pr", type=int, required=True)
    diagnose.add_argument("--repo", default=None)
    diagnose.add_argument("--max-log-chars", type=int, default=DEFAULT_LOG_CHARS)
    diagnose.add_argument("--max-total-chars", type=int, default=DEFAULT_TOTAL_LOG_CHARS)
    diagnose.add_argument("--output", default=None)
    diagnose.set_defaults(func=_cmd_pr_diagnose)

    attempts = subparsers.add_parser(
        "attempts", help="Persisted per-PR remediation attempt budget (max 3)"
    )
    attempts_sub = attempts.add_subparsers(dest="attempts_command", required=True)
    status = attempts_sub.add_parser("status", help="Show persisted attempts for a PR")
    status.add_argument("--pr", type=int, required=True)
    status.add_argument("--repo", default=None)
    status.add_argument("--state-file", default=None)
    status.set_defaults(func=_cmd_attempts_status)
    record = attempts_sub.add_parser("record", help="Record one remediation attempt")
    record.add_argument("--pr", type=int, required=True)
    record.add_argument("--repo", default=None)
    record.add_argument("--head-sha", required=True)
    record.add_argument("--outcome", required=True)
    record.add_argument("--note", default="")
    record.add_argument("--state-file", default=None)
    record.set_defaults(func=_cmd_attempts_record)
