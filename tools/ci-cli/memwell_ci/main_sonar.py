"""Standalone main-branch Sonar workflow coverage provenance helpers.

The main Sonar workflow runs the complete workspace ``test:coverage`` graph in
one job and scans in a second job. These helpers write and verify bounded,
current-candidate provenance linking every configured coverage report to the
exact commit, run and attempt before SonarCloud analysis starts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
WORKFLOW_NAME = "sonar"
SELECTION = "full"
SCOPE_MODE = "full"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_PATTERNS = 50
MAX_FILES_PER_PATTERN = 200
MAX_TOTAL_FILES = 500
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TEXT_CHARS = 300
DIGEST_CHUNK_BYTES = 1024 * 1024
REPORT_KEY_SUFFIXES = ("reportsPaths", "reportPaths")


class MainSonarError(RuntimeError):
    """Raised when main Sonar coverage provenance cannot be proven."""


def utc_now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _text(value: Any, name: str, *, limit: int = MAX_TEXT_CHARS) -> str:
    text = str(value if value is not None else "").strip()
    if not text or len(text) > limit:
        raise MainSonarError(f"{name} must be a non-empty bounded string.")
    return text


def _sha(value: Any, name: str) -> str:
    text = _text(value, name, limit=40).lower()
    if not SHA_RE.fullmatch(text):
        raise MainSonarError(f"{name} must be a 40-character lowercase commit SHA.")
    return text


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise MainSonarError(f"{name} must be a positive integer.")
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as error:
        raise MainSonarError(f"{name} must be a positive integer.") from error
    if parsed <= 0:
        raise MainSonarError(f"{name} must be a positive integer.")
    return parsed


def _safe_relative(value: Any, name: str) -> Path:
    text = _text(value, name, limit=500)
    path = Path(text)
    if path.is_absolute() or text.startswith(("/", "~")) or ".." in path.parts:
        raise MainSonarError(f"{name} must stay inside the workspace: {text!r}")
    return path


def _coverage_pattern_values(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return []
    key, value = stripped.split("=", 1)
    if not key.strip().endswith(REPORT_KEY_SUFFIXES):
        return []
    return [raw.strip() for raw in value.split(",") if raw.strip()]


def _append_unique_pattern(
    patterns: list[str], seen: set[str], entry: str
) -> None:
    normalized = _safe_relative(entry, "coverage pattern").as_posix()
    if normalized in seen:
        return
    if len(patterns) >= MAX_PATTERNS:
        raise MainSonarError(
            f"Sonar properties contain more than {MAX_PATTERNS} coverage patterns."
        )
    seen.add(normalized)
    patterns.append(normalized)


def expected_coverage_patterns(
    root: Path, properties: Path | None = None
) -> list[str]:
    """Read required coverage report globs from sonar-project.properties."""
    config = properties or root / "sonar-project.properties"
    try:
        text = config.read_text(encoding="utf-8")
    except OSError as error:
        raise MainSonarError(f"Cannot read Sonar properties {config}: {error}") from error
    patterns: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        for entry in _coverage_pattern_values(line):
            _append_unique_pattern(patterns, seen, entry)
    if not patterns:
        raise MainSonarError(
            f"No required coverage report patterns were found in {config}."
        )
    return patterns


def _relative_workspace_path(root: Path, path: Path, field: str) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError as error:
        raise MainSonarError(f"{field} escapes the workspace: {path}") from error


def _matching_report_files(root: Path, pattern: str) -> list[tuple[str, Path, int]]:
    matches: dict[str, tuple[Path, int]] = {}
    for raw in glob.glob(str(root / pattern), recursive=True):
        candidate = Path(raw)
        if not candidate.is_file():
            continue
        relative = _relative_workspace_path(root, candidate, "coverage report")
        resolved = candidate.resolve()
        try:
            size = resolved.stat().st_size
        except OSError as error:
            raise MainSonarError(
                f"Cannot read coverage report {relative}: {error}"
            ) from error
        if size <= 0:
            raise MainSonarError(f"Coverage report is empty: {relative}")
        if size > MAX_FILE_BYTES:
            raise MainSonarError(
                f"Coverage report exceeds {MAX_FILE_BYTES} bytes: {relative}"
            )
        matches[relative] = (resolved, size)
    if len(matches) > MAX_FILES_PER_PATTERN:
        raise MainSonarError(
            f"Pattern {pattern!r} matched more than {MAX_FILES_PER_PATTERN} reports."
        )
    return [
        (relative, resolved, size)
        for relative, (resolved, size) in sorted(matches.items())
    ]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(DIGEST_CHUNK_BYTES), b""):
                digest.update(chunk)
    except OSError as error:
        raise MainSonarError(f"Cannot hash coverage report {path}: {error}") from error
    return digest.hexdigest()


def _report_record(relative: str, path: Path, size: int) -> dict[str, Any]:
    return {
        "path": relative,
        "sizeBytes": size,
        "sha256": _sha256_file(path),
    }


def _assert_no_empty_marker(root: Path) -> None:
    marker = root / "coverage" / ".no-coverage"
    if marker.exists():
        raise MainSonarError(
            "coverage/.no-coverage is present; partial or empty coverage cannot be scanned."
        )


def build_coverage_provenance(
    *,
    root: Path,
    candidate_sha: str,
    run_id: int,
    run_attempt: int,
    event: str,
    ref: str,
    workflow: str = WORKFLOW_NAME,
) -> dict[str, Any]:
    """Build full-coverage provenance for the exact current candidate."""
    workspace = root.resolve()
    _assert_no_empty_marker(workspace)
    patterns = expected_coverage_patterns(workspace)
    entries: list[dict[str, Any]] = []
    total_files = 0
    for pattern in patterns:
        files = _matching_report_files(workspace, pattern)
        if not files:
            raise MainSonarError(
                f"Missing non-empty coverage reports for required pattern: {pattern}"
            )
        records = [
            _report_record(relative, path, size) for relative, path, size in files
        ]
        total_files += len(records)
        if total_files > MAX_TOTAL_FILES:
            raise MainSonarError(
                f"Coverage provenance would exceed {MAX_TOTAL_FILES} report files."
            )
        entries.append({"pattern": pattern, "files": records})
    if workflow != WORKFLOW_NAME:
        raise MainSonarError(f"Unsupported workflow provenance: {workflow!r}")
    return {
        "schemaVersion": SCHEMA_VERSION,
        "workflow": workflow,
        "selection": SELECTION,
        "scopeMode": SCOPE_MODE,
        "candidateSha": _sha(candidate_sha, "candidateSha"),
        "runId": _positive_int(run_id, "runId"),
        "runAttempt": _positive_int(run_attempt, "runAttempt"),
        "event": _text(event, "event", limit=100),
        "ref": _text(ref, "ref"),
        "generatedAt": utc_now(),
        "coveragePatterns": entries,
    }


def write_coverage_provenance(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _load_provenance(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise MainSonarError(f"Cannot read coverage provenance {path}: {error}") from error
    if not isinstance(payload, dict):
        raise MainSonarError("Coverage provenance must be a JSON object.")
    return payload


def _verify_provenance_header(
    payload: dict[str, Any],
    *,
    expected_candidate_sha: str,
    expected_run_id: int,
    expected_run_attempt: int,
    expected_event: str,
    expected_ref: str,
) -> None:
    if payload.get("schemaVersion") != SCHEMA_VERSION:
        raise MainSonarError("Coverage provenance schemaVersion is unsupported.")
    if payload.get("workflow") != WORKFLOW_NAME:
        raise MainSonarError("Coverage provenance workflow must be 'sonar'.")
    if payload.get("selection") != SELECTION or payload.get("scopeMode") != SCOPE_MODE:
        raise MainSonarError("Coverage provenance must prove a full workspace selection.")
    candidate = _sha(payload.get("candidateSha"), "candidateSha")
    if candidate != _sha(expected_candidate_sha, "expected candidate SHA"):
        raise MainSonarError(
            "Coverage provenance candidate SHA does not match the checked-out candidate."
        )
    if _positive_int(payload.get("runId"), "runId") != _positive_int(
        expected_run_id, "expected run ID"
    ):
        raise MainSonarError("Coverage provenance run ID does not match this workflow run.")
    if _positive_int(payload.get("runAttempt"), "runAttempt") != _positive_int(
        expected_run_attempt, "expected run attempt"
    ):
        raise MainSonarError(
            "Coverage provenance run attempt does not match this workflow run."
        )
    if str(payload.get("event") or "") != expected_event:
        raise MainSonarError("Coverage provenance event does not match this workflow run.")
    if str(payload.get("ref") or "") != expected_ref:
        raise MainSonarError("Coverage provenance ref does not match this workflow run.")


def _verify_report_file(root: Path, relative: str, item: dict[str, Any]) -> None:
    target = root / relative
    if not target.is_file():
        raise MainSonarError(f"Coverage report is missing: {relative}")
    resolved = target.resolve()
    _relative_workspace_path(root, resolved, "report path")
    size = item.get("sizeBytes")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise MainSonarError(f"Coverage report size is invalid: {relative}")
    if resolved.stat().st_size != size:
        raise MainSonarError(f"Coverage report size changed: {relative}")
    digest = str(item.get("sha256") or "")
    if not SHA256_RE.fullmatch(digest):
        raise MainSonarError(f"Coverage report digest is invalid: {relative}")
    if _sha256_file(resolved) != digest:
        raise MainSonarError(f"Coverage report content changed: {relative}")


def _verify_pattern_files(
    root: Path, entry: Any, expected_pattern: str
) -> int:
    if not isinstance(entry, dict) or entry.get("pattern") != expected_pattern:
        raise MainSonarError(
            f"Coverage provenance pattern mismatch for {expected_pattern!r}."
        )
    files = entry.get("files")
    if not isinstance(files, list) or not files:
        raise MainSonarError(
            f"Coverage provenance has no report files for pattern {expected_pattern!r}."
        )
    if len(files) > MAX_FILES_PER_PATTERN:
        raise MainSonarError(
            f"Coverage provenance has too many files for pattern {expected_pattern!r}."
        )
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            raise MainSonarError("Coverage provenance file entry must be an object.")
        relative = _safe_relative(item.get("path"), "report path").as_posix()
        if relative in seen:
            raise MainSonarError(f"Duplicate coverage report entry: {relative}")
        seen.add(relative)
        _verify_report_file(root, relative, item)
    return len(files)


def verify_coverage_provenance(
    provenance_path: Path,
    *,
    root: Path,
    expected_candidate_sha: str,
    expected_run_id: int,
    expected_run_attempt: int,
    expected_event: str,
    expected_ref: str,
) -> dict[str, Any]:
    """Verify full coverage provenance, exact candidate/run identity and files."""
    workspace = root.resolve()
    _assert_no_empty_marker(workspace)
    payload = _load_provenance(provenance_path)
    _verify_provenance_header(
        payload,
        expected_candidate_sha=expected_candidate_sha,
        expected_run_id=expected_run_id,
        expected_run_attempt=expected_run_attempt,
        expected_event=expected_event,
        expected_ref=expected_ref,
    )
    patterns = expected_coverage_patterns(workspace)
    entries = payload.get("coveragePatterns")
    if not isinstance(entries, list) or len(entries) > MAX_PATTERNS:
        raise MainSonarError("Coverage provenance coveragePatterns is invalid.")
    stored_patterns = [
        str(item.get("pattern") or "") if isinstance(item, dict) else ""
        for item in entries
    ]
    if stored_patterns != patterns:
        raise MainSonarError(
            "Coverage provenance patterns do not match current sonar-project.properties."
        )
    total = 0
    for entry, pattern in zip(entries, patterns):
        total += _verify_pattern_files(workspace, entry, pattern)
        if total > MAX_TOTAL_FILES:
            raise MainSonarError(
                f"Coverage provenance exceeds {MAX_TOTAL_FILES} report files."
            )
    return {
        "candidateSha": payload["candidateSha"],
        "runId": payload["runId"],
        "runAttempt": payload["runAttempt"],
        "patternCount": len(patterns),
        "fileCount": total,
    }


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser(
        "sonar-coverage",
        help="Write or verify full main Sonar coverage provenance",
    )
    commands = parser.add_subparsers(dest="sonar_coverage_command", required=True)
    write = commands.add_parser(
        "write", help="Write candidate provenance after full coverage verification"
    )
    write.add_argument("--output", required=True)
    write.add_argument("--root", default=".")
    write.add_argument(
        "--candidate-sha", default=os.environ.get("CANDIDATE_SHA") or os.environ.get("GITHUB_SHA", "")
    )
    write.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    write.add_argument("--run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
    write.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    write.add_argument("--ref", default=os.environ.get("GITHUB_REF", ""))
    write.set_defaults(func=_cmd_write)

    verify = commands.add_parser(
        "verify", help="Verify candidate coverage provenance and all report files"
    )
    verify.add_argument("--provenance", required=True)
    verify.add_argument("--root", default=".")
    verify.add_argument(
        "--expected-candidate-sha",
        default=os.environ.get("CANDIDATE_SHA") or os.environ.get("GITHUB_SHA", ""),
    )
    verify.add_argument("--expected-run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    verify.add_argument(
        "--expected-run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    )
    verify.add_argument("--expected-event", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    verify.add_argument("--expected-ref", default=os.environ.get("GITHUB_REF", ""))
    verify.set_defaults(func=_cmd_verify)


def _cmd_write(args: object) -> int:
    root = Path(getattr(args, "root") or ".")
    payload = build_coverage_provenance(
        root=root,
        candidate_sha=getattr(args, "candidate_sha"),
        run_id=getattr(args, "run_id"),
        run_attempt=getattr(args, "run_attempt"),
        event=getattr(args, "event"),
        ref=getattr(args, "ref"),
    )
    output = Path(getattr(args, "output"))
    write_coverage_provenance(output, payload)
    total = sum(len(item["files"]) for item in payload["coveragePatterns"])
    print(
        f"Wrote full coverage provenance for candidate {payload['candidateSha'][:12]} "
        f"({len(payload['coveragePatterns'])} patterns, {total} reports) to {output}"
    )
    return 0


def _cmd_verify(args: object) -> int:
    summary = verify_coverage_provenance(
        Path(getattr(args, "provenance")),
        root=Path(getattr(args, "root") or "."),
        expected_candidate_sha=getattr(args, "expected_candidate_sha"),
        expected_run_id=getattr(args, "expected_run_id"),
        expected_run_attempt=getattr(args, "expected_run_attempt"),
        expected_event=getattr(args, "expected_event"),
        expected_ref=getattr(args, "expected_ref"),
    )
    print(
        f"Verified full coverage provenance for candidate {summary['candidateSha'][:12]} "
        f"({summary['patternCount']} patterns, {summary['fileCount']} reports)."
    )
    return 0
