"""Centralized actual-candidate scope and Nx task planning.

Resolves the stack-aware git scope once, plans validation and E2E applicability
from Nx's real task graphs and emits bounded GitHub Actions outputs plus a
detailed machine-readable plan artifact. Synthetic affected contracts never
participate in candidate scheduling.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

from . import preflight, scope
from .command_runner import CommandResult, Runner, nx_env, run_process
from .validation import sanitize_text

DEFAULT_TARGETS = "lint,build,format:check,test:coverage"
DEFAULT_NON_PR_REASON = "main-or-manual-full"
DEFAULT_TIMEOUT = 300
MAX_OUTPUT_CHARS = 500
MAX_JOB_OUTPUT_CHARS = 4096
MAIN_CI_EXCLUDED_REASON = "main-ci-e2e-excluded"
MAIN_CI_POLICY = "main-ci-e2e-excluded"
NO_TASK_E2E_REASON = "no-tasks"


def utc_now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _excerpt(result: CommandResult) -> str:
    output = result.stderr.strip() or result.stdout.strip()
    return sanitize_text(output, MAX_OUTPUT_CHARS)


def _bounded(items: tuple[str, ...] | list[str], limit: int = 100) -> list[str]:
    return [sanitize_text(str(item), 200) for item in items[:limit]]


def _parse_scope_lines(lines: list[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in lines:
        if "=" in line:
            key, value = line.split("=", 1)
            parsed[key.strip()] = value.strip()
    return parsed


SCOPE_KEYS = (
    "mode",
    "reason",
    "base",
    "head",
    "incremental_base",
    "cumulative_base",
    "validation_mode",
    "validation_reason",
)


def _normalize_resolved_scope(values: dict[str, str]) -> dict[str, str]:
    resolved = {key: str(values.get(key, "") or "") for key in SCOPE_KEYS}
    if not resolved["mode"]:
        resolved["mode"] = "full"
    if not resolved["validation_mode"]:
        resolved["validation_mode"] = resolved["mode"]
    if not resolved["reason"]:
        resolved["reason"] = "unknown"
    if not resolved["validation_reason"]:
        resolved["validation_reason"] = resolved["reason"]
    return resolved


def resolve_candidate_scope(
    event_name: str,
    base_sha: str,
    head_sha: str,
    *,
    main_ref: str = scope.DEFAULT_MAIN_REF,
    non_pr_reason: str = DEFAULT_NON_PR_REASON,
    resolved_scope: dict[str, str] | None = None,
) -> dict[str, str]:
    if resolved_scope is not None:
        return _normalize_resolved_scope(resolved_scope)
    resolved = _parse_scope_lines(
        scope.resolve_scope(event_name, base_sha, head_sha, main_ref)
    )
    if event_name in {"pull_request", "merge_group"}:
        validation_mode = resolved.get("mode", "full") or "full"
        validation_reason = resolved.get("reason", "") or "unknown"
    else:
        resolved_head = resolved.get("head", "") or head_sha
        resolved.update(
            {
                "mode": "full",
                "reason": non_pr_reason,
                "base": "",
                "head": resolved_head,
                "incremental_base": "",
                "cumulative_base": "",
            }
        )
        validation_mode = "full"
        validation_reason = non_pr_reason
    resolved["validation_mode"] = validation_mode
    resolved["validation_reason"] = validation_reason
    return resolved


def is_main_ci_policy(event_name: str, ref: str) -> bool:
    return event_name in {"push", "workflow_dispatch"} and ref in {
        "refs/heads/main",
        "main",
    }


def _parse_project_list(stdout: str) -> tuple[tuple[str, ...] | None, str]:
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as error:
        return None, f"affected project query returned malformed JSON: {error}"
    if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
        return None, "affected project query must return a JSON list of project names"
    return tuple(sorted(set(payload))), ""


def query_affected_projects(
    *,
    mode: str,
    base: str,
    head: str,
    root: Path,
    env: dict[str, str],
    timeout: int,
    runner: Runner,
) -> tuple[tuple[str, ...] | None, str]:
    if mode == "affected":
        if not base or not head:
            return None, "affected project query requires resolved base and head"
        command = [
            "pnpm",
            "exec",
            "nx",
            "show",
            "projects",
            "--affected",
            f"--base={base}",
            f"--head={head}",
            "--json",
        ]
    else:
        command = ["pnpm", "exec", "nx", "show", "projects", "--json"]
    result = runner(command, env, timeout, root)
    if result.timed_out:
        return None, f"affected project query timed out after {timeout}s"
    if result.returncode != 0:
        return None, (
            f"affected project query failed (exit {result.returncode}): {_excerpt(result)}"
        )
    return _parse_project_list(result.stdout)


def _preflight_runner(root: Path, env: dict[str, str], runner: Runner):
    def run(args: list[str], command_env: dict[str, str], timeout: int) -> tuple[int, str]:
        merged = dict(env)
        merged.update(command_env)
        result = runner(args, merged, timeout, root)
        return result.returncode, result.stdout + result.stderr

    return run


def _validation_plan(
    *,
    mode: str,
    base: str,
    head: str,
    targets: tuple[str, ...],
    timeout: int,
    runner: Any,
) -> preflight.PlanOutcome:
    return preflight.plan_tasks(
        mode=mode,
        base=base,
        head=head,
        targets=targets,
        platform="",
        timeout=timeout,
        runner=runner,
    )


def _e2e_plan(
    *,
    mode: str,
    base: str,
    head: str,
    platform: str,
    timeout: int,
    runner: Any,
) -> preflight.PlanOutcome:
    return preflight.plan_tasks(
        mode=mode,
        base=base,
        head=head,
        targets=("e2e",),
        platform=platform,
        timeout=timeout,
        runner=runner,
    )


def _validation_section(outcome: preflight.PlanOutcome, mode: str) -> dict[str, Any]:
    if outcome.conservative:
        status = "conservative"
    elif mode == "full":
        status = "full"
    elif not outcome.has_tasks:
        status = "empty"
    else:
        status = "planned"
    return {
        "status": status,
        "reason": outcome.reason,
        "conservative": outcome.conservative,
        "hasTasks": outcome.has_tasks,
        "taskCount": outcome.task_count,
        "projects": _bounded(outcome.projects),
        "platforms": _bounded(outcome.platforms),
        "targets": _bounded(outcome.targets),
        "hasDotnetTasks": outcome.has_dotnet_tasks,
        "hasBicepTasks": outcome.has_bicep_tasks,
        "needsPythonCoverage": outcome.needs_python_coverage,
        "diagnostic": sanitize_text(outcome.diagnostic, MAX_OUTPUT_CHARS),
    }


def _policy_e2e_section() -> dict[str, Any]:
    return {
        "applicable": False,
        "status": "not-applicable-main-policy",
        "reason": MAIN_CI_EXCLUDED_REASON,
        "conservative": False,
        "taskCount": 0,
        "projects": [],
        "diagnostic": "",
    }


def _conservative_e2e_section(diagnostic: str) -> dict[str, Any]:
    return {
        "applicable": True,
        "status": "conservative-applicable",
        "reason": "plan-error",
        "conservative": True,
        "taskCount": 0,
        "projects": [],
        "diagnostic": sanitize_text(diagnostic, MAX_OUTPUT_CHARS),
    }


def _e2e_section(outcome: preflight.PlanOutcome) -> dict[str, Any]:
    if outcome.conservative:
        return {
            "applicable": True,
            "status": "conservative-applicable",
            "reason": outcome.reason,
            "conservative": True,
            "taskCount": outcome.task_count,
            "projects": _bounded(outcome.projects),
            "diagnostic": sanitize_text(outcome.diagnostic, MAX_OUTPUT_CHARS),
        }
    if outcome.has_tasks:
        return {
            "applicable": True,
            "status": "applicable",
            "reason": outcome.reason,
            "conservative": False,
            "taskCount": outcome.task_count,
            "projects": _bounded(outcome.projects),
            "diagnostic": sanitize_text(outcome.diagnostic, MAX_OUTPUT_CHARS),
        }
    return {
        "applicable": False,
        "status": "not-applicable-no-tasks",
        "reason": NO_TASK_E2E_REASON,
        "conservative": False,
        "taskCount": 0,
        "projects": [],
        "diagnostic": "",
    }


def _conservative_validation_section(diagnostic: str) -> dict[str, Any]:
    return {
        "status": "conservative",
        "reason": "plan-error",
        "conservative": True,
        "hasTasks": True,
        "taskCount": 0,
        "projects": [],
        "platforms": [],
        "targets": [],
        "hasDotnetTasks": True,
        "hasBicepTasks": True,
        "needsPythonCoverage": True,
        "diagnostic": sanitize_text(diagnostic, MAX_OUTPUT_CHARS),
    }


def _conservative_sections(
    *,
    policy_excluded: bool,
    diagnostic: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    validation = _conservative_validation_section(diagnostic)
    if policy_excluded:
        return validation, _policy_e2e_section(), _policy_e2e_section()
    web = _conservative_e2e_section(diagnostic)
    return validation, web, dict(web)


def _plan_status(
    *,
    scope_info: dict[str, str],
    validation: dict[str, Any],
    web: dict[str, Any],
    bff: dict[str, Any],
    affected_projects_known: bool,
) -> str:
    if (
        not affected_projects_known
        or validation["conservative"]
        or web["conservative"]
        or bff["conservative"]
    ):
        return "conservative"
    if scope_info["validation_mode"] == "full":
        return "full"
    if not validation["hasTasks"] and not web["applicable"] and not bff["applicable"]:
        return "empty"
    return "planned"


def _plan_e2e_sections(
    *,
    mode: str,
    base: str,
    head: str,
    timeout: int,
    runner: Any,
    policy_excluded: bool,
    validation_conservative: bool,
    diagnostic: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if policy_excluded:
        return _policy_e2e_section(), _policy_e2e_section()
    if validation_conservative:
        web = _conservative_e2e_section(diagnostic)
        return web, dict(web)
    web = _e2e_section(
        _e2e_plan(
            mode=mode,
            base=base,
            head=head,
            platform="angular",
            timeout=timeout,
            runner=runner,
        )
    )
    bff = _e2e_section(
        _e2e_plan(
            mode=mode,
            base=base,
            head=head,
            platform="dotnet",
            timeout=timeout,
            runner=runner,
        )
    )
    return web, bff


def build_candidate_plan(
    *,
    event_name: str,
    base_sha: str = "",
    head_sha: str = "",
    ref: str = "",
    main_ref: str = scope.DEFAULT_MAIN_REF,
    non_pr_reason: str = DEFAULT_NON_PR_REASON,
    targets: str = DEFAULT_TARGETS,
    timeout: int = DEFAULT_TIMEOUT,
    root: Path | None = None,
    env: dict[str, str] | None = None,
    runner: Runner = run_process,
    resolved_scope: dict[str, str] | None = None,
) -> dict[str, Any]:
    workspace = (root or Path.cwd()).resolve()
    command_env = nx_env(env)
    scope_info = resolve_candidate_scope(
        event_name,
        base_sha,
        head_sha,
        main_ref=main_ref,
        non_pr_reason=non_pr_reason,
        resolved_scope=resolved_scope,
    )
    mode = scope_info["validation_mode"]
    base = scope_info["base"]
    head = scope_info["head"]
    policy_excluded = is_main_ci_policy(event_name, ref)
    parsed_targets = preflight.split_targets(targets)
    preflight_runner = _preflight_runner(workspace, command_env, runner)
    affected_projects, project_error = query_affected_projects(
        mode=mode,
        base=base,
        head=head,
        root=workspace,
        env=command_env,
        timeout=timeout,
        runner=runner,
    )
    if affected_projects is None:
        validation, web, bff = _conservative_sections(
            policy_excluded=policy_excluded, diagnostic=project_error
        )
        known = False
        projects_list: tuple[str, ...] = ()
    else:
        validation_outcome = _validation_plan(
            mode=mode,
            base=base,
            head=head,
            targets=parsed_targets,
            timeout=timeout,
            runner=preflight_runner,
        )
        validation = _validation_section(validation_outcome, mode)
        web, bff = _plan_e2e_sections(
            mode=mode,
            base=base,
            head=head,
            timeout=timeout,
            runner=preflight_runner,
            policy_excluded=policy_excluded,
            validation_conservative=validation["conservative"],
            diagnostic=validation["diagnostic"],
        )
        known = True
        projects_list = affected_projects
    status = _plan_status(
        scope_info=scope_info,
        validation=validation,
        web=web,
        bff=bff,
        affected_projects_known=known,
    )
    return {
        "schemaVersion": 1,
        "generatedAt": utc_now(),
        "event": {"name": event_name, "ref": ref},
        "policy": {"mainCiE2eExcluded": policy_excluded},
        "planStatus": status,
        "scope": {
            "mode": scope_info.get("mode", mode),
            "reason": scope_info.get("reason", ""),
            "base": base,
            "head": head,
            "incrementalBase": scope_info.get("incremental_base", ""),
            "cumulativeBase": scope_info.get("cumulative_base", ""),
            "validationMode": mode,
            "validationReason": scope_info.get("validation_reason", ""),
        },
        "affectedProjects": list(projects_list),
        "affectedProjectCount": len(projects_list),
        "affectedProjectsKnown": known,
        "validation": validation,
        "e2e": {"web": web, "bff": bff},
    }


def _bool(value: Any) -> str:
    return "true" if bool(value) else "false"


def _json_projects(projects: list[str]) -> str:
    return json.dumps(projects, separators=(",", ":"))


def job_output_lines(
    plan: dict[str, Any],
    *,
    max_output_chars: int = MAX_JOB_OUTPUT_CHARS,
    plan_file: str = "",
) -> list[str]:
    scope_info = plan["scope"]
    validation = plan["validation"]
    web = plan["e2e"]["web"]
    bff = plan["e2e"]["bff"]
    projects = list(plan["affectedProjects"])
    known = bool(plan["affectedProjectsKnown"])
    rendered_projects = _json_projects(projects)
    truncated = known and len(rendered_projects) > max_output_chars
    if truncated or not known:
        rendered_projects = "[]"
    outputs = {
        "scope_mode": scope_info["mode"],
        "scope_reason": scope_info["reason"],
        "scope_base": scope_info["base"],
        "scope_head": scope_info["head"],
        "scope_incremental_base": scope_info["incrementalBase"],
        "scope_cumulative_base": scope_info["cumulativeBase"],
        "validation_mode": scope_info["validationMode"],
        "validation_reason": scope_info["validationReason"],
        "event_name": plan["event"]["name"],
        "event_ref": plan["event"]["ref"],
        "plan_status": plan["planStatus"],
        "plan_file": plan_file,
        "affected_projects_known": _bool(known),
        "affected_projects_truncated": _bool(truncated),
        "affected_projects": rendered_projects,
        "affected_project_count": str(plan["affectedProjectCount"]),
        "validation_plan_status": validation["status"],
        "validation_plan_reason": validation["reason"],
        "validation_conservative": _bool(validation["conservative"]),
        "validation_has_tasks": _bool(validation["hasTasks"]),
        "validation_task_count": str(validation["taskCount"]),
        "has_dotnet_tasks": _bool(validation["hasDotnetTasks"]),
        "has_bicep_tasks": _bool(validation["hasBicepTasks"]),
        "needs_python_coverage": _bool(validation["needsPythonCoverage"]),
        "has_web_e2e": _bool(web["applicable"]),
        "web_e2e_status": web["status"],
        "web_e2e_reason": web["reason"],
        "web_e2e_task_count": str(web["taskCount"]),
        "has_bff_e2e": _bool(bff["applicable"]),
        "bff_e2e_status": bff["status"],
        "bff_e2e_reason": bff["reason"],
        "bff_e2e_task_count": str(bff["taskCount"]),
        "e2e_policy": MAIN_CI_POLICY if plan["policy"]["mainCiE2eExcluded"] else "default",
    }
    return [f"{key}={value}" for key, value in outputs.items()]


def write_plan_file(path: Path, plan: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _resolved_scope_from_args(args: argparse.Namespace) -> dict[str, str] | None:
    values = {
        "mode": args.scope_mode,
        "reason": args.scope_reason,
        "base": args.scope_base,
        "head": args.scope_head,
        "incremental_base": args.scope_incremental_base,
        "cumulative_base": args.scope_cumulative_base,
        "validation_mode": args.validation_mode,
        "validation_reason": args.validation_reason,
    }
    if not any(values.values()):
        return None
    return values


def _cmd_candidate_plan(args: argparse.Namespace) -> int:
    event_name = args.event_name or os.environ.get("GITHUB_EVENT_NAME", "")
    if not event_name:
        print("::error::candidate-plan requires --event-name", flush=True)
        return 2
    ref = args.ref or os.environ.get("GITHUB_REF", "")
    root = Path(args.root).expanduser() if args.root else None
    resolved_scope = _resolved_scope_from_args(args)
    plan = build_candidate_plan(
        event_name=event_name,
        base_sha=args.base,
        head_sha=args.head,
        ref=ref,
        main_ref=args.main_ref,
        non_pr_reason=args.non_pr_reason,
        targets=args.targets,
        timeout=args.timeout,
        root=root,
        resolved_scope=resolved_scope,
    )
    if args.plan_file:
        write_plan_file(Path(args.plan_file), plan)
    print(
        "\n".join(
            job_output_lines(plan, max_output_chars=args.max_output_chars, plan_file=args.plan_file)
        ),
        flush=True,
    )
    if plan["planStatus"] == "conservative":
        print(
            "::warning::Candidate planning used conservative fallback; dependent jobs must not treat unknown scope as no tasks.",
            flush=True,
        )
    return 0


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "candidate-plan",
        help="Resolve scope and plan actual candidate validation/E2E applicability once",
    )
    parser.add_argument("--event-name", default="", help="GitHub event name")
    parser.add_argument("--base", default="", help="Candidate base SHA")
    parser.add_argument("--head", default="", help="Candidate head SHA")
    parser.add_argument("--ref", default="", help="GitHub ref for E2E event policy")
    parser.add_argument("--scope-mode", default="", help="Pre-resolved scope mode")
    parser.add_argument("--scope-reason", default="", help="Pre-resolved scope reason")
    parser.add_argument("--scope-base", default="", help="Pre-resolved scope base SHA")
    parser.add_argument("--scope-head", default="", help="Pre-resolved scope head SHA")
    parser.add_argument("--scope-incremental-base", default="")
    parser.add_argument("--scope-cumulative-base", default="")
    parser.add_argument("--validation-mode", default="")
    parser.add_argument("--validation-reason", default="")
    parser.add_argument("--main-ref", default=scope.DEFAULT_MAIN_REF)
    parser.add_argument("--non-pr-reason", default=DEFAULT_NON_PR_REASON)
    parser.add_argument("--targets", default=DEFAULT_TARGETS)
    parser.add_argument("--plan-file", default="", help="Detailed JSON plan artifact path")
    parser.add_argument("--root", default="", help="Workspace root (default: cwd)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument(
        "--max-output-chars",
        type=int,
        default=MAX_JOB_OUTPUT_CHARS,
        help="Maximum affected_projects JSON length emitted inline",
    )
    parser.set_defaults(func=_cmd_candidate_plan)
