"""Read-only GitHub Actions evidence for main-push affected validation.

Main pushes use the newest successfully validated main ancestor as the
affected base. This module only reads successful workflow runs for ``ci.yml``
on ``main``; scope resolution and git ancestry checks remain in
:mod:`memwell_ci.scope`. Missing or failed evidence never authorizes an
affected no-op.
"""

from __future__ import annotations

import dataclasses
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

DEFAULT_WORKFLOW_FILE = "ci.yml"
DEFAULT_API_URL = "https://api.github.com"
DEFAULT_TIMEOUT = 15
DEFAULT_MAX_RUNS = 50
MAX_RUNS = 100
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
WORKFLOW_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")
MAIN_EVENTS = {"push", "workflow_dispatch"}


class MainValidationEvidenceError(RuntimeError):
    """Raised when successful main validation evidence cannot be read safely."""


@dataclasses.dataclass(frozen=True)
class MainValidationRun:
    head_sha: str
    event: str
    head_branch: str
    conclusion: str
    run_id: int = 0
    created_at: str = ""


def _get_json(url: str, token: str, timeout: int) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "memorywell-ci-cli",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise MainValidationEvidenceError(
            f"GitHub Actions runs API returned HTTP {error.code}."
        ) from error
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as error:
        raise MainValidationEvidenceError(
            f"GitHub Actions runs API was unavailable: {error}"
        ) from error
    if not isinstance(payload, dict):
        raise MainValidationEvidenceError(
            "GitHub Actions runs API returned an unexpected payload."
        )
    return payload


def _validated_workflow_file(workflow_file: str) -> str:
    value = str(workflow_file or "").strip()
    if not value or len(value) > 200 or not WORKFLOW_RE.fullmatch(value):
        raise MainValidationEvidenceError(
            f"Invalid workflow file for main validation evidence: {workflow_file!r}"
        )
    if any(part in {".", ".."} for part in value.split("/")):
        raise MainValidationEvidenceError(
            f"Invalid workflow file for main validation evidence: {workflow_file!r}"
        )
    return value


def _validated_repository(repository: str) -> str:
    repo = str(repository or "").strip()
    parts = repo.split("/")
    if (
        not REPO_RE.fullmatch(repo)
        or len(parts) != 2
        or any(part in {".", ".."} for part in parts)
    ):
        raise MainValidationEvidenceError(
            f"Invalid repository for main validation evidence: {repository!r}"
        )
    return repo


def _runs_url(
    *,
    repository: str,
    workflow_file: str,
    api_url: str,
    max_runs: int,
) -> str:
    repo = _validated_repository(repository)
    base = str(api_url or DEFAULT_API_URL).rstrip("/")
    if not base.startswith(("https://", "http://")):
        raise MainValidationEvidenceError("GitHub API URL must be http(s).")
    quoted_workflow = urllib.parse.quote(
        _validated_workflow_file(workflow_file), safe=""
    )
    query = urllib.parse.urlencode(
        {
            "branch": "main",
            "status": "success",
            "per_page": max_runs,
        }
    )
    return f"{base}/repos/{repo}/actions/workflows/{quoted_workflow}/runs?{query}"


def _attempt_run(raw: Any) -> MainValidationRun | None:
    if not isinstance(raw, dict):
        return None
    head_sha = str(raw.get("head_sha") or "").lower()
    event = str(raw.get("event") or "")
    head_branch = str(raw.get("head_branch") or "")
    conclusion = str(raw.get("conclusion") or "").lower()
    if not SHA_RE.fullmatch(head_sha):
        return None
    if event not in MAIN_EVENTS or head_branch != "main" or conclusion != "success":
        return None
    run_id_raw = raw.get("id")
    run_id = run_id_raw if isinstance(run_id_raw, int) and not isinstance(run_id_raw, bool) else 0
    return MainValidationRun(
        head_sha=head_sha,
        event=event,
        head_branch=head_branch,
        conclusion=conclusion,
        run_id=run_id,
        created_at=str(raw.get("created_at") or ""),
    )


def _parse_runs(payload: dict[str, Any], max_runs: int) -> tuple[MainValidationRun, ...]:
    raw_runs = payload.get("workflow_runs")
    if not isinstance(raw_runs, list):
        raise MainValidationEvidenceError(
            "GitHub Actions runs API response omitted workflow_runs."
        )
    runs: list[MainValidationRun] = []
    seen: set[str] = set()
    for raw in raw_runs[:max_runs]:
        run = _attempt_run(raw)
        if run is None or run.head_sha in seen:
            continue
        seen.add(run.head_sha)
        runs.append(run)
    return tuple(runs)


def fetch_successful_main_runs(
    repository: str,
    token: str = "",
    *,
    workflow_file: str = DEFAULT_WORKFLOW_FILE,
    api_url: str = DEFAULT_API_URL,
    timeout: int = DEFAULT_TIMEOUT,
    max_runs: int = DEFAULT_MAX_RUNS,
    get_json: Callable[[str, str, int], dict[str, Any]] = _get_json,
) -> tuple[MainValidationRun, ...]:
    """Return recent successful ``ci`` runs on main, newest first."""
    if max_runs <= 0 or max_runs > MAX_RUNS:
        raise MainValidationEvidenceError(
            f"max_runs must be between 1 and {MAX_RUNS}."
        )
    url = _runs_url(
        repository=repository,
        workflow_file=workflow_file,
        api_url=api_url,
        max_runs=max_runs,
    )
    payload = get_json(url, token, timeout)
    return _parse_runs(payload, max_runs)


def load_successful_main_heads(
    repository: str,
    token: str = "",
    *,
    workflow_file: str = DEFAULT_WORKFLOW_FILE,
    api_url: str = DEFAULT_API_URL,
    timeout: int = DEFAULT_TIMEOUT,
    max_runs: int = DEFAULT_MAX_RUNS,
    get_json: Callable[[str, str, int], dict[str, Any]] = _get_json,
) -> tuple[tuple[str, ...], str]:
    """Load successful main run heads, returning an explicit evidence reason."""
    try:
        runs = fetch_successful_main_runs(
            repository,
            token,
            workflow_file=workflow_file,
            api_url=api_url,
            timeout=timeout,
            max_runs=max_runs,
            get_json=get_json,
        )
    except MainValidationEvidenceError:
        return (), "main-validation-evidence-unavailable"
    return tuple(run.head_sha for run in runs), ""
