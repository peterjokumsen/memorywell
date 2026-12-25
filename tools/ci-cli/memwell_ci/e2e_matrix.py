"""Validated Nx E2E project matrices, manifests and run evidence.

The matrix is derived from Nx's own ``e2e`` task planning. It never matches
folder names or hardcodes project inventory: every planned entry is an actual
selected Nx project with an ``e2e`` task for the expected platform tag. Invalid,
duplicate, unexpected or oversized matrices fail closed or fall back to the
documented serial execution mode.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

from . import preflight
from .validation import sanitize_text

MATRIX_SCHEMA_VERSION = 1
EVIDENCE_SCHEMA_VERSION = 1
SUITE_PLATFORMS = {"web": "angular", "bff": "dotnet"}
PLATFORM_SUITES = {"angular": "web", "dotnet": "bff"}
PLATFORM_TOOLS = {
    "angular": ("node", "install-node-deps", "go", "playwright"),
    "dotnet": (
        "node",
        "install-node-deps",
        "dotnet",
        "restore-dotnet",
        "go",
        "functions",
    ),
}
MATRIX_STATUSES = {
    "planned",
    "empty",
    "not-applicable",
    "conservative",
    "invalid",
}
EVIDENCE_STATUSES = {"success", "failure", "cancelled", "skipped"}
EXECUTION_MODES = {"serial", "parallel"}
CALLERS = {"ci", "nightly"}
MAX_MATRIX_PROJECTS = 50
MAX_MATRIX_OUTPUT_CHARS = 60000
MAX_PARALLEL_LIMIT = 10
DEFAULT_MAX_PARALLEL = 3
DEFAULT_TIMEOUT = 300
PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
RUN_ID_RE = re.compile(r"^\d{1,30}$")
REASON_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
ALLOWED_ENTRY_KEYS = {
    "id",
    "suite",
    "platform",
    "project",
    "target",
    "artifactKey",
    "toolchain",
}


def utc_now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


@dataclasses.dataclass(frozen=True)
class MatrixBundle:
    manifest: dict[str, Any]
    matrix: dict[str, Any]


def valid_project_name(project: str) -> bool:
    return (
        isinstance(project, str)
        and bool(PROJECT_RE.fullmatch(project))
        and ".." not in project
    )


def _valid_head(head: str) -> bool:
    return bool(SHA_RE.fullmatch(head or ""))


def _valid_reason(reason: str) -> bool:
    return bool(REASON_RE.fullmatch(reason or ""))


def _normalize_run_value(value: str | int | None, *, default: str) -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    if RUN_ID_RE.fullmatch(text):
        return text
    return ""


def _entry_toolchain(platform: str) -> str:
    return ",".join(PLATFORM_TOOLS[platform])


def _matrix_entry(suite: str, platform: str, project: str) -> dict[str, str]:
    return {
        "id": f"{suite}:{project}",
        "suite": suite,
        "platform": platform,
        "project": project,
        "target": "e2e",
        "artifactKey": project,
        "toolchain": _entry_toolchain(platform),
    }


def _manifest(
    *,
    suite: str,
    platform: str,
    status: str,
    reason: str,
    mode: str,
    base: str,
    head: str,
    run_id: str,
    run_attempt: str,
    caller: str,
    capture_screenshots: bool,
    projects: list[str],
) -> dict[str, Any]:
    return {
        "schemaVersion": MATRIX_SCHEMA_VERSION,
        "suite": suite,
        "platform": platform,
        "status": status,
        "reason": sanitize_text(reason or "unknown", 200),
        "mode": mode,
        "base": base,
        "head": head,
        "candidate": head,
        "runId": run_id,
        "runAttempt": run_attempt,
        "caller": caller,
        "captureScreenshots": bool(capture_screenshots),
        "toolchain": list(PLATFORM_TOOLS[platform]),
        "expectedProjects": projects,
        "expectedProjectCount": len(projects),
        "truncated": False,
    }


def _empty_bundle(
    *,
    suite: str,
    platform: str,
    status: str,
    reason: str,
    mode: str,
    base: str,
    head: str,
    run_id: str,
    run_attempt: str,
    caller: str,
    capture_screenshots: bool,
    truncated: bool = False,
) -> MatrixBundle:
    normalized_run = _normalize_run_value(run_id, default="")
    normalized_attempt = _normalize_run_value(run_attempt, default="1") or "1"
    manifest = _manifest(
        suite=suite,
        platform=platform,
        status=status,
        reason=reason,
        mode=mode,
        base=base,
        head=head,
        run_id=normalized_run,
        run_attempt=normalized_attempt,
        caller=caller,
        capture_screenshots=capture_screenshots,
        projects=[],
    )
    manifest["truncated"] = truncated
    return MatrixBundle(manifest=manifest, matrix={"include": []})


def _bounded_fallback(
    *,
    suite: str,
    platform: str,
    reason: str,
    mode: str,
    base: str,
    head: str,
    run_id: str,
    run_attempt: str,
    caller: str,
    capture_screenshots: bool,
    truncated: bool,
) -> MatrixBundle:
    return _empty_bundle(
        suite=suite,
        platform=platform,
        status="conservative",
        reason=reason,
        mode=mode,
        base=base,
        head=head,
        run_id=run_id,
        run_attempt=run_attempt,
        caller=caller,
        capture_screenshots=capture_screenshots,
        truncated=truncated,
    )


def _matrix_identity_problem(
    *,
    suite: str,
    platform: str,
    mode: str,
    base: str,
    head: str,
    reasons: tuple[str, str, str],
) -> str:
    if SUITE_PLATFORMS.get(suite) != platform or platform not in PLATFORM_TOOLS:
        return "invalid-suite-platform"
    if mode not in {"affected", "full"}:
        return "invalid-scope-mode"
    if (
        not _valid_head(head)
        or (mode == "affected" and not _valid_head(base))
        or (mode == "full" and bool(base))
    ):
        return "invalid-scope-identity"
    if any(not _valid_reason(value) for value in reasons if value):
        return "invalid-scope-reason"
    return ""


def _select_planned_projects(
    outcome: preflight.PlanOutcome, platform: str
) -> tuple[list[str], str]:
    projects = list(outcome.e2e_projects)
    if len(projects) != len(set(projects)):
        return [], "duplicate-project"
    platform_map = dict(outcome.project_platforms)
    for project in projects:
        if not valid_project_name(project):
            return [], "invalid-project-identity"
        if platform_map.get(project) != platform:
            return [], "invalid-project-platform"
    return sorted(projects), ""


def _entry_problem(
    entry: Any, suite: str, platform: str
) -> str:
    if not isinstance(entry, dict):
        return "matrix entry must be an object"
    if set(entry) != ALLOWED_ENTRY_KEYS:
        return "matrix entry has unexpected or missing keys"
    project = entry.get("project")
    if not valid_project_name(str(project or "")):
        return "matrix entry project identity is invalid"
    expected = _matrix_entry(suite, platform, str(project))
    if entry != expected:
        return f"matrix entry identity mismatch for {project}"
    return ""


def _bundle_size_problem(bundle: MatrixBundle) -> bool:
    include = bundle.matrix.get("include")
    if not isinstance(include, list) or len(include) > MAX_MATRIX_PROJECTS:
        return True
    rendered = json.dumps(bundle.manifest, separators=(",", ":")) + json.dumps(
        bundle.matrix, separators=(",", ":")
    )
    return len(rendered) > MAX_MATRIX_OUTPUT_CHARS


def build_matrix_bundle(
    *,
    suite: str,
    platform: str,
    projects: list[str],
    status: str,
    reason: str,
    mode: str,
    base: str,
    head: str,
    run_id: str | int | None = "",
    run_attempt: str | int | None = "",
    caller: str = "ci",
    capture_screenshots: bool = False,
) -> MatrixBundle:
    normalized_run = _normalize_run_value(run_id, default="")
    normalized_attempt = _normalize_run_value(run_attempt, default="1") or "1"
    identity_problem = _matrix_identity_problem(
        suite=suite,
        platform=platform,
        mode=mode,
        base=base,
        head=head,
        reasons=(reason,),
    )
    if caller not in CALLERS or identity_problem:
        return _empty_bundle(
            suite=suite,
            platform=platform,
            status="invalid",
            reason=identity_problem or "invalid-caller",
            mode=mode,
            base=base,
            head=head,
            run_id=normalized_run,
            run_attempt=normalized_attempt,
            caller="ci",
            capture_screenshots=capture_screenshots,
        )
    if status in {"empty", "not-applicable", "conservative", "invalid"}:
        return _empty_bundle(
            suite=suite,
            platform=platform,
            status=status,
            reason=reason,
            mode=mode,
            base=base,
            head=head,
            run_id=normalized_run,
            run_attempt=normalized_attempt,
            caller=caller,
            capture_screenshots=capture_screenshots,
        )
    unique = sorted(set(projects))
    invalid = [project for project in unique if not valid_project_name(project)]
    if invalid or len(unique) != len(projects):
        return _bounded_fallback(
            suite=suite,
            platform=platform,
            reason="invalid-project-identity",
            mode=mode,
            base=base,
            head=head,
            run_id=normalized_run,
            run_attempt=normalized_attempt,
            caller=caller,
            capture_screenshots=capture_screenshots,
            truncated=False,
        )
    entries = [_matrix_entry(suite, platform, project) for project in unique]
    manifest = _manifest(
        suite=suite,
        platform=platform,
        status="planned",
        reason=reason,
        mode=mode,
        base=base,
        head=head,
        run_id=normalized_run,
        run_attempt=normalized_attempt,
        caller=caller,
        capture_screenshots=capture_screenshots,
        projects=unique,
    )
    bundle = MatrixBundle(manifest=manifest, matrix={"include": entries})
    if _bundle_size_problem(bundle):
        return _bounded_fallback(
            suite=suite,
            platform=platform,
            reason="matrix-output-bound-exceeded",
            mode=mode,
            base=base,
            head=head,
            run_id=normalized_run,
            run_attempt=normalized_attempt,
            caller=caller,
            capture_screenshots=capture_screenshots,
            truncated=True,
        )
    return bundle


def matrix_from_outcome(
    outcome: preflight.PlanOutcome,
    *,
    suite: str,
    platform: str,
    mode: str,
    base: str,
    head: str,
    reason: str,
    policy_excluded: bool = False,
    run_id: str | int | None = "",
    run_attempt: str | int | None = "",
    caller: str = "ci",
    capture_screenshots: bool = False,
) -> MatrixBundle:
    common = {
        "suite": suite,
        "platform": platform,
        "mode": mode,
        "base": base,
        "head": head,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "caller": caller,
        "capture_screenshots": capture_screenshots,
    }
    if policy_excluded:
        return _empty_bundle(
            **common,
            status="not-applicable",
            reason=reason or "main-ci-e2e-excluded",
        )
    if outcome.conservative:
        return _empty_bundle(
            **common,
            status="conservative",
            reason=reason or outcome.reason or "conservative",
        )
    if not outcome.e2e_projects:
        return _empty_bundle(
            **common,
            status="empty",
            reason=reason or outcome.reason or "no-tasks",
        )
    projects, problem = _select_planned_projects(outcome, platform)
    if problem:
        return _empty_bundle(
            **common,
            status="conservative",
            reason=problem,
        )
    return build_matrix_bundle(
        **common,
        projects=projects,
        status="planned",
        reason=reason or outcome.reason or "planned",
    )


def validate_matrix_payload(
    manifest_raw: Any,
    matrix_raw: Any,
    *,
    expected_suite: str = "",
    expected_platform: str = "",
    expected_candidate: str = "",
    expected_run_id: str = "",
    expected_run_attempt: str = "",
) -> list[str]:
    manifest, error = _load_object(manifest_raw, "manifest")
    if error:
        return [error]
    matrix, error = _load_object(matrix_raw, "matrix")
    if error:
        return [error]
    errors: list[str] = []
    _validate_manifest_header(
        manifest,
        errors,
        expected_suite=expected_suite,
        expected_platform=expected_platform,
        expected_candidate=expected_candidate,
        expected_run_id=expected_run_id,
        expected_run_attempt=expected_run_attempt,
    )
    projects = _validate_expected_projects(manifest, errors)
    _validate_matrix_entries(
        manifest, matrix, projects, errors
    )
    return errors


def _load_object(raw: Any, label: str) -> tuple[dict[str, Any], str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as error:
            return {}, f"{label} JSON is malformed: {error}"
    if not isinstance(raw, dict):
        return {}, f"{label} must be a JSON object"
    return raw, ""


def _validate_manifest_header(
    manifest: dict[str, Any],
    errors: list[str],
    *,
    expected_suite: str,
    expected_platform: str,
    expected_candidate: str,
    expected_run_id: str,
    expected_run_attempt: str,
) -> None:
    _validate_manifest_identity(
        manifest,
        errors,
        expected_suite=expected_suite,
        expected_platform=expected_platform,
        expected_candidate=expected_candidate,
    )
    _validate_manifest_scope(manifest, errors)
    _validate_manifest_run(
        manifest, errors, expected_run_id, expected_run_attempt
    )


def _validate_manifest_identity(
    manifest: dict[str, Any],
    errors: list[str],
    *,
    expected_suite: str,
    expected_platform: str,
    expected_candidate: str,
) -> None:
    if manifest.get("schemaVersion") != MATRIX_SCHEMA_VERSION:
        errors.append("manifest schemaVersion is unsupported")
    suite = manifest.get("suite")
    platform = manifest.get("platform")
    if SUITE_PLATFORMS.get(str(suite)) != platform:
        errors.append("manifest suite/platform identity is invalid")
    if expected_suite and suite != expected_suite:
        errors.append("manifest suite mismatch")
    if expected_platform and platform != expected_platform:
        errors.append("manifest platform mismatch")
    status = manifest.get("status")
    if status not in MATRIX_STATUSES or status == "invalid":
        errors.append("manifest status is not executable")
    candidate = manifest.get("candidate")
    if expected_candidate and candidate != expected_candidate:
        errors.append("manifest candidate mismatch")


def _validate_manifest_scope(manifest: dict[str, Any], errors: list[str]) -> None:
    mode = manifest.get("mode")
    base = str(manifest.get("base") or "")
    head = str(manifest.get("head") or "")
    if mode not in {"affected", "full"}:
        errors.append("manifest mode is invalid")
    if not _valid_head(head) or manifest.get("candidate") != head:
        errors.append("manifest candidate/head identity is invalid")
    if mode == "affected" and not _valid_head(base):
        errors.append("manifest affected base is invalid")
    if mode == "full" and base:
        errors.append("manifest full mode must not carry a base")
    if not _valid_reason(str(manifest.get("reason") or "")):
        errors.append("manifest reason is invalid")


def _validate_manifest_run_identity(
    manifest: dict[str, Any],
    errors: list[str],
    expected_run_id: str,
    expected_run_attempt: str,
) -> None:
    run_id = str(manifest.get("runId") or "")
    attempt = str(manifest.get("runAttempt") or "")
    if run_id and not RUN_ID_RE.fullmatch(run_id):
        errors.append("manifest runId is invalid")
    if not RUN_ID_RE.fullmatch(attempt) or attempt == "0":
        errors.append("manifest runAttempt is invalid")
    if expected_run_id and run_id != expected_run_id:
        errors.append("manifest runId mismatch")
    if expected_run_attempt and attempt != expected_run_attempt:
        errors.append("manifest runAttempt mismatch")


def _validate_manifest_flags_and_toolchain(
    manifest: dict[str, Any], errors: list[str]
) -> None:
    if manifest.get("caller") not in CALLERS:
        errors.append("manifest caller is invalid")
    for key in ("captureScreenshots", "truncated"):
        if not isinstance(manifest.get(key), bool):
            errors.append(f"manifest {key} must be boolean")
    platform = str(manifest.get("platform") or "")
    expected_toolchain = PLATFORM_TOOLS.get(platform)
    if expected_toolchain and manifest.get("toolchain") != list(expected_toolchain):
        errors.append("manifest toolchain metadata is invalid")


def _validate_manifest_run(
    manifest: dict[str, Any],
    errors: list[str],
    expected_run_id: str,
    expected_run_attempt: str,
) -> None:
    _validate_manifest_run_identity(
        manifest, errors, expected_run_id, expected_run_attempt
    )
    _validate_manifest_flags_and_toolchain(manifest, errors)


def _validate_expected_projects(
    manifest: dict[str, Any], errors: list[str]
) -> list[str]:
    expected = manifest.get("expectedProjects")
    count = manifest.get("expectedProjectCount")
    if not isinstance(expected, list) or len(expected) > MAX_MATRIX_PROJECTS:
        errors.append("manifest expectedProjects must be a bounded list")
        return []
    if not all(isinstance(item, str) and valid_project_name(item) for item in expected):
        errors.append("manifest expectedProjects contains an invalid project identity")
        return []
    if expected != sorted(set(expected)):
        errors.append("manifest expectedProjects must be unique and sorted")
    if count != len(expected):
        errors.append("manifest expectedProjectCount does not match expectedProjects")
    status = manifest.get("status")
    if status == "planned" and not expected:
        errors.append("planned manifest must declare at least one expected project")
    if status in {"empty", "not-applicable", "conservative"} and expected:
        errors.append("non-planned manifest must not declare expected projects")
    return expected


def _validate_matrix_entries(
    manifest: dict[str, Any],
    matrix: dict[str, Any],
    expected: list[str],
    errors: list[str],
) -> None:
    if set(matrix) != {"include"}:
        errors.append("matrix must contain only include")
    include = matrix.get("include")
    if not isinstance(include, list) or len(include) > MAX_MATRIX_PROJECTS:
        errors.append("matrix include must be a bounded list")
        return
    projects: list[str] = []
    for entry in include:
        problem = _entry_problem(
            entry, str(manifest.get("suite") or ""), str(manifest.get("platform") or "")
        )
        if problem:
            errors.append(problem)
            continue
        projects.append(str(entry["project"]))
    if projects != sorted(set(projects)):
        errors.append("matrix include projects must be unique and sorted")
    if projects != expected:
        errors.append("matrix include does not match manifest expectedProjects")


def _validate_config(mode: str, max_parallel: str | int) -> tuple[str, str]:
    normalized_mode = str(mode or "").strip().lower() or "serial"
    if normalized_mode not in EXECUTION_MODES:
        raise ValueError(
            f"Unsupported E2E execution mode {mode!r}; expected serial or parallel."
        )
    raw = str(max_parallel if max_parallel is not None else "").strip()
    if not raw:
        raw = str(DEFAULT_MAX_PARALLEL)
    if not re.fullmatch(r"[1-9]\d?", raw):
        raise ValueError(f"Invalid E2E max-parallel value {max_parallel!r}.")
    value = int(raw)
    if value > MAX_PARALLEL_LIMIT:
        raise ValueError(
            f"E2E max-parallel {value} exceeds the bounded limit {MAX_PARALLEL_LIMIT}."
        )
    return normalized_mode, str(value)


def _output_line(key: str, value: str) -> str:
    cleaned = str(value).replace("\n", " ").replace("\r", " ")
    return f"{key}={cleaned}"


def bundle_output_lines(
    suite: str, bundle: MatrixBundle
) -> list[str]:
    manifest = bundle.manifest
    status = str(manifest.get("status") or "invalid")
    applicable = status not in {"empty", "not-applicable"}
    lines = [
        _output_line(f"has_{suite}_e2e", "true" if applicable else "false"),
        _output_line(f"{suite}_e2e_status", status),
        _output_line(f"{suite}_e2e_reason", str(manifest.get("reason") or "")),
        _output_line(
            f"{suite}_e2e_project_count", str(manifest.get("expectedProjectCount", 0))
        ),
        _output_line(
            f"{suite}_e2e_matrix",
            json.dumps(bundle.matrix, separators=(",", ":")),
        ),
        _output_line(
            f"{suite}_e2e_manifest",
            json.dumps(manifest, separators=(",", ":")),
        ),
    ]
    return lines


def config_output_lines(mode: str, max_parallel: str) -> list[str]:
    return [
        _output_line("e2e_execution_mode", mode),
        _output_line("e2e_max_parallel", max_parallel),
    ]


def write_output_lines(path: str, lines: list[str]) -> None:
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as output:
        output.write("\n".join(lines))
        output.write("\n")


def _evidence_directory(evidence_dir: Path, suite: str) -> Path | None:
    if suite == "web":
        return evidence_dir / "web"
    if suite == "bff":
        return evidence_dir / "bff"
    return None


def _safe_evidence_files(
    evidence_dir: Path, suite: str
) -> tuple[Path, list[Path]]:
    candidate_dir = _evidence_directory(evidence_dir, suite)
    if candidate_dir is None:
        return evidence_dir.resolve(), []
    base = evidence_dir.resolve()
    try:
        resolved_dir = candidate_dir.resolve()
        relative = resolved_dir.relative_to(base)
    except (OSError, ValueError):
        return base, []
    if len(relative.parts) != 1:
        return base, []
    files: list[Path] = []
    for path in sorted(candidate_dir.glob("*.json")):
        try:
            resolved_file = path.resolve()
        except OSError:
            continue
        if resolved_file.parent != resolved_dir or path.is_symlink():
            continue
        files.append(resolved_file)
    return resolved_dir, files


def _read_evidence_payload(
    path: Path, resolved_dir: Path
) -> tuple[dict[str, Any], str]:
    try:
        resolved = path.resolve()
        resolved.relative_to(resolved_dir)
    except (OSError, ValueError):
        return {}, f"evidence {path.name} escapes its directory"
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return {}, f"evidence {path.name} is unreadable: {error}"
    if not isinstance(raw, dict):
        return {}, f"evidence {path.name} must be a JSON object"
    return raw, ""


def _validate_evidence_payload(
    raw: dict[str, Any],
    manifest: dict[str, Any],
    project: str,
) -> list[str]:
    errors: list[str] = []
    expected = {
        "schemaVersion": EVIDENCE_SCHEMA_VERSION,
        "suite": manifest.get("suite"),
        "platform": manifest.get("platform"),
        "project": project,
        "target": "e2e",
        "candidate": manifest.get("candidate"),
        "runId": manifest.get("runId"),
        "runAttempt": manifest.get("runAttempt"),
    }
    for key, value in expected.items():
        if raw.get(key) != value:
            errors.append(f"evidence {project}.{key} mismatch")
    if raw.get("status") not in EVIDENCE_STATUSES:
        errors.append(f"evidence {project}.status is invalid")
    return errors


JUNIT_PATH_RE = re.compile(
    r"^dist/\.playwright/(apps|backends)/[A-Za-z0-9][A-Za-z0-9._-]{0,99}/junit\.xml$"
)


def _discover_junit_files(root: Path, suite: str) -> tuple[str, ...]:
    if suite not in SUITE_PLATFORMS:
        return ()
    subdir = "apps" if suite == "web" else "backends"
    base = root / "dist" / ".playwright" / subdir
    if not base.is_dir():
        return ()
    resolved_root = root.resolve()
    files: list[str] = []
    for path in sorted(base.glob("*/junit.xml")):
        try:
            resolved = path.resolve()
            relative = resolved.relative_to(resolved_root).as_posix()
        except (OSError, ValueError):
            continue
        if not resolved.is_file() or resolved.stat().st_size <= 0:
            continue
        if not JUNIT_PATH_RE.fullmatch(relative):
            continue
        files.append(relative)
    return tuple(files)


def _junit_assignment_errors(
    raw: dict[str, Any], project: str, discovered: set[str]
) -> list[str]:
    raw_files = raw.get("junitFiles")
    if not isinstance(raw_files, list) or not raw_files:
        return [f"missing-junit:{project}"]
    if len(raw_files) > 10 or not all(isinstance(item, str) for item in raw_files):
        return [f"invalid-junit-files:{project}"]
    if len(set(raw_files)) != len(raw_files) or any(
        not JUNIT_PATH_RE.fullmatch(item) for item in raw_files
    ):
        return [f"invalid-junit-files:{project}"]
    if any(item not in discovered for item in raw_files):
        return [f"missing-junit:{project}"]
    return []


def _validate_expected_junit_assignments(
    payloads: dict[str, dict[str, Any]],
    expected: list[str],
    root: Path,
    suite: str,
) -> list[str]:
    discovered_junit = set(_discover_junit_files(root, suite))
    claimed_junit: set[str] = set()
    errors: list[str] = []
    for project in (str(item) for item in expected):
        raw = payloads.get(project)
        if raw is None:
            errors.append(f"missing-junit:{project}")
            continue
        junit_errors = _junit_assignment_errors(raw, project, discovered_junit)
        errors.extend(junit_errors)
        if junit_errors:
            continue
        for item in raw.get("junitFiles") or []:
            if item in claimed_junit:
                errors.append(f"duplicate-junit:{project}")
            claimed_junit.add(str(item))
    return errors


def project_evidence_document(
    *,
    suite: str,
    platform: str,
    project: str,
    candidate: str,
    run_id: str,
    run_attempt: str,
    status: str,
    junit_files: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    normalized = str(status or "").strip().lower()
    if normalized not in EVIDENCE_STATUSES:
        raise ValueError(f"Unsupported E2E project status {status!r}.")
    if suite not in SUITE_PLATFORMS or SUITE_PLATFORMS[suite] != platform:
        raise ValueError("Invalid suite/platform for E2E project evidence.")
    if not valid_project_name(project):
        raise ValueError(f"Invalid E2E project identity {project!r}.")
    if not _valid_head(candidate):
        raise ValueError("E2E project evidence requires a full candidate SHA.")
    normalized_files = [str(item) for item in junit_files]
    if len(normalized_files) > 10 or any(
        not JUNIT_PATH_RE.fullmatch(item) for item in normalized_files
    ):
        raise ValueError("E2E project evidence contains invalid JUnit paths.")
    return {
        "schemaVersion": EVIDENCE_SCHEMA_VERSION,
        "suite": suite,
        "platform": platform,
        "project": project,
        "target": "e2e",
        "candidate": candidate,
        "runId": str(run_id or ""),
        "runAttempt": str(run_attempt or ""),
        "status": normalized,
        "junitFiles": normalized_files,
    }


def _evidence_discovery_errors(
    discovered: list[str], expected: list[str]
) -> list[str]:
    expected_names = sorted(str(item) for item in expected)
    if sorted(discovered) == expected_names:
        return []
    errors: list[str] = []
    missing = sorted(set(expected_names) - set(discovered))
    unexpected = sorted(set(discovered) - set(expected_names))
    if missing:
        errors.append(f"missing-project-evidence:{','.join(missing)}")
    if unexpected:
        errors.append(f"unexpected-project-evidence:{','.join(unexpected)}")
    return errors


def _load_discovered_evidence(
    evidence_dir: Path, suite: str
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    resolved_dir, files = _safe_evidence_files(evidence_dir, suite)
    payloads: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for path in files:
        raw, error = _read_evidence_payload(path, resolved_dir)
        if error:
            errors.append(error)
            continue
        payloads[path.stem] = raw
    return payloads, errors


def _collect_project_statuses(
    manifest: dict[str, Any],
    expected: list[str],
    evidence_dir: Path,
    suite: str,
) -> tuple[list[str], list[str], list[str], dict[str, dict[str, Any]]]:
    payloads, errors = _load_discovered_evidence(evidence_dir, suite)
    errors.extend(_evidence_discovery_errors(list(payloads), expected))
    failed: list[str] = []
    statuses: list[str] = []
    for project in (str(item) for item in expected):
        raw = payloads.get(project)
        if raw is None:
            failed.append(project)
            continue
        errors.extend(_validate_evidence_payload(raw, manifest, project))
        status = str(raw.get("status") or "")
        if status not in EVIDENCE_STATUSES:
            errors.append(f"evidence {project}.status is invalid")
        statuses.append(status)
        if status != "success":
            failed.append(project)
    return failed, statuses, errors, payloads


def _normalized_projects_result(projects_status: str, errors: list[str]) -> str:
    normalized = str(projects_status or "").strip().lower()
    if normalized not in EVIDENCE_STATUSES:
        errors.append(f"invalid-projects-result:{projects_status}")
    return normalized


def _capture_outcome(
    normalized_status: str, failed: list[str], errors: list[str]
) -> str:
    if normalized_status == "cancelled":
        return "cancelled"
    if normalized_status == "success" and not failed and not errors:
        return "success"
    return "failure"


def validate_results(
    *,
    manifest: dict[str, Any],
    evidence_dir: Path,
    root: Path,
    projects_status: str,
) -> tuple[dict[str, Any], list[str]]:
    suite = str(manifest.get("suite") or "")
    expected = manifest.get("expectedProjects")
    if not isinstance(expected, list) or not expected:
        return (
            {
                "valid": True,
                "captureOutcome": "skipped",
                "expectedProjectCount": 0,
                "failedProjects": [],
            },
            [],
        )
    errors: list[str] = []
    failed, statuses, project_errors, payloads = _collect_project_statuses(
        manifest, expected, evidence_dir, suite
    )
    errors.extend(project_errors)
    errors.extend(_validate_expected_junit_assignments(payloads, expected, root, suite))
    normalized_status = _normalized_projects_result(projects_status, errors)
    if normalized_status == "success" and any(
        status != "success" for status in statuses
    ):
        errors.append("project-status-mismatch")
    result = {
        "valid": not errors,
        "captureOutcome": _capture_outcome(normalized_status, failed, errors),
        "expectedProjectCount": len(expected),
        "failedProjects": failed,
        "failedProjectCount": len(failed),
        "result": normalized_status,
    }
    return result, errors


def build_nightly_e2e_plan(
    *,
    head: str,
    suite: str = "all",
    reason: str = "nightly-full-inventory",
    caller: str = "nightly",
    run_id: str | int | None = "",
    run_attempt: str | int | None = "",
    capture_screenshots: bool = True,
    timeout: int = DEFAULT_TIMEOUT,
    root: Path | None = None,
    runner: Callable[..., tuple[int, str]] = preflight._default_runner,
) -> dict[str, Any]:
    selected = list(SUITE_PLATFORMS) if suite == "all" else [suite]
    suites: dict[str, dict[str, Any]] = {}
    for name in selected:
        if name not in SUITE_PLATFORMS:
            raise ValueError(f"Unsupported E2E suite {name!r}.")
        platform = SUITE_PLATFORMS[name]
        outcome = preflight.plan_tasks(
            mode="full",
            targets=("e2e",),
            platform=platform,
            timeout=timeout,
            root=root,
            runner=runner,
        )
        bundle = matrix_from_outcome(
            outcome,
            suite=name,
            platform=platform,
            mode="full",
            base="",
            head=head,
            reason=reason,
            run_id=run_id,
            run_attempt=run_attempt,
            caller=caller,
            capture_screenshots=capture_screenshots,
        )
        suites[name] = {
            "manifest": bundle.manifest,
            "matrix": bundle.matrix,
        }
    return {
        "schemaVersion": MATRIX_SCHEMA_VERSION,
        "generatedAt": utc_now(),
        "head": head,
        "reason": reason,
        "suites": suites,
    }


def _parse_json_file(path: str, label: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read {label} {path}: {error}") from error


def _execution_config_command(args: argparse.Namespace) -> int:
    try:
        mode, max_parallel = _validate_config(args.mode, args.max_parallel)
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    lines = config_output_lines(mode, max_parallel)
    write_output_lines(args.github_output, lines)
    for line in lines:
        print(line)
    return 0


def resolve_run_mode(manifest: dict[str, Any], requested_mode: str) -> str:
    status = str(manifest.get("status") or "invalid")
    if status in {"empty", "not-applicable"}:
        return "skip"
    if status == "conservative" or requested_mode == "serial":
        return "serial"
    if status == "planned" and requested_mode == "parallel":
        return "parallel"
    return "invalid"


def _matrix_validate_command(args: argparse.Namespace) -> int:
    try:
        manifest = _parse_json_file(args.manifest, "manifest")
        matrix = _parse_json_file(args.matrix, "matrix")
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    errors = validate_matrix_payload(
        manifest,
        matrix,
        expected_suite=args.suite,
        expected_platform=args.platform,
        expected_candidate=args.candidate_sha,
        expected_run_id=args.run_id,
        expected_run_attempt=args.run_attempt,
    )
    if errors:
        for error in errors:
            print(f"::error::E2E matrix validation failed: {error}", file=sys.stderr)
        return 1
    requested_mode = str(args.execution_mode or "serial").strip().lower()
    run_mode = resolve_run_mode(manifest, requested_mode)
    if run_mode == "invalid":
        print(
            "::error::E2E matrix/execution mode cannot be scheduled safely.",
            file=sys.stderr,
        )
        return 1
    lines = [
        _output_line("matrix_status", str(manifest.get("status") or "")),
        _output_line(
            "project_count", str(manifest.get("expectedProjectCount", 0))
        ),
        _output_line("run_mode", run_mode),
    ]
    write_output_lines(args.github_output, lines)
    print(
        f"Validated E2E matrix: {manifest.get('suite')}/{manifest.get('platform')} "
        f"status={manifest.get('status')} projects={manifest.get('expectedProjectCount')} "
        f"run_mode={run_mode}"
    )
    return 0


def _matrix_project_evidence_command(args: argparse.Namespace) -> int:
    try:
        junit_files = _discover_junit_files(
            Path(getattr(args, "root", "") or "."), args.suite
        )
        document = project_evidence_document(
            suite=args.suite,
            platform=args.platform,
            project=args.project,
            candidate=args.candidate_sha,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            status=args.status,
            junit_files=junit_files,
        )
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        f"{json.dumps(document, indent=2, sort_keys=True)}\n", encoding="utf-8"
    )
    return 0


def _matrix_validate_results_command(args: argparse.Namespace) -> int:
    try:
        manifest = _parse_json_file(args.manifest, "manifest")
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    if not isinstance(manifest, dict):
        print("::error::Manifest must be a JSON object", file=sys.stderr)
        return 1
    result, errors = validate_results(
        manifest=manifest,
        evidence_dir=Path(args.evidence_dir),
        root=Path(args.root or "."),
        projects_status=args.projects_result,
    )
    for error in errors:
        print(f"::error::E2E result validation failed: {error}", file=sys.stderr)
    if result["failedProjects"]:
        print(
            "::error::Failed E2E project(s): "
            + ", ".join(str(item) for item in result["failedProjects"]),
            file=sys.stderr,
        )
    lines = [
        _output_line("valid", "true" if result["valid"] else "false"),
        _output_line("capture_outcome", result["captureOutcome"]),
        _output_line(
            "failed_projects", ",".join(str(item) for item in result["failedProjects"])
        ),
    ]
    write_output_lines(args.github_output, lines)
    for line in lines:
        print(line)
    return 0 if result["valid"] else 1


def _e2e_plan_command(args: argparse.Namespace) -> int:
    head = (args.head or os.environ.get("GITHUB_SHA", "")).strip().lower()
    if not SHA_RE.fullmatch(head):
        print("::error::e2e-plan requires a full 40-character --head SHA", file=sys.stderr)
        return 1
    run_id = args.run_id or os.environ.get("GITHUB_RUN_ID", "")
    run_attempt = args.run_attempt or os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    plan = build_nightly_e2e_plan(
        head=head,
        suite=args.suite,
        reason=args.reason,
        caller=args.caller,
        run_id=run_id,
        run_attempt=run_attempt,
        capture_screenshots=args.capture_screenshots == "true",
        timeout=args.timeout,
        root=Path(args.root).expanduser() if args.root else None,
    )
    lines: list[str] = []
    for name, payload in plan["suites"].items():
        bundle = MatrixBundle(
            manifest=payload["manifest"], matrix=payload["matrix"]
        )
        lines.extend(bundle_output_lines(name, bundle))
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            f"{json.dumps(plan, indent=2, sort_keys=True)}\n", encoding="utf-8"
        )
    write_output_lines(args.github_output, lines)
    print("\n".join(lines))
    return 0


def _configure_config_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "e2e-config",
        help="Validate E2E execution mode and bounded max-parallel configuration",
    )
    parser.add_argument("--mode", default="serial")
    parser.add_argument("--max-parallel", default=str(DEFAULT_MAX_PARALLEL))
    parser.add_argument("--github-output", default="")
    parser.set_defaults(func=_execution_config_command)


def _configure_plan_parser(subparsers: Any) -> None:
    plan_parser = subparsers.add_parser(
        "e2e-plan",
        help="Plan the full nightly E2E project inventory and validated matrices",
    )
    plan_parser.add_argument("--head", default="")
    plan_parser.add_argument("--suite", choices=("all", "web", "bff"), default="all")
    plan_parser.add_argument("--reason", default="nightly-full-inventory")
    plan_parser.add_argument("--caller", choices=("ci", "nightly"), default="nightly")
    plan_parser.add_argument("--run-id", default="")
    plan_parser.add_argument("--run-attempt", default="")
    plan_parser.add_argument(
        "--capture-screenshots", choices=("true", "false"), default="true"
    )
    plan_parser.add_argument("--output", default="")
    plan_parser.add_argument("--github-output", default="")
    plan_parser.add_argument("--root", default="")
    plan_parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    plan_parser.set_defaults(func=_e2e_plan_command)


def _configure_matrix_parser(subparsers: Any) -> None:
    matrix_parser = subparsers.add_parser(
        "e2e-matrix",
        help="Validate E2E matrices/manifests and per-project run evidence",
    )
    matrix_sub = matrix_parser.add_subparsers(dest="e2e_matrix_command", required=True)
    validate = matrix_sub.add_parser("validate")
    for name in (
        "--manifest",
        "--matrix",
    ):
        validate.add_argument(name, required=True)
    for name in (
        "--suite",
        "--platform",
        "--candidate-sha",
        "--run-id",
        "--run-attempt",
        "--execution-mode",
        "--github-output",
    ):
        validate.add_argument(name, default="")
    validate.set_defaults(func=_matrix_validate_command)

    results = matrix_sub.add_parser("validate-results")
    results.add_argument("--manifest", required=True)
    results.add_argument("--evidence-dir", required=True)
    results.add_argument("--root", default="")
    results.add_argument("--projects-result", required=True)
    results.add_argument("--github-output", default="")
    results.set_defaults(func=_matrix_validate_results_command)

    evidence = matrix_sub.add_parser("project-evidence")
    for name in (
        "--suite",
        "--platform",
        "--project",
        "--candidate-sha",
        "--run-id",
        "--run-attempt",
        "--status",
        "--output",
    ):
        evidence.add_argument(name, required=True)
    evidence.add_argument("--root", default="")
    evidence.set_defaults(func=_matrix_project_evidence_command)


def configure_parser(subparsers: Any) -> None:
    _configure_config_parser(subparsers)
    _configure_plan_parser(subparsers)
    _configure_matrix_parser(subparsers)
