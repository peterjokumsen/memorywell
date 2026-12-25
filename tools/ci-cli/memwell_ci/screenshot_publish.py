"""Read-only eligibility checks for PR screenshot report publication.

All logic runs on trusted default-branch code using read-only GitHub API and
artifact downloads. Artifact contents are treated as untrusted data: only PNG
signatures and JSON shape are inspected, never executed.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

from . import reports
from .command_runner import CommandResult, run_process
from .validation import sanitize_text

WEB_SCREENSHOTS = "web-screenshots"
DIFF_ARTIFACT = "web-screenshot-diff"
WORKFLOW_REPORT_ARTIFACT = "ci-report-workflow"
WORKFLOW_REPORT_FILE = "ci-report.json"
MAX_WORKFLOW_REPORT_BYTES = 5_000_000
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DEFAULT_TIMEOUT = 30
MAX_MESSAGE_CHARS = 500


@dataclasses.dataclass(frozen=True)
class PrecheckResult:
    eligible: bool
    reason: str
    message: str
    fatal: bool
    pr_number: str = ""
    gallery_url: str = ""
    head_sha: str = ""
    run_id: str = ""
    run_url: str = ""
    diff_artifact: str = "absent"
    screenshots: str = "absent"
    report_available: bool = False
    report_status: str = ""
    pr_title: str = ""

    def output_lines(self) -> list[str]:
        values = {
            "eligible": _bool(self.eligible),
            "reason": self.reason,
            "pr_number": self.pr_number,
            "gallery_url": self.gallery_url,
            "head_sha": self.head_sha,
            "run_id": self.run_id,
            "run_url": self.run_url,
            "diff_artifact": self.diff_artifact,
            "screenshots": self.screenshots,
            "report_available": _bool(self.report_available),
            "report_status": self.report_status,
            "pr_title": self.pr_title,
            "message": self.message,
        }
        return [f"{key}={_single_line(value)}" for key, value in values.items()]


Runner = Callable[[list[str], dict[str, str], int], CommandResult]


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _single_line(value: str) -> str:
    return sanitize_text(str(value), MAX_MESSAGE_CHARS).replace("\n", " ").replace("\r", " ")


def _env(env: dict[str, str], name: str, default: str = "") -> str:
    return str(env.get(name, default) or "").strip()


def _default_runner(
    args: list[str], env: dict[str, str], timeout: int
) -> CommandResult:
    return run_process(["gh", *args], env, timeout)


def _excerpt(result: CommandResult) -> str:
    text = result.stderr.strip() or result.stdout.strip()
    return _single_line(text or f"exit {result.returncode}")


def _gh_api_json(
    endpoint: str,
    runner: Runner,
    env: dict[str, str],
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[Any | None, str]:
    result = runner(["api", endpoint], env, timeout)
    if result.timed_out:
        return None, f"GitHub API request timed out: {endpoint}"
    if result.returncode != 0:
        return None, f"GitHub API request failed ({endpoint}): {_excerpt(result)}"
    try:
        return json.loads(result.stdout), ""
    except json.JSONDecodeError as error:
        return None, f"GitHub API returned malformed JSON ({endpoint}): {error}"


def _result(
    *,
    eligible: bool,
    reason: str,
    message: str,
    fatal: bool = False,
    **values: str,
) -> PrecheckResult:
    if isinstance(values.get("report_available"), str):
        values["report_available"] = values["report_available"] == "true"
    return PrecheckResult(
        eligible=eligible,
        reason=reason,
        message=_single_line(message),
        fatal=fatal,
        **values,
    )


def _ineligible(reason: str, message: str, **values: str) -> PrecheckResult:
    return _result(eligible=False, reason=reason, message=message, **values)


def _fatal_error(reason: str, message: str, **values: str) -> PrecheckResult:
    return _result(
        eligible=False,
        reason=reason,
        message=message,
        fatal=True,
        **values,
    )


def _parse_pr_number(value: Any) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _validate_pr(
    pr: Any,
    repository: str,
    head_sha: str,
) -> tuple[int | None, PrecheckResult | None]:
    if not isinstance(pr, dict):
        return None, _fatal_error("api-error", "Pull request API returned an unexpected payload.")
    pr_number = _parse_pr_number(pr.get("number"))
    if pr_number is None:
        return None, _fatal_error("api-error", "Pull request API did not include a valid number.")
    if pr.get("state") != "open":
        return pr_number, _ineligible(
            "pr-not-open",
            f"Pull request #{pr_number} is not open.",
            pr_number=str(pr_number),
        )
    base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    if base.get("ref") != "main":
        return pr_number, _ineligible(
            "base-not-main",
            f"Pull request #{pr_number} does not currently target main.",
            pr_number=str(pr_number),
        )
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    head_repo = head.get("repo") if isinstance(head.get("repo"), dict) else {}
    if head_repo.get("full_name") != repository:
        return pr_number, _ineligible(
            "fork-pr",
            f"Pull request #{pr_number} is not from a same-repository branch.",
            pr_number=str(pr_number),
        )
    if head.get("sha") != head_sha:
        return pr_number, _ineligible(
            "stale-head",
            f"Pull request #{pr_number} head no longer matches upstream run candidate.",
            pr_number=str(pr_number),
        )
    return pr_number, None


def _fetch_pr(
    repository: str,
    event_pr: str,
    head_sha: str,
    runner: Runner,
    env: dict[str, str],
) -> tuple[Any | None, PrecheckResult | None]:
    event_number = _parse_pr_number(event_pr)
    if event_number is not None:
        payload, error = _gh_api_json(
            f"repos/{repository}/pulls/{event_number}", runner, env
        )
        if error:
            return None, _fatal_error(
                "api-error", error, pr_number=str(event_number)
            )
        return payload, None
    payload, error = _gh_api_json(
        f"repos/{repository}/commits/{head_sha}/pulls", runner, env
    )
    if error:
        return None, _fatal_error("api-error", error)
    if not isinstance(payload, list):
        return None, _fatal_error("api-error", "Pull request lookup returned an unexpected payload.")
    candidates = [item for item in payload if isinstance(item, dict)]
    open_candidates = [item for item in candidates if item.get("state") == "open"]
    if not open_candidates:
        if candidates:
            return None, _ineligible(
                "pr-not-open",
                "No open pull request is associated with the upstream CI run candidate.",
            )
        return None, _ineligible(
            "pr-unresolved",
            "Could not resolve an open pull request for the upstream CI run candidate.",
        )
    return open_candidates[0], None


def _verify_run(
    repository: str,
    run_id: str,
    env: dict[str, str],
    runner: Runner,
) -> tuple[dict[str, Any] | None, PrecheckResult | None]:
    payload, error = _gh_api_json(
        f"repos/{repository}/actions/runs/{run_id}", runner, env
    )
    if error:
        return None, _fatal_error("api-error", error, run_id=run_id)
    if not isinstance(payload, dict):
        return None, _fatal_error(
            "api-error",
            "Workflow run API returned an unexpected payload.",
            run_id=run_id,
        )
    if payload.get("event") != "pull_request":
        return None, _ineligible("event-not-pull-request", "Upstream CI run was not a pull request event.", run_id=run_id)
    if payload.get("status") not in {None, "completed"}:
        return None, _ineligible("run-not-completed", "Upstream CI run has not completed.", run_id=run_id)
    if payload.get("conclusion") == "cancelled":
        return None, _ineligible("cancelled-run", "Upstream CI run was cancelled.", run_id=run_id)
    expected_head = _env(env, "HEAD_SHA")
    if expected_head and payload.get("head_sha") != expected_head:
        return None, _ineligible(
            "stale-run",
            "Upstream CI run metadata no longer matches the expected candidate.",
            run_id=run_id,
        )
    expected_attempt = _parse_pr_number(_env(env, "RUN_ATTEMPT"))
    actual_attempt = payload.get("run_attempt")
    if (
        expected_attempt is not None
        and isinstance(actual_attempt, int)
        and not isinstance(actual_attempt, bool)
        and actual_attempt != expected_attempt
    ):
        return None, _ineligible(
            "stale-run-attempt",
            "Upstream CI run attempt changed before artifact discovery.",
            run_id=run_id,
        )
    return payload, None


def _find_artifact(artifacts_payload: Any, name: str) -> dict[str, Any] | None:
    if not isinstance(artifacts_payload, dict):
        return None
    artifacts = artifacts_payload.get("artifacts")
    if not isinstance(artifacts, list):
        return None
    for item in artifacts:
        if isinstance(item, dict) and item.get("name") == name:
            return item
    return None


def _artifact_provenance_ok(
    artifact: dict[str, Any], run_id: str, head_sha: str
) -> bool:
    workflow_run = artifact.get("workflow_run")
    if workflow_run is None:
        return True
    if not isinstance(workflow_run, dict):
        return False
    run_number = _parse_pr_number(workflow_run.get("id"))
    if run_number is not None and str(run_number) != run_id:
        return False
    expected_head = workflow_run.get("head_sha")
    if expected_head and expected_head != head_sha:
        return False
    return True


def _load_artifacts(
    repository: str,
    run_id: str,
    runner: Runner,
    env: dict[str, str],
) -> tuple[Any | None, PrecheckResult | None]:
    payload, error = _gh_api_json(
        f"repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100",
        runner,
        env,
    )
    if error:
        return None, _fatal_error("api-error", error, run_id=run_id)
    if not isinstance(payload, dict) or not isinstance(payload.get("artifacts"), list):
        return None, _fatal_error(
            "api-error",
            "Artifact metadata API returned an unexpected payload.",
            run_id=run_id,
        )
    return payload, None


def _download_artifact(
    repository: str,
    run_id: str,
    name: str,
    destination: Path,
    runner: Runner,
    env: dict[str, str],
) -> tuple[bool, str]:
    result = runner(
        [
            "run",
            "download",
            run_id,
            "--repo",
            repository,
            "--name",
            name,
            "--dir",
            str(destination),
        ],
        env,
        DEFAULT_TIMEOUT,
    )
    if result.timed_out:
        return False, f"Artifact download timed out for {name}."
    if result.returncode != 0:
        return False, f"Artifact download failed for {name}: {_excerpt(result)}"
    return True, ""


def _validate_screenshot_files(root: Path) -> tuple[int, int]:
    if not root.is_dir():
        return 0, 0
    png_files = 0
    valid_pngs = 0
    resolved_root = root.resolve()
    for path in sorted(root.rglob("*.png")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            resolved = path.resolve()
            relative = resolved.relative_to(resolved_root)
        except ValueError:
            continue
        if len(relative.parts) != 3:
            continue
        png_files += 1
        try:
            with path.open("rb") as handle:
                if handle.read(len(PNG_SIGNATURE)) == PNG_SIGNATURE:
                    valid_pngs += 1
        except OSError:
            continue
    return png_files, valid_pngs


def _validate_diff_files(root: Path) -> str:
    results_path = root / "results.json"
    if not results_path.is_file() or results_path.is_symlink():
        return "invalid"
    try:
        payload = json.loads(results_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return "invalid"
    return "valid" if isinstance(payload, dict) else "invalid"


def _check_diff_artifact(
    artifacts_payload: Any,
    repository: str,
    run_id: str,
    head_sha: str,
    root: Path,
    runner: Runner,
    env: dict[str, str],
) -> str:
    artifact = _find_artifact(artifacts_payload, DIFF_ARTIFACT)
    if artifact is None:
        return "absent"
    if artifact.get("expired") is True:
        return "expired"
    if not _artifact_provenance_ok(artifact, run_id, head_sha):
        return "invalid"
    destination = root / "diff"
    ok, _error = _download_artifact(
        repository, run_id, DIFF_ARTIFACT, destination, runner, env
    )
    if not ok:
        return "invalid"
    return _validate_diff_files(destination)


def _base_values(
    env: dict[str, str],
    pr_number: int | None,
    diff_status: str = "absent",
    *,
    screenshots: str = "absent",
    report_available: bool = False,
    report_status: str = "",
    pr_title: str = "",
) -> dict[str, str]:
    repository = _env(env, "REPOSITORY")
    run_id = _env(env, "RUN_ID")
    head_sha = _env(env, "HEAD_SHA")
    owner, _, repo_name = repository.partition("/")
    gallery_url = (
        f"https://{owner}.github.io/{repo_name}/pr/{pr_number}/"
        if owner and repo_name and pr_number
        else ""
    )
    run_url = (
        f"https://github.com/{repository}/actions/runs/{run_id}"
        if repository and run_id
        else ""
    )
    return {
        "pr_number": str(pr_number or ""),
        "gallery_url": gallery_url,
        "head_sha": head_sha,
        "run_id": run_id,
        "run_url": run_url,
        "diff_artifact": diff_status,
        "screenshots": screenshots,
        "report_available": _bool(report_available),
        "report_status": _single_line(report_status),
        "pr_title": _single_line(pr_title),
    }


def _attribution_problem(env: dict[str, str]) -> PrecheckResult | None:
    repository = _env(env, "REPOSITORY")
    run_id = _env(env, "RUN_ID")
    head_sha = _env(env, "HEAD_SHA")
    if not repository or not run_id or not head_sha:
        return _fatal_error("metadata-unavailable", "Required upstream run metadata is missing.")
    if _env(env, "RUN_EVENT") != "pull_request":
        return _ineligible(
            "event-not-pull-request",
            "Upstream CI run was not a pull request event.",
            **_base_values(env, None),
        )
    if _env(env, "HEAD_REPO") != repository:
        return _ineligible(
            "fork-pr",
            "Upstream PR run is from a fork or unexpected repository.",
            **_base_values(env, None),
        )
    conclusion = _env(env, "RUN_CONCLUSION")
    if conclusion == "cancelled":
        return _ineligible(
            "cancelled-run",
            "Upstream PR CI run was cancelled.",
            **_base_values(env, None),
        )
    if not conclusion:
        return _ineligible(
            "run-not-completed",
            "Upstream PR CI run has no completion conclusion.",
            **_base_values(env, None),
        )
    base_ref = _env(env, "BASE_REF")
    if base_ref and base_ref != "main":
        return _ineligible(
            "base-not-main",
            "Upstream PR run did not target main.",
            **_base_values(env, None),
        )
    return None


def _artifact_problem(
    artifact: dict[str, Any] | None,
    run_id: str,
    head_sha: str,
) -> tuple[str, str, bool] | None:
    if artifact is None:
        return (
            "artifact-missing",
            "No web-screenshots artifact exists for the upstream CI run.",
            False,
        )
    if artifact.get("expired") is True:
        return ("artifact-expired", "The web-screenshots artifact has expired.", False)
    if not _artifact_provenance_ok(artifact, run_id, head_sha):
        return (
            "artifact-provenance-invalid",
            "web-screenshots artifact provenance does not match the run/candidate.",
            True,
        )
    return None


def _problem_result(
    problem: tuple[str, str, bool], values: dict[str, str]
) -> PrecheckResult:
    reason, message, fatal = problem
    if fatal:
        return _fatal_error(reason, message, **values)
    return _ineligible(reason, message, **values)


def _report_identity_problem(
    payload: dict[str, Any],
    repository: str,
    run_id: str,
    head_sha: str,
    expected_attempt: int | None,
    pr_number: int,
) -> str:
    report_run = payload.get("run") if isinstance(payload.get("run"), dict) else {}
    candidate = report_run.get("candidate") if isinstance(report_run.get("candidate"), dict) else {}
    if report_run.get("repository") != repository:
        return "Workflow report repository does not match the publishing repository."
    if _parse_pr_number(report_run.get("runId")) != _parse_pr_number(run_id):
        return "Workflow report run ID does not match the upstream CI run."
    actual_attempt = _parse_pr_number(report_run.get("runAttempt"))
    if expected_attempt is not None and actual_attempt != expected_attempt:
        return "Workflow report run attempt does not match the upstream CI run attempt."
    if report_run.get("event") != "pull_request":
        return "Workflow report event is not pull_request."
    if candidate.get("sha") != head_sha:
        return "Workflow report candidate SHA does not match the upstream run head."
    if _parse_pr_number(candidate.get("pullRequest")) != pr_number:
        return "Workflow report pull request number does not match the eligible PR."
    if payload.get("status") not in {"success", "failure"}:
        return "Workflow report did not record a successful or failed Required outcome."
    if payload.get("reportingStatus") not in {"complete", "partial"}:
        return "Workflow report reporting status is invalid."
    gate = payload.get("gate") if isinstance(payload.get("gate"), dict) else {}
    if gate.get("authoritative") is not True:
        return "Workflow report Required gate is not marked authoritative."
    return ""


def _parse_downloaded_report(
    root: Path,
    repository: str,
    run_id: str,
    head_sha: str,
    expected_attempt: int | None,
    pr_number: int,
    values: dict[str, str],
) -> tuple[dict[str, Any] | None, PrecheckResult | None]:
    path = root / WORKFLOW_REPORT_FILE
    if path.is_symlink() or not path.is_file():
        return None, _fatal_error(
            "report-invalid",
            "ci-report-workflow artifact did not contain ci-report.json.",
            **values,
        )
    if path.stat().st_size > MAX_WORKFLOW_REPORT_BYTES:
        return None, _fatal_error(
            "report-invalid",
            "ci-report-workflow artifact exceeds the bounded report size.",
            **values,
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, _fatal_error(
            "report-invalid",
            "ci-report-workflow artifact is not valid JSON.",
            **values,
        )
    errors = reports.validate_workflow_report(payload)
    if errors:
        return None, _fatal_error(
            "report-invalid",
            "ci-report-workflow failed contract validation: " + "; ".join(errors[:3]),
            **values,
        )
    identity_problem = _report_identity_problem(
        payload, repository, run_id, head_sha, expected_attempt, pr_number
    )
    if identity_problem:
        return None, _fatal_error("report-identity-invalid", identity_problem, **values)
    return payload, None


def _report_artifact_state(
    artifacts_payload: Any,
    repository: str,
    run_id: str,
    head_sha: str,
    expected_attempt: int | None,
    pr_number: int,
    root: Path,
    runner: Runner,
    env: dict[str, str],
    values: dict[str, str],
) -> tuple[dict[str, Any] | None, str, PrecheckResult | None]:
    artifact = _find_artifact(artifacts_payload, WORKFLOW_REPORT_ARTIFACT)
    if artifact is None:
        return None, "absent", None
    if artifact.get("expired") is True:
        return None, "expired", None
    if not _artifact_provenance_ok(artifact, run_id, head_sha):
        return None, "invalid", _fatal_error(
            "report-artifact-provenance-invalid",
            "ci-report-workflow artifact provenance does not match the run/candidate.",
            **values,
        )
    ok, error = _download_artifact(
        repository, run_id, WORKFLOW_REPORT_ARTIFACT, root / "report", runner, env
    )
    if not ok:
        return None, "invalid", _fatal_error("report-download-failed", error, **values)
    payload, problem = _parse_downloaded_report(
        root / "report",
        repository,
        run_id,
        head_sha,
        expected_attempt,
        pr_number,
        values,
    )
    if problem is not None:
        return None, "invalid", problem
    return payload, "valid", None


def _screenshot_state_values(base: dict[str, str], state: str) -> dict[str, str]:
    values = dict(base)
    values["screenshots"] = state
    values["diff_artifact"] = "absent"
    return values


def _read_screenshots(
    artifacts_payload: Any,
    repository: str,
    run_id: str,
    head_sha: str,
    root: Path,
    runner: Runner,
    env: dict[str, str],
) -> tuple[str, str, str, bool]:
    artifact = _find_artifact(artifacts_payload, WEB_SCREENSHOTS)
    if artifact is None:
        return "absent", "No web-screenshots artifact exists for the upstream CI run.", "absent", False
    if artifact.get("expired") is True:
        return "expired", "The web-screenshots artifact has expired.", "absent", False
    if not _artifact_provenance_ok(artifact, run_id, head_sha):
        return (
            "provenance-invalid",
            "web-screenshots artifact provenance does not match the run/candidate.",
            "absent",
            True,
        )
    screens = root / "screens"
    ok, error = _download_artifact(
        repository, run_id, WEB_SCREENSHOTS, screens, runner, env
    )
    if not ok:
        return "download-failed", error, "absent", True
    png_files, valid_pngs = _validate_screenshot_files(screens)
    if png_files == 0:
        return "empty", "web-screenshots artifact did not contain captured PNG files.", "absent", False
    if valid_pngs == 0:
        return "invalid", "web-screenshots artifact PNG files failed validation.", "absent", True
    diff_status = _check_diff_artifact(
        artifacts_payload, repository, run_id, head_sha, root, runner, env
    )
    return "valid", "", diff_status, False


STATE_REASONS = {
    "expired": ("artifact-expired", False),
    "empty": ("artifact-empty", False),
    "invalid": ("artifact-invalid", True),
    "provenance-invalid": ("artifact-provenance-invalid", True),
    "download-failed": ("download-failed", True),
    "absent": ("artifact-missing", False),
}


def _screenshots_problem(
    state: str, message: str, fatal: bool, values: dict[str, str]
) -> PrecheckResult:
    reason = STATE_REASONS.get(state, ("artifact-missing", False))[0]
    if fatal:
        return _fatal_error(reason, message, **values)
    return _ineligible(reason, message, **values)


def _run_matches_pr(run: dict[str, Any], pr_number: int) -> bool:
    pulls = run.get("pull_requests")
    if not isinstance(pulls, list) or not pulls:
        return True
    return any(
        isinstance(item, dict)
        and _parse_pr_number(item.get("number")) == pr_number
        for item in pulls
    )


def _run_is_newer(
    run: dict[str, Any],
    current_number: int | None,
    current_created: str,
) -> bool:
    if run.get("status") in {"queued", "in_progress", "waiting", "pending"}:
        return True
    number = _parse_pr_number(run.get("run_number"))
    if current_number is not None and number is not None and number > current_number:
        return True
    created = run.get("created_at")
    return (
        isinstance(created, str)
        and bool(current_created)
        and created > current_created
        and run.get("status") == "completed"
    )


def _run_order_problem(
    run: dict[str, Any],
    *,
    head_sha: str,
    pr_number: int,
    current_id: int | None,
    current_number: int | None,
    current_created: str,
    current_attempt: int,
) -> tuple[str, str] | None:
    if run.get("head_sha") not in {None, head_sha}:
        return None
    if run.get("event") not in {None, "pull_request"}:
        return None
    if not _run_matches_pr(run, pr_number):
        return None
    other_id = _parse_pr_number(run.get("id"))
    other_attempt = _parse_pr_number(run.get("run_attempt")) or 1
    if other_id == current_id:
        if other_attempt > current_attempt:
            return ("superseded-run-attempt", "A newer attempt of the upstream CI run exists.")
        return None
    if _run_is_newer(run, current_number, current_created):
        return ("superseded-run", "A newer CI run exists for the same pull request candidate.")
    return None


def _superseded_run_problem(
    repository: str,
    run_id: str,
    head_sha: str,
    pr_number: int,
    current_run: dict[str, Any],
    runner: Runner,
    env: dict[str, str],
    values: dict[str, str],
) -> PrecheckResult | None:
    payload, error = _gh_api_json(
        f"repos/{repository}/actions/runs?head_sha={head_sha}&event=pull_request&per_page=20",
        runner,
        env,
    )
    if error:
        return _fatal_error("api-error", error, **values)
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(runs, list):
        return _fatal_error("api-error", "Workflow runs API returned an unexpected payload.", **values)
    order = {
        "head_sha": head_sha,
        "pr_number": pr_number,
        "current_id": _parse_pr_number(run_id),
        "current_number": _parse_pr_number(current_run.get("run_number")),
        "current_created": str(current_run.get("created_at") or ""),
        "current_attempt": _parse_pr_number(current_run.get("run_attempt")) or 1,
    }
    for run in runs:
        if not isinstance(run, dict):
            continue
        problem = _run_order_problem(run, **order)
        if problem is not None:
            reason, message = problem
            return _ineligible(reason, message, **values)
    return None


def _resolve_pr_context(
    env: dict[str, str], runner: Runner
) -> tuple[dict[str, Any] | None, PrecheckResult | None]:
    attribution = _attribution_problem(env)
    if attribution is not None:
        return None, attribution
    repository = _env(env, "REPOSITORY")
    run_id = _env(env, "RUN_ID")
    head_sha = _env(env, "HEAD_SHA")
    run_payload, verified = _verify_run(repository, run_id, env, runner)
    if verified is not None:
        return None, verified
    pr_payload, pr_error = _fetch_pr(
        repository, _env(env, "EVENT_PR"), head_sha, runner, env
    )
    if pr_error is not None:
        return None, pr_error
    pr_number, pr_problem = _validate_pr(pr_payload, repository, head_sha)
    if pr_problem is not None:
        return None, pr_problem
    pr_title = _single_line(
        str(pr_payload.get("title") or "") if isinstance(pr_payload, dict) else ""
    )
    base = _base_values(env, pr_number, pr_title=pr_title)
    superseded = _superseded_run_problem(
        repository, run_id, head_sha, pr_number, run_payload or {}, runner, env, base
    )
    if superseded is not None:
        return None, superseded
    return {
        "repository": repository,
        "run_id": run_id,
        "head_sha": head_sha,
        "pr_number": pr_number,
        "pr_title": pr_title,
        "env": env,
    }, None


def _evaluate_artifacts(
    context: dict[str, Any], runner: Runner
) -> PrecheckResult:
    env = context["env"]
    repository = context["repository"]
    run_id = context["run_id"]
    head_sha = context["head_sha"]
    pr_number = context["pr_number"]
    pr_title = context["pr_title"]
    artifacts_payload, artifact_error = _load_artifacts(
        repository, run_id, runner, env
    )
    if artifact_error is not None:
        return artifact_error
    expected_attempt = _parse_pr_number(_env(env, "RUN_ATTEMPT"))
    with tempfile.TemporaryDirectory(prefix="pr-dashboard-precheck-") as tmp:
        root = Path(tmp)
        report, report_state, report_problem = _report_artifact_state(
            artifacts_payload,
            repository,
            run_id,
            head_sha,
            expected_attempt,
            pr_number,
            root,
            runner,
            env,
            _base_values(env, pr_number, pr_title=pr_title),
        )
        if report_problem is not None:
            return report_problem
        report_available = report is not None
        base = _base_values(
            env,
            pr_number,
            report_available=report_available,
            report_status=str(report.get("status") or "") if report else "",
            pr_title=pr_title,
        )
        state, message, diff_status, screenshot_fatal = _read_screenshots(
            artifacts_payload, repository, run_id, head_sha, root, runner, env
        )
    values = _screenshot_state_values(base, state)
    values["diff_artifact"] = diff_status if state == "valid" else "absent"
    if report_available:
        message = (
            "Upstream PR CI report and screenshots are eligible for publication."
            if state == "valid"
            else "Upstream PR CI report is eligible for dashboard publication."
        )
        return _result(eligible=True, reason="eligible", message=message, **values)
    if state == "valid":
        return _result(
            eligible=True,
            reason="eligible",
            message="Upstream PR run is eligible for screenshot report publication.",
            **values,
        )
    if report_state == "expired" and state == "absent":
        return _ineligible(
            "report-artifact-expired",
            "The ci-report-workflow artifact has expired and no screenshots are available.",
            **values,
        )
    return _screenshots_problem(state, message, screenshot_fatal, values)


def evaluate_pr_precheck(
    env: dict[str, str],
    *,
    runner: Runner = _default_runner,
) -> PrecheckResult:
    context, problem = _resolve_pr_context(env, runner)
    if problem is not None:
        return problem
    return _evaluate_artifacts(context or {}, runner)


def check_current_pr(
    *,
    repository: str,
    pr_number: str,
    head_sha: str,
    run_id: str = "",
    run_attempt: str = "",
    runner: Runner = _default_runner,
    env: dict[str, str] | None = None,
) -> tuple[bool, str]:
    if not repository or _parse_pr_number(pr_number) is None or not head_sha:
        return False, "PR recheck requires repository, pull request number and candidate SHA."
    command_env = dict(os.environ if env is None else env)
    payload, error = _gh_api_json(
        f"repos/{repository}/pulls/{pr_number}", runner, command_env
    )
    if error:
        return False, error
    _number, problem = _validate_pr(payload, repository, head_sha)
    if problem is not None:
        return False, problem.message
    if run_id:
        run_env = dict(command_env)
        run_env.update(
            {"RUN_ID": run_id, "HEAD_SHA": head_sha, "RUN_ATTEMPT": run_attempt}
        )
        run_payload, run_problem = _verify_run(repository, run_id, run_env, runner)
        if run_problem is not None:
            return False, run_problem.message
        superseded = _superseded_run_problem(
            repository,
            run_id,
            head_sha,
            int(pr_number),
            run_payload or {},
            runner,
            command_env,
            _base_values(command_env, int(pr_number)),
        )
        if superseded is not None:
            return False, superseded.message
    return True, f"Pull request #{pr_number} still targets main at candidate {head_sha}."


def _write_outputs(path: str, lines: list[str]) -> None:
    content = "\n".join(lines) + "\n"
    if path:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(content)
    else:
        print(content, end="", flush=True)


def _cmd_precheck(args: argparse.Namespace) -> int:
    env = dict(os.environ)
    result = evaluate_pr_precheck(env)
    _write_outputs(args.github_output, result.output_lines())
    if result.eligible:
        print(f"PR screenshot precheck: eligible ({result.message})", flush=True)
        return 0
    level = "error" if result.fatal else "notice"
    print(
        f"::{level}::PR screenshot publisher skipped ({result.reason}): {result.message}",
        flush=True,
    )
    return 1 if result.fatal else 0


def _cmd_recheck(args: argparse.Namespace) -> int:
    ok, message = check_current_pr(
        repository=args.repository,
        pr_number=args.pr,
        head_sha=args.head_sha,
        run_id=args.run_id,
        run_attempt=args.run_attempt,
    )
    if ok:
        print(message, flush=True)
        return 0
    print(f"::warning::Skipping screenshot publication: {message}", flush=True)
    return 1


def configure_parser(subparsers: Any) -> None:
    precheck = subparsers.add_parser(
        "pr-screenshot-precheck",
        help="Read-only PR screenshot publication eligibility and artifact checks",
    )
    precheck.add_argument(
        "--github-output",
        default="",
        help="Append key=value outputs to this GitHub output file",
    )
    precheck.set_defaults(func=_cmd_precheck)

    recheck = subparsers.add_parser(
        "pr-screenshot-recheck",
        help="Verify an eligible PR candidate is still current before publication",
    )
    recheck.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    recheck.add_argument("--pr", required=True)
    recheck.add_argument("--head-sha", required=True)
    recheck.add_argument("--run-id", default="")
    recheck.add_argument("--run-attempt", default="")
    recheck.set_defaults(func=_cmd_recheck)
