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

from .command_runner import CommandResult, run_process
from .validation import sanitize_text

WEB_SCREENSHOTS = "web-screenshots"
DIFF_ARTIFACT = "web-screenshot-diff"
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
) -> PrecheckResult | None:
    payload, error = _gh_api_json(
        f"repos/{repository}/actions/runs/{run_id}", runner, env
    )
    if error:
        return _fatal_error("api-error", error, run_id=run_id)
    if not isinstance(payload, dict):
        return _fatal_error(
            "api-error",
            "Workflow run API returned an unexpected payload.",
            run_id=run_id,
        )
    if payload.get("event") != "pull_request":
        return _ineligible("event-not-pull-request", "Upstream CI run was not a pull request event.", run_id=run_id)
    if payload.get("status") not in {None, "completed"}:
        return _ineligible("run-not-completed", "Upstream CI run has not completed.", run_id=run_id)
    if payload.get("conclusion") == "cancelled":
        return _ineligible("cancelled-run", "Upstream CI run was cancelled.", run_id=run_id)
    expected_head = _env(env, "HEAD_SHA")
    if expected_head and payload.get("head_sha") != expected_head:
        return _ineligible(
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
        return _ineligible(
            "stale-run-attempt",
            "Upstream CI run attempt changed before artifact discovery.",
            run_id=run_id,
        )
    return None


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
    env: dict[str, str], pr_number: int | None, diff_status: str = "absent"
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


def _download_problem(
    repository: str,
    run_id: str,
    screens: Path,
    runner: Runner,
    env: dict[str, str],
) -> tuple[str, str, bool] | None:
    ok, error = _download_artifact(
        repository, run_id, WEB_SCREENSHOTS, screens, runner, env
    )
    if not ok:
        return ("download-failed", error, True)
    png_files, valid_pngs = _validate_screenshot_files(screens)
    if png_files == 0:
        return (
            "artifact-empty",
            "web-screenshots artifact did not contain captured PNG files.",
            False,
        )
    if valid_pngs == 0:
        return (
            "artifact-invalid",
            "web-screenshots artifact PNG files failed validation.",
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


def evaluate_pr_precheck(
    env: dict[str, str],
    *,
    runner: Runner = _default_runner,
) -> PrecheckResult:
    attribution = _attribution_problem(env)
    if attribution is not None:
        return attribution
    repository = _env(env, "REPOSITORY")
    run_id = _env(env, "RUN_ID")
    head_sha = _env(env, "HEAD_SHA")
    verified = _verify_run(repository, run_id, env, runner)
    if verified is not None:
        return verified
    pr_payload, pr_error = _fetch_pr(
        repository, _env(env, "EVENT_PR"), head_sha, runner, env
    )
    if pr_error is not None:
        return pr_error
    pr_number, pr_problem = _validate_pr(pr_payload, repository, head_sha)
    if pr_problem is not None:
        return pr_problem
    base = _base_values(env, pr_number)
    artifacts_payload, artifact_error = _load_artifacts(
        repository, run_id, runner, env
    )
    if artifact_error is not None:
        return artifact_error
    artifact_problem = _artifact_problem(
        _find_artifact(artifacts_payload, WEB_SCREENSHOTS), run_id, head_sha
    )
    if artifact_problem is not None:
        return _problem_result(artifact_problem, base)
    with tempfile.TemporaryDirectory(prefix="pr-screenshot-precheck-") as tmp:
        root = Path(tmp)
        download_problem = _download_problem(
            repository, run_id, root / "screens", runner, env
        )
        if download_problem is not None:
            return _problem_result(download_problem, base)
        diff_status = _check_diff_artifact(
            artifacts_payload, repository, run_id, head_sha, root, runner, env
        )
    base["diff_artifact"] = diff_status
    return _result(
        eligible=True,
        reason="eligible",
        message="Upstream PR run is eligible for screenshot report publication.",
        **base,
    )


def check_current_pr(
    *,
    repository: str,
    pr_number: str,
    head_sha: str,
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
    recheck.set_defaults(func=_cmd_recheck)
