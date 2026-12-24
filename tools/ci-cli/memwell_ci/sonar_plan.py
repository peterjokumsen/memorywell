"""Conservative SonarCloud .NET-impact classification and scanner-mode planning.

The planner consumes the centralized exact-candidate cumulative plan produced
by :mod:`memwell_ci.candidate_plan` and a read-only cumulative git diff. Nx
remains the authority for affected project/task selection; this module only
decides whether a candidate is provably eligible for a future build-free
analysis path and records why the complete .NET scanner + build path runs.

Supported vendor behavior (checked 2026-12-24):
- SonarScanner CLI does not support C# analysis.
- SonarScanner for .NET requires an MSBuild/dotnet build between begin and end.
- SonarCloud incremental/sensor caching is enabled by default, but no
  equivalent build-free analysis arrangement for this single bound project has
  been proven.

Until such equivalence is proven, every decision selects the complete
``dotnet-sonarscanner`` + ``dotnet build`` path, even for verified
no-.NET-impact candidates. The classifier records that eligibility explicitly
so a future proven optimization can be enabled without weakening fail-closed
defaults.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping

from .command_runner import CommandResult, Runner, run_process
from .validation import sanitize_text

SCHEMA_VERSION = 1
PLAN_SCHEMA_VERSIONS = {1, 2}
MODE_FULL = "full-dotnet-scanner-build"
MODE_UNKNOWN = "unknown"
MODES = {MODE_FULL, MODE_UNKNOWN}
CLASSIFICATION_DOTNET_IMPACT = "dotnet-impact"
CLASSIFICATION_NO_DOTNET_IMPACT = "no-dotnet-impact"
CLASSIFICATION_FULL_SCOPE = "full-scope"
CLASSIFICATION_UNKNOWN = "unknown"
CLASSIFICATIONS = {
    CLASSIFICATION_DOTNET_IMPACT,
    CLASSIFICATION_NO_DOTNET_IMPACT,
    CLASSIFICATION_FULL_SCOPE,
    CLASSIFICATION_UNKNOWN,
}
SCANNER_TOOL = "dotnet-sonarscanner"
BUILD_COMMAND = "dotnet build MemoryWell.slnx --no-restore"
GENERAL_CLI_SUPPORTS_DOTNET = False
DOTNET_SCANNER_REQUIRES_BUILD = True
BUILD_FREE_EQUIVALENT_PROVEN = False
SUPPORTED_INCREMENTAL_CACHE_DEFAULT = True

REASON_NON_PR_EVENT = "non-pr-event"
REASON_FULL_SCOPE = "full-scope"
REASON_FULL_VALIDATION = "full-validation-mode"
REASON_PLAN_FULL = "candidate-plan-full"
REASON_PLAN_CONSERVATIVE = "candidate-plan-conservative"
REASON_PLAN_UNAVAILABLE = "plan-artifact-unavailable"
REASON_PLAN_INVALID = "plan-artifact-invalid"
REASON_AFFECTED_UNKNOWN = "affected-projects-unknown"
REASON_VALIDATION_UNKNOWN = "validation-plan-unknown"
REASON_DOTNET_TASKS = "dotnet-affected-tasks"
REASON_GIT_RANGE = "cumulative-range-unavailable"
REASON_GIT_DIFF = "git-diff-failed"
REASON_SHARED_INPUT = "shared-dotnet-input"
REASON_NO_DOTNET_ELIGIBLE = "no-dotnet-impact-verified"
REASON_BUILD_FREE_UNPROVEN = "build-free-equivalent-not-proven"

GIT_DIFF_TIMEOUT = 60
MAX_PROOF_PATHS = 10
MAX_PATH_CHARS = 200
MAX_DIAGNOSTIC_CHARS = 300
MAX_REASON_CHARS = 200
SHA_RE = re.compile(r"^[0-9a-f]{40}$")

_DOTNET_EXACT_FILES = {
    "global.json",
    "nuget.config",
    "directory.build.props",
    "directory.build.targets",
    "directory.build.rsp",
    "directory.packages.props",
    "packages.lock.json",
    "memorywell.slnx",
    ".editorconfig",
    "sonar-project.properties",
    "openapi.json",
    "swagger.json",
}
_DOTNET_SUFFIXES = (
    ".cs",
    ".csproj",
    ".fsproj",
    ".vbproj",
    ".sln",
    ".slnx",
    ".props",
    ".targets",
    ".razor",
    ".cshtml",
    ".globalconfig",
    ".ruleset",
    ".resx",
    ".runsettings",
    ".config",
)


def _bounded_reason(value: Any, default: str) -> str:
    text = sanitize_text(str(value or ""), MAX_REASON_CHARS)
    return text or default


def _bounded_path(value: Any) -> str:
    return sanitize_text(str(value or ""), MAX_PATH_CHARS)


def _dotnet_impact_category(path: str) -> str:
    normalized = path.replace("\\", "/").strip("/")
    lower = normalized.lower()
    if not lower:
        return ""
    if lower.startswith("backends/"):
        return "dotnet-tree"
    if lower.startswith(".github/"):
        return "ci-or-toolchain-config"
    name = lower.rsplit("/", 1)[-1]
    if lower == "sonar-project.properties":
        return "scanner-config"
    if name in _DOTNET_EXACT_FILES or lower in _DOTNET_EXACT_FILES:
        return "dotnet-config"
    if name.endswith(_DOTNET_SUFFIXES):
        return "dotnet-file"
    return ""


def classify_changed_paths(
    paths: tuple[str, ...] | list[str],
) -> tuple[list[str], list[str]]:
    """Return matched .NET-impact paths and their distinct categories."""
    matched: list[str] = []
    categories: set[str] = set()
    for path in paths:
        category = _dotnet_impact_category(path)
        if not category:
            continue
        bounded = _bounded_path(path)
        if bounded and bounded not in matched:
            matched.append(bounded)
            categories.add(category)
    return matched, sorted(categories)


def _changed_files(
    base: str,
    head: str,
    root: Path,
    *,
    timeout: int,
    runner: Runner,
) -> tuple[tuple[str, ...] | None, str, str]:
    if not SHA_RE.fullmatch(base or "") or not SHA_RE.fullmatch(head or ""):
        return None, REASON_GIT_RANGE, "Cumulative base/head are not 40-character commit SHAs."
    if base == head:
        return None, REASON_GIT_RANGE, "Cumulative base equals candidate head; no distinct range."
    result = runner(
        ["git", "diff", "--name-only", "--no-renames", base, head],
        dict(os.environ),
        timeout,
        root,
    )
    if result.timed_out:
        return None, REASON_GIT_DIFF, f"git diff timed out after {timeout}s."
    if result.returncode != 0:
        detail = sanitize_text(
            result.stderr.strip() or result.stdout.strip(), MAX_DIAGNOSTIC_CHARS
        )
        return None, REASON_GIT_DIFF, f"git diff failed (exit {result.returncode}): {detail}"
    paths = tuple(
        sorted({line.strip() for line in result.stdout.splitlines() if line.strip()})
    )
    return paths, "", ""


def _load_plan(plan_path: Path) -> tuple[dict[str, Any] | None, str]:
    try:
        payload = json.loads(plan_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, REASON_PLAN_UNAVAILABLE
    except (OSError, json.JSONDecodeError):
        return None, REASON_PLAN_INVALID
    if (
        not isinstance(payload, dict)
        or payload.get("schemaVersion") not in PLAN_SCHEMA_VERSIONS
    ):
        return None, REASON_PLAN_INVALID
    return payload, ""


def _normalized_entry(
    *,
    plan_status: str,
    scope_mode: str,
    validation_mode: str,
    validation: dict[str, Any],
    known: bool,
    cumulative_base: str,
    incremental_base: str,
    scope_base: str,
    head: str,
) -> dict[str, Any]:
    return {
        "planStatus": plan_status,
        "scopeMode": scope_mode,
        "validationMode": validation_mode,
        "validationStatus": str(validation.get("status") or ""),
        "validationConservative": validation.get("conservative") is True,
        "hasDotnetTasks": validation.get("hasDotnetTasks") is True,
        "affectedProjectsKnown": known,
        "cumulativeBase": cumulative_base,
        "incrementalBase": incremental_base,
        "scopeBase": scope_base,
        "head": head,
    }


def _normalize_plan_v2(
    payload: dict[str, Any], plan_status: str
) -> tuple[dict[str, Any] | None, str]:
    scope = payload.get("scope")
    cumulative = payload.get("cumulative")
    if not isinstance(scope, dict) or not isinstance(cumulative, dict):
        return None, REASON_PLAN_INVALID
    cumulative_scope = scope.get("cumulative")
    incremental_scope = scope.get("incremental")
    validation = cumulative.get("validation")
    if (
        not isinstance(cumulative_scope, dict)
        or not isinstance(incremental_scope, dict)
        or not isinstance(validation, dict)
    ):
        return None, REASON_PLAN_INVALID
    known = cumulative.get("affectedProjectsKnown")
    if not isinstance(known, bool):
        return None, REASON_PLAN_INVALID
    cumulative_base = str(cumulative_scope.get("base") or "")
    mode = str(cumulative_scope.get("mode") or "")
    return (
        _normalized_entry(
            plan_status=plan_status,
            scope_mode=mode,
            validation_mode=mode,
            validation=validation,
            known=known,
            cumulative_base=cumulative_base,
            incremental_base=str(incremental_scope.get("base") or ""),
            scope_base=cumulative_base,
            head=str(scope.get("head") or cumulative_scope.get("head") or ""),
        ),
        "",
    )


def _normalize_plan_v1(
    payload: dict[str, Any], plan_status: str
) -> tuple[dict[str, Any] | None, str]:
    scope = payload.get("scope")
    validation = payload.get("validation")
    if not isinstance(scope, dict) or not isinstance(validation, dict):
        return None, REASON_PLAN_INVALID
    known = payload.get("affectedProjectsKnown")
    if not isinstance(known, bool):
        return None, REASON_PLAN_INVALID
    return (
        _normalized_entry(
            plan_status=plan_status,
            scope_mode=str(scope.get("mode") or ""),
            validation_mode=str(scope.get("validationMode") or ""),
            validation=validation,
            known=known,
            cumulative_base=str(scope.get("cumulativeBase") or scope.get("base") or ""),
            incremental_base=str(scope.get("incrementalBase") or scope.get("base") or ""),
            scope_base=str(scope.get("base") or ""),
            head=str(scope.get("head") or ""),
        ),
        "",
    )


def _normalize_plan(
    payload: dict[str, Any] | None, load_error: str
) -> tuple[dict[str, Any] | None, str]:
    if payload is None:
        return None, load_error or REASON_PLAN_INVALID
    plan_status = payload.get("planStatus")
    if not isinstance(plan_status, str) or not plan_status:
        return None, REASON_PLAN_INVALID
    if payload.get("schemaVersion") == 2:
        return _normalize_plan_v2(payload, plan_status)
    return _normalize_plan_v1(payload, plan_status)


def _scope_decision(
    normalized: dict[str, Any],
    *,
    event_name: str,
) -> tuple[str, str, str] | None:
    if event_name != "pull_request":
        return CLASSIFICATION_FULL_SCOPE, REASON_NON_PR_EVENT, REASON_NON_PR_EVENT
    if (
        normalized["scopeMode"] != "affected"
        or normalized["validationMode"] != "affected"
    ):
        return CLASSIFICATION_FULL_SCOPE, REASON_FULL_SCOPE, REASON_FULL_VALIDATION
    plan_status = normalized["planStatus"]
    if plan_status == "full":
        return CLASSIFICATION_FULL_SCOPE, REASON_PLAN_FULL, REASON_PLAN_FULL
    if plan_status == "conservative" or normalized["validationConservative"]:
        return (
            CLASSIFICATION_UNKNOWN,
            REASON_PLAN_CONSERVATIVE,
            REASON_PLAN_CONSERVATIVE,
        )
    if plan_status not in {"planned", "empty"}:
        return CLASSIFICATION_UNKNOWN, REASON_PLAN_INVALID, REASON_PLAN_INVALID
    if not normalized["affectedProjectsKnown"]:
        return CLASSIFICATION_UNKNOWN, REASON_AFFECTED_UNKNOWN, REASON_AFFECTED_UNKNOWN
    if normalized["validationStatus"] not in {"planned", "empty"}:
        return (
            CLASSIFICATION_UNKNOWN,
            REASON_VALIDATION_UNKNOWN,
            REASON_VALIDATION_UNKNOWN,
        )
    if normalized["hasDotnetTasks"]:
        return CLASSIFICATION_DOTNET_IMPACT, REASON_DOTNET_TASKS, REASON_DOTNET_TASKS
    return None


def _base_proof(
    normalized: dict[str, Any] | None,
    changed: dict[str, Any],
    *,
    event_name: str = "",
    ref: str = "",
) -> dict[str, Any]:
    info = normalized or {}
    return {
        "event": {
            "name": _bounded_reason(event_name, "unknown"),
            "ref": _bounded_reason(ref, ""),
        },
        "candidatePlan": {
            "status": _bounded_reason(info.get("planStatus"), "unknown"),
            "scopeMode": _bounded_reason(info.get("scopeMode"), "unknown"),
            "validationMode": _bounded_reason(info.get("validationMode"), "unknown"),
            "validationStatus": _bounded_reason(info.get("validationStatus"), "unknown"),
            "validationConservative": bool(info.get("validationConservative", False)),
            "hasDotnetTasks": bool(info.get("hasDotnetTasks", False)),
            "affectedProjectsKnown": bool(info.get("affectedProjectsKnown", False)),
            "cumulativeBase": _bounded_reason(info.get("cumulativeBase"), ""),
            "incrementalBase": _bounded_reason(info.get("incrementalBase"), ""),
            "head": _bounded_reason(info.get("head"), ""),
        },
        "changedFiles": changed,
        "vendorConstraints": {
            "generalCliSupportsDotnet": GENERAL_CLI_SUPPORTS_DOTNET,
            "dotnetScannerRequiresBuild": DOTNET_SCANNER_REQUIRES_BUILD,
            "buildFreeEquivalentProven": BUILD_FREE_EQUIVALENT_PROVEN,
            "supportedIncrementalCacheDefault": SUPPORTED_INCREMENTAL_CACHE_DEFAULT,
        },
    }


def _changed_proof(
    *,
    status: str,
    count: int = 0,
    matched: list[str] | None = None,
    categories: list[str] | None = None,
    reason: str = "",
) -> dict[str, Any]:
    matched = matched or []
    return {
        "status": status,
        "count": max(0, count),
        "matchedInputs": matched[:MAX_PROOF_PATHS],
        "matchedInputsTruncated": len(matched) > MAX_PROOF_PATHS,
        "categories": categories or [],
        "reason": sanitize_text(reason, MAX_DIAGNOSTIC_CHARS) or None,
    }


def _decision(
    *,
    mode: str,
    classification: str,
    reason: str,
    fallback_reason: str,
    build_required: bool,
    build_free_eligible: bool,
    proof: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "mode": mode,
        "classification": classification,
        "reason": reason,
        "fallbackReason": fallback_reason,
        "buildRequired": build_required,
        "buildFreeEligible": build_free_eligible,
        "scannerTool": SCANNER_TOOL,
        "buildCommand": BUILD_COMMAND,
        "proof": proof,
    }


def build_sonar_plan(
    *,
    plan_path: Path,
    event_name: str,
    ref: str = "",
    root: Path | None = None,
    timeout: int = GIT_DIFF_TIMEOUT,
    runner: Runner = run_process,
) -> dict[str, Any]:
    """Classify one exact candidate and select the conservative scanner mode."""
    workspace = (root or Path.cwd()).resolve()
    payload, load_error = _load_plan(plan_path)
    normalized, plan_error = _normalize_plan(payload, load_error)
    if normalized is None:
        proof = _base_proof(
            None,
            _changed_proof(status="unavailable", reason=plan_error),
            event_name=event_name,
            ref=ref,
        )
        return _decision(
            mode=MODE_UNKNOWN,
            classification=CLASSIFICATION_UNKNOWN,
            reason=plan_error,
            fallback_reason=plan_error,
            build_required=True,
            build_free_eligible=False,
            proof=proof,
        )
    scope_result = _scope_decision(normalized, event_name=event_name)
    if scope_result is not None:
        classification, reason, fallback = scope_result
        proof = _base_proof(
            normalized,
            _changed_proof(status="not-required", reason=reason),
            event_name=event_name,
            ref=ref,
        )
        return _decision(
            mode=MODE_FULL,
            classification=classification,
            reason=reason,
            fallback_reason=fallback,
            build_required=True,
            build_free_eligible=False,
            proof=proof,
        )
    base = normalized["cumulativeBase"] or normalized["scopeBase"]
    head = normalized["head"]
    paths, git_error, diagnostic = _changed_files(
        base, head, workspace, timeout=timeout, runner=runner
    )
    if paths is None:
        proof = _base_proof(
            normalized,
            _changed_proof(status="unavailable", reason=diagnostic or git_error),
            event_name=event_name,
            ref=ref,
        )
        return _decision(
            mode=MODE_UNKNOWN,
            classification=CLASSIFICATION_UNKNOWN,
            reason=git_error,
            fallback_reason=git_error,
            build_required=True,
            build_free_eligible=False,
            proof=proof,
        )
    matched, categories = classify_changed_paths(paths)
    changed = _changed_proof(
        status="available",
        count=len(paths),
        matched=matched,
        categories=categories,
    )
    proof = _base_proof(
        normalized, changed, event_name=event_name, ref=ref
    )
    if matched:
        return _decision(
            mode=MODE_FULL,
            classification=CLASSIFICATION_DOTNET_IMPACT,
            reason=REASON_SHARED_INPUT,
            fallback_reason=REASON_SHARED_INPUT,
            build_required=True,
            build_free_eligible=False,
            proof=proof,
        )
    return _decision(
        mode=MODE_FULL,
        classification=CLASSIFICATION_NO_DOTNET_IMPACT,
        reason=REASON_NO_DOTNET_ELIGIBLE,
        fallback_reason=REASON_BUILD_FREE_UNPROVEN,
        build_required=True,
        build_free_eligible=True,
        proof=proof,
    )


def output_lines(decision: dict[str, Any], *, output_file: str = "") -> list[str]:
    proof = json.dumps(decision["proof"], sort_keys=True, separators=(",", ":"))
    values = {
        "scanner_mode": decision["mode"],
        "classification": decision["classification"],
        "reason": decision["reason"],
        "fallback_reason": decision["fallbackReason"],
        "build_required": "true" if decision["buildRequired"] else "false",
        "build_free_eligible": "true" if decision["buildFreeEligible"] else "false",
        "scanner_tool": decision["scannerTool"],
        "build_command": decision["buildCommand"],
        "proof": proof,
        "plan_file": output_file,
    }
    return [f"{key}={value}" for key, value in values.items()]


def write_decision(path: Path, decision: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(decision, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _parse_json_object(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _bool_from_env(env: Mapping[str, str], key: str, default: bool) -> bool:
    value = str(env.get(key) or "").strip().lower()
    if value in {"true", "1", "yes"}:
        return True
    if value in {"false", "0", "no"}:
        return False
    return default


def normalize_proof(raw: Any) -> dict[str, Any]:
    payload = _parse_json_object(raw)
    fixed_constraints = {
        "generalCliSupportsDotnet": GENERAL_CLI_SUPPORTS_DOTNET,
        "dotnetScannerRequiresBuild": DOTNET_SCANNER_REQUIRES_BUILD,
        "buildFreeEquivalentProven": BUILD_FREE_EQUIVALENT_PROVEN,
        "supportedIncrementalCacheDefault": SUPPORTED_INCREMENTAL_CACHE_DEFAULT,
    }
    if payload is None:
        return _base_proof(
            None,
            _changed_proof(status="unavailable", reason="scanner-proof-unavailable"),
        )
    plan_raw = payload.get("candidatePlan")
    plan = plan_raw if isinstance(plan_raw, dict) else {}
    changed_raw = payload.get("changedFiles")
    changed = changed_raw if isinstance(changed_raw, dict) else {}
    matched = changed.get("matchedInputs")
    matched_list = (
        [_bounded_path(item) for item in matched[:MAX_PROOF_PATHS]]
        if isinstance(matched, list)
        else []
    )
    categories = changed.get("categories")
    category_list = (
        [
            _bounded_reason(item, "unknown")
            for item in categories[:MAX_PROOF_PATHS]
            if isinstance(item, str)
        ]
        if isinstance(categories, list)
        else []
    )
    count = changed.get("count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        count = 0
    event_raw = payload.get("event")
    event = event_raw if isinstance(event_raw, dict) else {}
    normalized_plan = {
        "status": _bounded_reason(plan.get("status"), "unknown"),
        "scopeMode": _bounded_reason(plan.get("scopeMode"), "unknown"),
        "validationMode": _bounded_reason(plan.get("validationMode"), "unknown"),
        "validationStatus": _bounded_reason(plan.get("validationStatus"), "unknown"),
        "validationConservative": plan.get("validationConservative") is True,
        "hasDotnetTasks": plan.get("hasDotnetTasks") is True,
        "affectedProjectsKnown": plan.get("affectedProjectsKnown") is True,
        "cumulativeBase": _bounded_reason(plan.get("cumulativeBase"), ""),
        "incrementalBase": _bounded_reason(plan.get("incrementalBase"), ""),
        "head": _bounded_reason(plan.get("head"), ""),
    }
    return {
        "event": {
            "name": _bounded_reason(event.get("name"), "unknown"),
            "ref": _bounded_reason(event.get("ref"), ""),
        },
        "candidatePlan": normalized_plan,
        "changedFiles": {
            "status": _bounded_reason(changed.get("status"), "unknown"),
            "count": count,
            "matchedInputs": matched_list,
            "matchedInputsTruncated": changed.get("matchedInputsTruncated") is True,
            "categories": category_list,
            "reason": sanitize_text(str(changed.get("reason") or ""), MAX_DIAGNOSTIC_CHARS)
            or None,
        },
        "vendorConstraints": fixed_constraints,
    }


def scanner_evidence(env: Mapping[str, str]) -> dict[str, Any]:
    """Build bounded scanner-mode evidence from preflight outputs."""
    mode = str(env.get("SONAR_SCANNER_MODE") or "").strip()
    if mode not in MODES:
        mode = MODE_UNKNOWN
    classification = str(env.get("SONAR_SCANNER_CLASSIFICATION") or "").strip()
    if classification not in CLASSIFICATIONS:
        classification = CLASSIFICATION_UNKNOWN
    reason = _bounded_reason(env.get("SONAR_SCANNER_REASON"), "scanner-plan-unavailable")
    fallback = _bounded_reason(env.get("SONAR_SCANNER_FALLBACK_REASON"), reason)
    proof = normalize_proof(env.get("SONAR_SCANNER_PROOF"))
    proven = proof["vendorConstraints"]["buildFreeEquivalentProven"] is True
    build_required = _bool_from_env(env, "SONAR_SCANNER_BUILD_REQUIRED", True)
    if not proven or mode != MODE_FULL:
        build_required = True
    eligible = _bool_from_env(
        env, "SONAR_SCANNER_BUILD_FREE_ELIGIBLE", False
    ) and classification == CLASSIFICATION_NO_DOTNET_IMPACT
    return {
        "mode": mode,
        "classification": classification,
        "reason": reason,
        "fallbackReason": fallback,
        "buildRequired": build_required,
        "buildFreeEligible": eligible,
        "scannerTool": SCANNER_TOOL,
        "buildCommand": BUILD_COMMAND,
        "proof": proof,
    }


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sonar-plan",
        help="Classify cumulative .NET impact and select the conservative Sonar scanner mode",
    )
    parser.add_argument(
        "--plan-file",
        default="ci-reports/ci-plan.json",
        help="Centralized #392 candidate plan JSON artifact",
    )
    parser.add_argument("--event-name", default="", help="GitHub event name")
    parser.add_argument("--ref", default="", help="GitHub ref")
    parser.add_argument("--output", default="", help="Optional JSON decision artifact path")
    parser.add_argument("--root", default="", help="Workspace root (default: cwd)")
    parser.add_argument("--timeout", type=int, default=GIT_DIFF_TIMEOUT)
    parser.set_defaults(func=_cmd_sonar_plan)


def _cmd_sonar_plan(args: argparse.Namespace) -> int:
    event_name = args.event_name or os.environ.get("GITHUB_EVENT_NAME", "")
    ref = args.ref or os.environ.get("GITHUB_REF", "")
    root = Path(args.root).expanduser() if args.root else None
    decision = build_sonar_plan(
        plan_path=Path(args.plan_file),
        event_name=event_name,
        ref=ref,
        root=root,
        timeout=args.timeout,
    )
    if args.output:
        write_decision(Path(args.output), decision)
    print(
        "\n".join(output_lines(decision, output_file=args.output)),
        flush=True,
    )
    if decision["classification"] == CLASSIFICATION_UNKNOWN:
        print(
            "::warning::Sonar scanner mode planning was incomplete; the complete .NET scanner/build path runs and the reason is recorded.",
            file=sys.stderr,
            flush=True,
        )
    if decision["buildFreeEligible"]:
        print(
            "::notice::Candidate has no verified .NET impact, but the build-free analysis path is not proven equivalent; running the complete .NET scanner/build path.",
            file=sys.stderr,
            flush=True,
        )
    return 0
