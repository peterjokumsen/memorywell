"""Centralized actual-candidate dual-scope Nx planning.

Resolves the exact candidate head and both stack-aware bases once, plans the
incremental validation/E2E graph and the cumulative coverage graph from Nx's
real task graphs, and emits bounded GitHub Actions outputs plus a detailed
versioned machine-readable plan artifact. Synthetic affected contracts never
participate in candidate scheduling.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import Any

from . import e2e_matrix, graph_evaluator, preflight, scope
from .command_runner import CommandResult, Runner, nx_env, run_process
from .validation import sanitize_text

PLAN_SCHEMA_VERSION = 2
DEFAULT_TARGETS = "lint,build,format:check,test:coverage"
INCREMENTAL_TARGETS = "lint,build,format:check"
CUMULATIVE_TARGETS = "test:coverage"
DEFAULT_NON_PR_REASON = "main-or-manual-full"
DEFAULT_TIMEOUT = 300
MAX_OUTPUT_CHARS = 500
MAX_JOB_OUTPUT_CHARS = 4096
MAX_PROJECT_ITEMS = 100
MAIN_CI_EXCLUDED_REASON = "main-ci-e2e-excluded"
MAIN_CI_POLICY = "main-ci-e2e-excluded"
NO_TASK_E2E_REASON = "no-tasks"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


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


def _bounded(items: tuple[str, ...] | list[str], limit: int = MAX_PROJECT_ITEMS) -> list[str]:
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
    "incremental_reason",
    "cumulative_reason",
    "validation_mode",
    "validation_reason",
)


def _default_incremental_reason(reason: str) -> str:
    return "pr-incremental" if reason == "pr-cumulative" else reason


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
    if not resolved["incremental_reason"]:
        resolved["incremental_reason"] = _default_incremental_reason(
            resolved["reason"]
        )
    if not resolved["cumulative_reason"]:
        resolved["cumulative_reason"] = resolved["reason"]
    return resolved


def resolve_candidate_scope(
    event_name: str,
    base_sha: str,
    head_sha: str,
    *,
    main_ref: str = scope.DEFAULT_MAIN_REF,
    non_pr_reason: str = DEFAULT_NON_PR_REASON,
    ref: str = "",
    resolved_scope: dict[str, str] | None = None,
) -> dict[str, str]:
    if resolved_scope is not None:
        return _normalize_resolved_scope(resolved_scope)
    resolved = _parse_scope_lines(
        scope.resolve_scope(event_name, base_sha, head_sha, main_ref, ref=ref)
    )
    keep_scope = event_name in {"pull_request", "merge_group"} or (
        event_name == "push" and ref in scope.MAIN_REFS
    )
    if keep_scope:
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
                "incremental_reason": non_pr_reason,
                "cumulative_reason": non_pr_reason,
            }
        )
        validation_mode = "full"
        validation_reason = non_pr_reason
    resolved["validation_mode"] = validation_mode
    resolved["validation_reason"] = validation_reason
    return _normalize_resolved_scope(resolved)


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
    elif mode == "full":
        command = ["pnpm", "exec", "nx", "show", "projects", "--json"]
    else:
        return None, f"unsupported project query mode: {mode}"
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
        "hasPythonTasks": outcome.has_python_tasks,
        "hasBicepTasks": outcome.has_bicep_tasks,
        "needsPythonBackend": outcome.needs_python_backend,
        "needsPythonCoverage": outcome.needs_python_coverage,
        "needsPythonLint": outcome.needs_python_lint,
        "diagnostic": sanitize_text(outcome.diagnostic, MAX_OUTPUT_CHARS),
    }


def _matrix_context(
    *,
    suite: str,
    platform: str,
    scope_entry: dict[str, Any],
    head: str,
    reason: str,
    run_id: str,
    run_attempt: str,
    capture_screenshots: bool,
    caller: str = "ci",
) -> dict[str, Any]:
    mode = scope_entry.get("mode", "")
    base = scope_entry.get("base", "")
    if mode not in {"affected", "full"}:
        mode = "full"
        base = ""
    return {
        "suite": suite,
        "platform": platform,
        "mode": mode,
        "base": base if mode == "affected" else "",
        "head": head,
        "reason": reason,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "caller": caller,
        "capture_screenshots": capture_screenshots,
    }


def _attach_matrix(
    section: dict[str, Any],
    context: dict[str, Any] | None,
    *,
    bundle: e2e_matrix.MatrixBundle | None = None,
    status: str = "",
    reason: str = "",
) -> dict[str, Any]:
    if context is None:
        return section
    if bundle is None:
        bundle = e2e_matrix.build_matrix_bundle(
            suite=context["suite"],
            platform=context["platform"],
            projects=[],
            status=status or section["status"],
            reason=reason or section["reason"],
            mode=context["mode"],
            base=context["base"],
            head=context["head"],
            run_id=context["run_id"],
            run_attempt=context["run_attempt"],
            caller=context["caller"],
            capture_screenshots=context["capture_screenshots"],
        )
    section["matrix"] = bundle.manifest
    section["matrixInclude"] = bundle.matrix["include"]
    return section


def _policy_e2e_section(matrix_context: dict[str, Any] | None = None) -> dict[str, Any]:
    section = {
        "applicable": False,
        "status": "not-applicable-main-policy",
        "reason": MAIN_CI_EXCLUDED_REASON,
        "conservative": False,
        "taskCount": 0,
        "projects": [],
        "diagnostic": "",
    }
    return _attach_matrix(
        section,
        matrix_context,
        status="not-applicable",
        reason=MAIN_CI_EXCLUDED_REASON,
    )


def _conservative_e2e_section(
    diagnostic: str, matrix_context: dict[str, Any] | None = None
) -> dict[str, Any]:
    section = {
        "applicable": True,
        "status": "conservative-applicable",
        "reason": "plan-error",
        "conservative": True,
        "taskCount": 0,
        "projects": [],
        "diagnostic": sanitize_text(diagnostic, MAX_OUTPUT_CHARS),
    }
    return _attach_matrix(
        section, matrix_context, status="conservative", reason="plan-error"
    )


def _e2e_section(
    outcome: preflight.PlanOutcome,
    matrix_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if outcome.conservative:
        section = {
            "applicable": True,
            "status": "conservative-applicable",
            "reason": outcome.reason,
            "conservative": True,
            "taskCount": outcome.task_count,
            "projects": _bounded(outcome.projects),
            "diagnostic": sanitize_text(outcome.diagnostic, MAX_OUTPUT_CHARS),
        }
        bundle = None
        if matrix_context is not None:
            conservative_context = dict(matrix_context)
            conservative_context["reason"] = outcome.reason or "conservative"
            bundle = e2e_matrix.matrix_from_outcome(
                outcome,
                **conservative_context,
            )
        return _attach_matrix(section, matrix_context, bundle=bundle)
    if outcome.has_tasks:
        section = {
            "applicable": True,
            "status": "applicable",
            "reason": outcome.reason,
            "conservative": False,
            "taskCount": outcome.task_count,
            "projects": _bounded(outcome.projects),
            "diagnostic": sanitize_text(outcome.diagnostic, MAX_OUTPUT_CHARS),
        }
    else:
        section = {
            "applicable": False,
            "status": "not-applicable-no-tasks",
            "reason": NO_TASK_E2E_REASON,
            "conservative": False,
            "taskCount": 0,
            "projects": [],
            "diagnostic": "",
        }
    bundle = None
    if matrix_context is not None:
        bundle = e2e_matrix.matrix_from_outcome(
            outcome,
            **matrix_context,
        )
    return _attach_matrix(section, matrix_context, bundle=bundle)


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
        "hasPythonTasks": True,
        "hasBicepTasks": True,
        "needsPythonBackend": True,
        "needsPythonCoverage": True,
        "needsPythonLint": True,
        "diagnostic": sanitize_text(diagnostic, MAX_OUTPUT_CHARS),
    }


def _scope_model(scope_info: dict[str, str]) -> dict[str, Any]:
    head = scope_info.get("head", "")
    overall_mode = scope_info.get("validation_mode", "") or scope_info.get("mode", "")
    if overall_mode not in {"affected", "full"}:
        overall_mode = "unknown"
    if overall_mode == "full":
        incremental_mode = "full"
        cumulative_mode = "full"
    elif overall_mode == "affected":
        incremental_mode = (
            "affected"
            if SHA_RE.fullmatch(head) and SHA_RE.fullmatch(scope_info.get("incremental_base", ""))
            else "unknown"
        )
        cumulative_mode = (
            "affected"
            if SHA_RE.fullmatch(head) and SHA_RE.fullmatch(scope_info.get("cumulative_base", ""))
            else "unknown"
        )
    else:
        incremental_mode = "unknown"
        cumulative_mode = "unknown"
    incremental_reason = str(
        scope_info.get("incremental_reason")
        or scope_info.get("validation_reason")
        or scope_info.get("reason")
        or "unknown"
    )
    cumulative_reason = str(
        scope_info.get("cumulative_reason")
        or scope_info.get("validation_reason")
        or scope_info.get("reason")
        or "unknown"
    )
    return {
        "head": head,
        "incremental": {
            "mode": incremental_mode,
            "base": scope_info.get("incremental_base", "")
            if incremental_mode == "affected"
            else "",
            "head": head,
            "reason": incremental_reason,
            "status": "unknown",
        },
        "cumulative": {
            "mode": cumulative_mode,
            "base": scope_info.get("cumulative_base", "")
            if cumulative_mode == "affected"
            else "",
            "head": head,
            "reason": cumulative_reason,
            "status": "unknown",
        },
    }


def _scope_query_key(mode: str, base: str, head: str) -> tuple[str, str, str]:
    if mode == "affected":
        return ("affected", base, head)
    return (mode, "", "")


def _scope_query_diagnostic(mode: str, scope_name: str) -> str:
    return (
        f"{scope_name} scope could not be verified ({mode}); conservative/full "
        "planning was used."
    )


def _e2e_matrix_contexts(
    incremental_scope: dict[str, Any],
    *,
    head: str,
    reason: str,
    run_id: str,
    run_attempt: str,
    capture_screenshots: bool,
) -> dict[str, dict[str, Any]]:
    scope_entry = {
        "mode": incremental_scope["mode"],
        "base": incremental_scope["base"] if incremental_scope["mode"] == "affected" else "",
    }
    return {
        suite: _matrix_context(
            suite=suite,
            platform=platform,
            scope_entry=scope_entry,
            head=head or incremental_scope.get("head", ""),
            reason=reason or incremental_scope.get("reason", ""),
            run_id=run_id,
            run_attempt=run_attempt,
            capture_screenshots=capture_screenshots,
        )
        for suite, platform in (("web", "angular"), ("bff", "python"))
    }


def _e2e_sections_for_incremental(
    *,
    scope_model: dict[str, Any],
    timeout: int,
    runner: Any,
    policy_excluded: bool,
    incremental_validation: dict[str, Any],
    matrix_contexts: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    if policy_excluded:
        return (
            _policy_e2e_section(matrix_contexts["web"]),
            _policy_e2e_section(matrix_contexts["bff"]),
        )
    incremental = scope_model["incremental"]
    if incremental_validation["conservative"]:
        diagnostic = incremental_validation.get("diagnostic") or "Incremental planning was conservative."
        web = _conservative_e2e_section(diagnostic, matrix_contexts["web"])
        return web, _conservative_e2e_section(diagnostic, matrix_contexts["bff"])
    mode = incremental["mode"]
    base = incremental["base"]
    head = incremental["head"]
    web = _e2e_section(
        _e2e_plan(
            mode=mode,
            base=base,
            head=head,
            platform="angular",
            timeout=timeout,
            runner=runner,
        ),
        matrix_contexts["web"],
    )
    bff = _e2e_section(
        _e2e_plan(
            mode=mode,
            base=base,
            head=head,
            platform="python",
            timeout=timeout,
            runner=runner,
        ),
        matrix_contexts["bff"],
    )
    return web, bff


def _scope_status(
    *,
    scope_mode: str,
    known: bool,
    validation: dict[str, Any],
    e2e: dict[str, dict[str, Any]] | None = None,
) -> str:
    if not known or scope_mode == "unknown" or validation["conservative"]:
        return "conservative"
    if any(suite.get("conservative") for suite in (e2e or {}).values()):
        return "conservative"
    if scope_mode == "full":
        return "full"
    if validation["hasTasks"] or any(
        suite.get("applicable") for suite in (e2e or {}).values()
    ):
        return "planned"
    return "empty"


def _comparison_section(
    incremental: dict[str, Any], cumulative: dict[str, Any]
) -> dict[str, Any]:
    if not (
        incremental["affectedProjectsKnown"]
        and cumulative["affectedProjectsKnown"]
    ):
        return {
            "available": False,
            "reason": "Both affected-project sets must be verified to compare scopes.",
            "overlapProjectCount": None,
            "cumulativeOnlyProjectCount": None,
            "incrementalOnlyProjectCount": None,
            "cumulativeOnlyProjects": [],
            "incrementalOnlyProjects": [],
        }
    incremental_set = set(incremental["affectedProjects"])
    cumulative_set = set(cumulative["affectedProjects"])
    cumulative_only = sorted(cumulative_set - incremental_set)
    incremental_only = sorted(incremental_set - cumulative_set)
    return {
        "available": True,
        "incrementalProjectCount": len(incremental_set),
        "cumulativeProjectCount": len(cumulative_set),
        "overlapProjectCount": len(incremental_set & cumulative_set),
        "cumulativeOnlyProjectCount": len(cumulative_only),
        "incrementalOnlyProjectCount": len(incremental_only),
        "cumulativeOnlyProjects": _bounded(cumulative_only),
        "incrementalOnlyProjects": _bounded(incremental_only),
    }


def _plans_status(
    *,
    scope_model: dict[str, Any],
    incremental_status: str,
    cumulative_status: str,
) -> str:
    if (
        incremental_status == "conservative"
        or cumulative_status == "conservative"
        or scope_model["incremental"]["mode"] == "unknown"
        or scope_model["cumulative"]["mode"] == "unknown"
    ):
        return "conservative"
    if (
        scope_model["incremental"]["mode"] == "full"
        and scope_model["cumulative"]["mode"] == "full"
    ):
        return "full"
    if incremental_status == "empty" and cumulative_status == "empty":
        return "empty"
    return "planned"


class _CliPlanSession:
    def __init__(
        self,
        workspace: Path,
        command_env: dict[str, str],
        timeout: int,
        runner: Runner,
    ) -> None:
        self.workspace = workspace
        self.command_env = command_env
        self.timeout = timeout
        self.runner = runner
        self.preflight_runner = _preflight_runner(workspace, command_env, runner)
        self.project_cache: dict[
            tuple[str, str, str], tuple[tuple[str, ...] | None, str]
        ] = {}
        self.plan_cache: dict[
            tuple[str, str, str, tuple[str, ...]], preflight.PlanOutcome
        ] = {}

    def projects_for(
        self, scope_entry: dict[str, Any], scope_name: str
    ) -> tuple[tuple[str, ...] | None, str]:
        mode = scope_entry["mode"]
        if mode == "unknown":
            return None, _scope_query_diagnostic(mode, scope_name)
        key = _scope_query_key(mode, scope_entry["base"], scope_entry["head"])
        if key not in self.project_cache:
            self.project_cache[key] = query_affected_projects(
                mode=mode,
                base=scope_entry["base"],
                head=scope_entry["head"],
                root=self.workspace,
                env=self.command_env,
                timeout=self.timeout,
                runner=self.runner,
            )
        return self.project_cache[key]

    def _plan_outcome(
        self,
        scope_entry: dict[str, Any],
        targets: tuple[str, ...],
    ) -> preflight.PlanOutcome:
        mode = scope_entry["mode"]
        base = scope_entry["base"] if mode == "affected" else ""
        head = scope_entry["head"] if mode == "affected" else ""
        key = (mode, base, head, targets)
        if key not in self.plan_cache:
            self.plan_cache[key] = _validation_plan(
                mode=mode,
                base=base,
                head=head,
                targets=targets,
                timeout=self.timeout,
                runner=self.preflight_runner,
            )
        return self.plan_cache[key]

    def validation_section(
        self,
        scope_entry: dict[str, Any],
        targets: tuple[str, ...],
        *,
        projects_known: bool,
        project_error: str,
        scope_name: str,
    ) -> dict[str, Any]:
        if not projects_known:
            return _conservative_validation_section(
                project_error
                or _scope_query_diagnostic(scope_entry["mode"], scope_name)
            )
        outcome = self._plan_outcome(scope_entry, targets)
        return _validation_section(outcome, scope_entry["mode"])


def _assemble_candidate_plan(
    *,
    event_name: str,
    ref: str,
    scope_model: dict[str, Any],
    incremental_targets: tuple[str, ...],
    cumulative_targets: tuple[str, ...],
    policy_excluded: bool,
    incremental_projects: tuple[str, ...] | None,
    cumulative_projects: tuple[str, ...] | None,
    incremental_validation: dict[str, Any],
    cumulative_validation: dict[str, Any],
    web: dict[str, Any],
    bff: dict[str, Any],
    evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    incremental_known = incremental_projects is not None
    cumulative_known = cumulative_projects is not None
    incremental_projects_list = list(incremental_projects or ())
    cumulative_projects_list = list(cumulative_projects or ())
    incremental_status = _scope_status(
        scope_mode=scope_model["incremental"]["mode"],
        known=incremental_known,
        validation=incremental_validation,
        e2e={"web": web, "bff": bff},
    )
    cumulative_status = _scope_status(
        scope_mode=scope_model["cumulative"]["mode"],
        known=cumulative_known,
        validation=cumulative_validation,
    )
    scope_model["incremental"]["status"] = incremental_status
    scope_model["cumulative"]["status"] = cumulative_status
    status = _plans_status(
        scope_model=scope_model,
        incremental_status=incremental_status,
        cumulative_status=cumulative_status,
    )
    incremental_section = {
        "mode": scope_model["incremental"]["mode"],
        "base": scope_model["incremental"]["base"],
        "head": scope_model["incremental"]["head"],
        "reason": scope_model["incremental"]["reason"],
        "status": incremental_status,
        "affectedProjects": incremental_projects_list,
        "affectedProjectCount": len(incremental_projects_list),
        "affectedProjectsKnown": incremental_known,
        "targets": list(incremental_targets),
        "validation": incremental_validation,
        "e2e": {"web": web, "bff": bff},
    }
    cumulative_section = {
        "mode": scope_model["cumulative"]["mode"],
        "base": scope_model["cumulative"]["base"],
        "head": scope_model["cumulative"]["head"],
        "reason": scope_model["cumulative"]["reason"],
        "status": cumulative_status,
        "affectedProjects": cumulative_projects_list,
        "affectedProjectCount": len(cumulative_projects_list),
        "affectedProjectsKnown": cumulative_known,
        "targets": list(cumulative_targets),
        "validation": cumulative_validation,
        "hasPythonTasks": cumulative_validation["hasPythonTasks"],
    }
    plan: dict[str, Any] = {
        "schemaVersion": PLAN_SCHEMA_VERSION,
        "generatedAt": utc_now(),
        "event": {"name": event_name, "ref": ref},
        "policy": {"mainCiE2eExcluded": policy_excluded},
        "planStatus": status,
        "scope": scope_model,
        "incremental": incremental_section,
        "cumulative": cumulative_section,
        "comparison": _comparison_section(
            incremental_section, cumulative_section
        ),
    }
    if evaluation is not None:
        plan["evaluation"] = evaluation
    return plan


def _evaluator_task_entry(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError("malformed-evaluator-response: task entry is not an object.")
    project = item.get("project")
    target = item.get("target")
    if (
        not isinstance(project, str)
        or not project
        or not isinstance(target, str)
        or not target
    ):
        raise ValueError("malformed-evaluator-response: task entry lacks project/target.")
    task_id = item.get("id")
    return {
        "id": task_id if isinstance(task_id, str) else f"{project}:{target}",
        "target": {"project": project, "target": target},
    }


def _evaluator_task_entries(task_graph: Any) -> list[dict[str, Any]]:
    if not isinstance(task_graph, dict):
        raise ValueError("malformed-evaluator-response: missing task graph.")
    tasks_raw = task_graph.get("tasks")
    if not isinstance(tasks_raw, list):
        raise ValueError("malformed-evaluator-response: task graph tasks are invalid.")
    return [_evaluator_task_entry(item) for item in tasks_raw]


def _evaluator_node_tag_entry(project: Any, tags: Any) -> tuple[str, dict[str, Any]]:
    if (
        not isinstance(project, str)
        or not isinstance(tags, list)
        or not all(isinstance(tag, str) for tag in tags)
    ):
        raise ValueError("malformed-evaluator-response: nodeTags are invalid.")
    return project, {"data": {"tags": list(tags)}}


def _evaluator_node_tags(node_tags: Any) -> dict[str, Any]:
    if node_tags is None:
        return {}
    if not isinstance(node_tags, dict):
        raise ValueError("malformed-evaluator-response: nodeTags must be an object.")
    return dict(
        _evaluator_node_tag_entry(project, tags)
        for project, tags in node_tags.items()
    )


def _evaluator_task_payload(
    task_graph: Any, node_tags: Any
) -> dict[str, Any]:
    return {
        "graph": {"nodes": _evaluator_node_tags(node_tags)},
        "tasks": {"tasks": _evaluator_task_entries(task_graph)},
    }


class _EvaluatorQueryBatch:
    def __init__(self) -> None:
        self.queries: list[dict[str, Any]] = []
        self.query_ids: dict[tuple[Any, ...], str] = {}
        self.e2e_ids: dict[str, str | None] = {"web": None, "bff": None}

    def add(
        self,
        query_id: str,
        *,
        mode: str,
        base: str = "",
        head: str = "",
        targets: tuple[str, ...] = (),
        exclude: tuple[str, ...] = (),
        projects: tuple[str, ...] = (),
    ) -> str:
        key = (
            mode,
            base if mode == "affected" else "",
            head if mode == "affected" else "",
            targets,
            exclude,
            projects,
        )
        if key in self.query_ids:
            return self.query_ids[key]
        query: dict[str, Any] = {"id": query_id, "mode": mode}
        if mode == "affected":
            query["base"] = base
            query["head"] = head
        for field, value in (
            ("targets", targets),
            ("exclude", exclude),
            ("projects", projects),
        ):
            if value:
                query[field] = list(value)
        self.queries.append(query)
        self.query_ids[key] = query_id
        return query_id

    def add_projects(self, scope_entry: dict[str, Any], name: str) -> str | None:
        mode = scope_entry["mode"]
        if mode == "unknown":
            return None
        return self.add(
            f"{name}.projects",
            mode=mode,
            base=scope_entry["base"],
            head=scope_entry["head"],
        )

    def add_plan(
        self,
        scope_entry: dict[str, Any],
        targets: tuple[str, ...],
        name: str,
    ) -> str | None:
        mode = scope_entry["mode"]
        if mode == "unknown":
            return None
        return self.add(
            f"{name}.plan",
            mode=mode,
            base=scope_entry["base"],
            head=scope_entry["head"],
            targets=targets,
        )

    def _add_e2e(self, suite: str, platform: str, scope_entry: dict[str, Any]) -> None:
        query_id = f"incremental.e2e.{suite}"
        if scope_entry["mode"] == "affected":
            self.e2e_ids[suite] = self.add(
                query_id,
                mode="affected",
                base=scope_entry["base"],
                head=scope_entry["head"],
                targets=("e2e",),
                exclude=("*", f"!tag:platform:{platform}"),
            )
            return
        self.e2e_ids[suite] = self.add(
            query_id,
            mode="full",
            targets=("e2e",),
            projects=(f"tag:platform:{platform}",),
        )

    def add_e2e(self, incremental_scope: dict[str, Any]) -> None:
        if incremental_scope["mode"] not in {"affected", "full"}:
            return
        self._add_e2e("web", "angular", incremental_scope)
        self._add_e2e("bff", "python", incremental_scope)


def _evaluator_response_for_queries(
    evaluator: graph_evaluator.Evaluator,
    queries: list[dict[str, Any]],
    *,
    workspace: Path,
    timeout: int,
    command_env: dict[str, str],
) -> graph_evaluator.EvaluationResponse:
    if not queries:
        return graph_evaluator.EvaluationResponse(
            payload=None,
            duration_seconds=0.0,
            error="no-incremental-or-cumulative-scope-queries",
        )
    return evaluator(
        [{"kind": "queries", "queries": queries}],
        root=workspace,
        timeout=timeout,
        env=command_env,
    )


class _EvaluatorResultIndex:
    def __init__(self, response: graph_evaluator.EvaluationResponse) -> None:
        self.response = response
        self.results: dict[str, dict[str, Any]] = {}
        self.error = ""
        if not response.ok:
            self.error = response.error or "Nx graph evaluator failed."
            return
        self._index_results()

    def _index_results(self) -> None:
        for item in self.response.operation_results("queries"):
            query_id = item.get("id")
            if not isinstance(query_id, str) or not query_id or query_id in self.results:
                self.results = {}
                self.error = "malformed-evaluator-response: duplicate or unidentified query result."
                return
            self.results[query_id] = item

    def _query_result(
        self,
        query_id: str,
        scope_name: str,
        label: str,
    ) -> tuple[dict[str, Any] | None, str]:
        if not self.response.ok:
            return None, self.error
        result = self.results.get(query_id)
        if not isinstance(result, dict):
            return None, f"Nx graph evaluator omitted the {scope_name} {label}."
        if result.get("error"):
            return None, sanitize_text(str(result["error"]), MAX_OUTPUT_CHARS)
        return result, ""

    def projects(
        self,
        query_id: str | None,
        scope_name: str,
        mode: str,
    ) -> tuple[tuple[str, ...] | None, str]:
        if query_id is None:
            return None, _scope_query_diagnostic(mode, scope_name)
        result, error = self._query_result(query_id, scope_name, "project query")
        if result is None:
            return None, error
        raw_projects = result.get("projects")
        if not isinstance(raw_projects, list) or not all(
            isinstance(item, str) for item in raw_projects
        ):
            return None, (
                f"malformed-evaluator-response: invalid {scope_name} affected project list."
            )
        return tuple(sorted(set(raw_projects))), ""

    def outcome(
        self,
        query_id: str | None,
        scope_name: str,
        mode: str,
        *,
        platform: str = "",
    ) -> tuple[preflight.PlanOutcome | None, str]:
        if query_id is None or mode == "unknown":
            return None, _scope_query_diagnostic(mode, scope_name)
        result, error = self._query_result(query_id, scope_name, "task plan")
        if result is None:
            return None, error
        try:
            payload = _evaluator_task_payload(
                result.get("taskGraph"), result.get("nodeTags")
            )
        except ValueError as error:
            return None, str(error)
        return preflight.summarize_task_graph(payload, mode=mode, platform=platform), ""


def _evaluator_validation_section(
    results: _EvaluatorResultIndex,
    query_id: str | None,
    scope_name: str,
    scope_entry: dict[str, Any],
    *,
    projects_known: bool,
    project_error: str,
) -> dict[str, Any]:
    if not projects_known:
        return _conservative_validation_section(project_error)
    outcome, error = results.outcome(query_id, scope_name, scope_entry["mode"])
    if outcome is None:
        return _conservative_validation_section(error)
    return _validation_section(outcome, scope_entry["mode"])


def _evaluator_e2e_section(
    results: _EvaluatorResultIndex,
    query_id: str | None,
    scope_name: str,
    mode: str,
    *,
    platform: str,
    matrix_context: dict[str, Any],
) -> dict[str, Any]:
    outcome, error = results.outcome(query_id, scope_name, mode, platform=platform)
    if outcome is None:
        return _conservative_e2e_section(error, matrix_context)
    return _e2e_section(outcome, matrix_context)


def _evaluator_e2e_sections(
    results: _EvaluatorResultIndex,
    batch: _EvaluatorQueryBatch,
    incremental_scope: dict[str, Any],
    *,
    policy_excluded: bool,
    incremental_validation: dict[str, Any],
    incremental_projects: tuple[str, ...] | None,
    incremental_error: str,
    matrix_contexts: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    if policy_excluded:
        return (
            _policy_e2e_section(matrix_contexts["web"]),
            _policy_e2e_section(matrix_contexts["bff"]),
        )
    if incremental_validation["conservative"]:
        diagnostic = (
            incremental_validation.get("diagnostic")
            or "Incremental validation planning was conservative."
        )
        return (
            _conservative_e2e_section(diagnostic, matrix_contexts["web"]),
            _conservative_e2e_section(diagnostic, matrix_contexts["bff"]),
        )
    if incremental_projects is None:
        return (
            _conservative_e2e_section(incremental_error, matrix_contexts["web"]),
            _conservative_e2e_section(incremental_error, matrix_contexts["bff"]),
        )
    mode = incremental_scope["mode"]
    return (
        _evaluator_e2e_section(
            results,
            batch.e2e_ids["web"],
            "incremental angular E2E",
            mode,
            platform="angular",
            matrix_context=matrix_contexts["web"],
        ),
        _evaluator_e2e_section(
            results,
            batch.e2e_ids["bff"],
            "incremental Python E2E",
            mode,
            platform="python",
            matrix_context=matrix_contexts["bff"],
        ),
    )


def _evaluator_metadata(
    response: graph_evaluator.EvaluationResponse,
    query_count: int,
) -> dict[str, Any]:
    payload = response.payload if isinstance(response.payload, dict) else {}
    metrics = payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {}
    graph_init_ms = metrics.get("graphInitializationMs")
    evaluation: dict[str, Any] = {
        "engine": "evaluator",
        "graphInitializationCount": response.graph_initialization_count,
        "nxSubprocessCount": response.nx_subprocess_count,
        "nxVersion": response.nx_version,
        "durationSeconds": round(response.duration_seconds, 3),
        "queryCount": query_count,
        "error": sanitize_text(response.error, MAX_OUTPUT_CHARS),
    }
    if isinstance(graph_init_ms, (int, float)) and not isinstance(graph_init_ms, bool):
        evaluation["graphInitializationMs"] = round(float(graph_init_ms), 3)
    return evaluation


def _build_candidate_plan_evaluator(
    *,
    event_name: str,
    base_sha: str,
    head_sha: str,
    ref: str,
    main_ref: str,
    non_pr_reason: str,
    targets: tuple[tuple[str, ...], tuple[str, ...]],
    timeout: int,
    workspace: Path,
    command_env: dict[str, str],
    resolved_scope: dict[str, str] | None,
    evaluator: graph_evaluator.Evaluator,
    run_identity: tuple[str, str],
) -> dict[str, Any]:
    parsed_incremental_targets, parsed_cumulative_targets = targets
    run_id, run_attempt = run_identity
    scope_info = resolve_candidate_scope(
        event_name,
        base_sha,
        head_sha,
        main_ref=main_ref,
        non_pr_reason=non_pr_reason,
        ref=ref,
        resolved_scope=resolved_scope,
    )
    scope_model = _scope_model(scope_info)
    policy_excluded = is_main_ci_policy(event_name, ref)
    incremental_scope = scope_model["incremental"]
    cumulative_scope = scope_model["cumulative"]
    matrix_contexts = _e2e_matrix_contexts(
        incremental_scope,
        head=scope_info.get("head", "") or head_sha,
        reason=incremental_scope.get("reason", ""),
        run_id=run_id,
        run_attempt=run_attempt,
        capture_screenshots=event_name == "pull_request",
    )
    batch = _EvaluatorQueryBatch()
    incremental_projects_id = batch.add_projects(incremental_scope, "incremental")
    cumulative_projects_id = batch.add_projects(cumulative_scope, "cumulative")
    incremental_validation_id = batch.add_plan(
        incremental_scope, parsed_incremental_targets, "incremental"
    )
    cumulative_validation_id = batch.add_plan(
        cumulative_scope, parsed_cumulative_targets, "cumulative"
    )
    if not policy_excluded:
        batch.add_e2e(incremental_scope)
    response = _evaluator_response_for_queries(
        evaluator,
        batch.queries,
        workspace=workspace,
        timeout=timeout,
        command_env=command_env,
    )
    results = _EvaluatorResultIndex(response)
    incremental_projects, incremental_error = results.projects(
        incremental_projects_id, "incremental", incremental_scope["mode"]
    )
    incremental_validation = _evaluator_validation_section(
        results,
        incremental_validation_id,
        "incremental",
        incremental_scope,
        projects_known=incremental_projects is not None,
        project_error=incremental_error,
    )
    web, bff = _evaluator_e2e_sections(
        results,
        batch,
        incremental_scope,
        policy_excluded=policy_excluded,
        incremental_validation=incremental_validation,
        incremental_projects=incremental_projects,
        incremental_error=incremental_error,
        matrix_contexts=matrix_contexts,
    )
    cumulative_projects, cumulative_error = results.projects(
        cumulative_projects_id, "cumulative", cumulative_scope["mode"]
    )
    cumulative_validation = _evaluator_validation_section(
        results,
        cumulative_validation_id,
        "cumulative",
        cumulative_scope,
        projects_known=cumulative_projects is not None,
        project_error=cumulative_error,
    )
    evaluation = _evaluator_metadata(response, len(batch.queries))
    if results.error and not evaluation["error"]:
        evaluation["error"] = sanitize_text(results.error, MAX_OUTPUT_CHARS)
    return _assemble_candidate_plan(
        event_name=event_name,
        ref=ref,
        scope_model=scope_model,
        incremental_targets=parsed_incremental_targets,
        cumulative_targets=parsed_cumulative_targets,
        policy_excluded=policy_excluded,
        incremental_projects=incremental_projects,
        cumulative_projects=cumulative_projects,
        incremental_validation=incremental_validation,
        cumulative_validation=cumulative_validation,
        web=web,
        bff=bff,
        evaluation=evaluation,
    )


def build_candidate_plan(
    *,
    event_name: str,
    base_sha: str = "",
    head_sha: str = "",
    ref: str = "",
    main_ref: str = scope.DEFAULT_MAIN_REF,
    non_pr_reason: str = DEFAULT_NON_PR_REASON,
    incremental_targets: str = INCREMENTAL_TARGETS,
    cumulative_targets: str = CUMULATIVE_TARGETS,
    timeout: int = DEFAULT_TIMEOUT,
    root: Path | None = None,
    env: dict[str, str] | None = None,
    runner: Runner = run_process,
    **options: Any,
) -> dict[str, Any]:
    engine = str(options.pop("engine", "auto"))
    evaluator = options.pop("evaluator", None)
    resolved_scope: dict[str, str] | None = options.pop("resolved_scope", None)
    run_id = str(options.pop("run_id", "") or os.environ.get("GITHUB_RUN_ID", ""))
    run_attempt = str(
        options.pop("run_attempt", "")
        or os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    )
    if options:
        unexpected = ", ".join(sorted(options))
        raise TypeError(f"Unexpected candidate plan option(s): {unexpected}")
    workspace = (root or Path.cwd()).resolve()
    command_env = nx_env(env)
    parsed_incremental_targets = preflight.split_targets(incremental_targets)
    parsed_cumulative_targets = preflight.split_targets(cumulative_targets)
    effective_engine = engine
    if effective_engine == "auto":
        effective_engine = (
            "evaluator"
            if evaluator is not None or runner is run_process
            else "nx-cli"
        )
    if effective_engine not in {"evaluator", "nx-cli"}:
        raise ValueError(f"Unsupported candidate planning engine: {effective_engine}")
    if effective_engine == "evaluator":
        return _build_candidate_plan_evaluator(
            event_name=event_name,
            base_sha=base_sha,
            head_sha=head_sha,
            ref=ref,
            main_ref=main_ref,
            non_pr_reason=non_pr_reason,
            targets=(parsed_incremental_targets, parsed_cumulative_targets),
            timeout=timeout,
            workspace=workspace,
            command_env=command_env,
            resolved_scope=resolved_scope,
            evaluator=evaluator or graph_evaluator.run_operations,
            run_identity=(run_id, run_attempt),
        )
    scope_info = resolve_candidate_scope(
        event_name,
        base_sha,
        head_sha,
        main_ref=main_ref,
        non_pr_reason=non_pr_reason,
        ref=ref,
        resolved_scope=resolved_scope,
    )
    scope_model = _scope_model(scope_info)
    policy_excluded = is_main_ci_policy(event_name, ref)
    session = _CliPlanSession(workspace, command_env, timeout, runner)
    incremental_projects, incremental_error = session.projects_for(
        scope_model["incremental"], "incremental"
    )
    incremental_validation = session.validation_section(
        scope_model["incremental"],
        parsed_incremental_targets,
        projects_known=incremental_projects is not None,
        project_error=incremental_error,
        scope_name="incremental",
    )
    matrix_contexts = _e2e_matrix_contexts(
        scope_model["incremental"],
        head=scope_info.get("head", "") or head_sha,
        reason=scope_model["incremental"].get("reason", ""),
        run_id=run_id,
        run_attempt=run_attempt,
        capture_screenshots=event_name == "pull_request",
    )
    web, bff = _e2e_sections_for_incremental(
        scope_model=scope_model,
        timeout=timeout,
        runner=session.preflight_runner,
        policy_excluded=policy_excluded,
        incremental_validation=incremental_validation,
        matrix_contexts=matrix_contexts,
    )
    cumulative_projects, cumulative_error = session.projects_for(
        scope_model["cumulative"], "cumulative"
    )
    cumulative_validation = session.validation_section(
        scope_model["cumulative"],
        parsed_cumulative_targets,
        projects_known=cumulative_projects is not None,
        project_error=cumulative_error,
        scope_name="cumulative",
    )
    return _assemble_candidate_plan(
        event_name=event_name,
        ref=ref,
        scope_model=scope_model,
        incremental_targets=parsed_incremental_targets,
        cumulative_targets=parsed_cumulative_targets,
        policy_excluded=policy_excluded,
        incremental_projects=incremental_projects,
        cumulative_projects=cumulative_projects,
        incremental_validation=incremental_validation,
        cumulative_validation=cumulative_validation,
        web=web,
        bff=bff,
    )


def _bool(value: Any) -> str:
    return "true" if bool(value) else "false"


def _json_projects(projects: list[str]) -> str:
    return json.dumps(projects, separators=(",", ":"))


def _bounded_projects_output(
    projects: list[str], known: bool, max_output_chars: int
) -> tuple[str, bool]:
    rendered = _json_projects(projects)
    truncated = known and len(rendered) > max_output_chars
    if truncated or not known:
        rendered = "[]"
    return rendered, truncated


def _scope_output_values(
    prefix: str,
    section: dict[str, Any],
    *,
    max_output_chars: int,
) -> dict[str, str]:
    projects = list(section["affectedProjects"])
    known = bool(section["affectedProjectsKnown"])
    rendered_projects, truncated = _bounded_projects_output(
        projects, known, max_output_chars
    )
    validation = section["validation"]
    return {
        f"{prefix}_base": section["base"],
        f"{prefix}_mode": section["mode"],
        f"{prefix}_reason": section["reason"],
        f"{prefix}_status": section["status"],
        f"{prefix}_affected_projects": rendered_projects,
        f"{prefix}_affected_projects_known": _bool(known),
        f"{prefix}_affected_projects_truncated": _bool(truncated),
        f"{prefix}_affected_project_count": str(section["affectedProjectCount"]),
        f"{prefix}_validation_plan_status": validation["status"],
        f"{prefix}_validation_plan_reason": validation["reason"],
        f"{prefix}_validation_conservative": _bool(validation["conservative"]),
        f"{prefix}_validation_has_tasks": _bool(validation["hasTasks"]),
        f"{prefix}_validation_task_count": str(validation["taskCount"]),
        f"{prefix}_validation_targets": ",".join(section["targets"]),
        f"{prefix}_has_python_tasks": _bool(validation["hasPythonTasks"]),
        f"{prefix}_has_bicep_tasks": _bool(validation["hasBicepTasks"]),
        f"{prefix}_needs_python_backend": _bool(validation["needsPythonBackend"]),
        f"{prefix}_needs_python_coverage": _bool(validation["needsPythonCoverage"]),
        f"{prefix}_needs_python_lint": _bool(validation["needsPythonLint"]),
    }


def job_output_lines(
    plan: dict[str, Any],
    *,
    max_output_chars: int = MAX_JOB_OUTPUT_CHARS,
    plan_file: str = "",
) -> list[str]:
    incremental = plan["incremental"]
    cumulative = plan["cumulative"]
    web = incremental["e2e"]["web"]
    bff = incremental["e2e"]["bff"]
    inc_validation = incremental["validation"]
    cum_validation = cumulative["validation"]
    outputs = {
        "plan_schema_version": str(plan.get("schemaVersion", PLAN_SCHEMA_VERSION)),
        "plan_status": plan["planStatus"],
        "plan_file": plan_file,
        "event_name": plan["event"]["name"],
        "event_ref": plan["event"]["ref"],
        "e2e_policy": MAIN_CI_POLICY if plan["policy"]["mainCiE2eExcluded"] else "default",
        "head": plan["scope"]["head"],
    }
    outputs.update(
        _scope_output_values(
            "incremental",
            incremental,
            max_output_chars=max_output_chars,
        )
    )
    outputs.update(
        _scope_output_values(
            "cumulative",
            cumulative,
            max_output_chars=max_output_chars,
        )
    )
    for suite, section in (("web", web), ("bff", bff)):
        manifest = section.get("matrix", {})
        matrix = {"include": section.get("matrixInclude", [])}
        outputs[f"{suite}_e2e_project_count"] = str(
            manifest.get("expectedProjectCount", 0)
        )
        outputs[f"{suite}_e2e_matrix_status"] = str(manifest.get("status", ""))
        outputs[f"{suite}_e2e_matrix"] = json.dumps(matrix, separators=(",", ":"))
        outputs[f"{suite}_e2e_manifest"] = json.dumps(manifest, separators=(",", ":"))
    outputs.update(
        {
            "has_web_e2e": _bool(web["applicable"]),
            "web_e2e_status": web["status"],
            "web_e2e_reason": web["reason"],
            "web_e2e_task_count": str(web["taskCount"]),
            "has_bff_e2e": _bool(bff["applicable"]),
            "bff_e2e_status": bff["status"],
            "bff_e2e_reason": bff["reason"],
            "bff_e2e_task_count": str(bff["taskCount"]),
            # Aggregated toolchain flags conservatively cover both scopes.
            "has_python_tasks": _bool(
                inc_validation["hasPythonTasks"]
                or cum_validation["hasPythonTasks"]
            ),
            "has_bicep_tasks": _bool(
                inc_validation["hasBicepTasks"]
                or cum_validation["hasBicepTasks"]
            ),
            "needs_python_backend": _bool(
                inc_validation["needsPythonBackend"]
                or cum_validation["needsPythonBackend"]
            ),
            "needs_python_coverage": _bool(
                inc_validation["needsPythonCoverage"]
                or cum_validation["needsPythonCoverage"]
            ),
            "needs_python_lint": _bool(
                inc_validation["needsPythonLint"]
                or cum_validation["needsPythonLint"]
            ),
        }
    )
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
        "incremental_reason": args.incremental_reason,
        "cumulative_reason": args.cumulative_reason,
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
        incremental_targets=args.incremental_targets,
        cumulative_targets=args.cumulative_targets,
        timeout=args.timeout,
        root=root,
        resolved_scope=resolved_scope,
        engine=args.engine,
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
        help="Resolve scope and plan actual incremental/cumulative candidate validation/E2E applicability once",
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
    parser.add_argument("--incremental-reason", default="")
    parser.add_argument("--cumulative-reason", default="")
    parser.add_argument("--validation-mode", default="")
    parser.add_argument("--validation-reason", default="")
    parser.add_argument("--main-ref", default=scope.DEFAULT_MAIN_REF)
    parser.add_argument("--non-pr-reason", default=DEFAULT_NON_PR_REASON)
    parser.add_argument("--incremental-targets", default=INCREMENTAL_TARGETS)
    parser.add_argument("--cumulative-targets", default=CUMULATIVE_TARGETS)
    parser.add_argument(
        "--engine",
        choices=("evaluator", "nx-cli"),
        default="evaluator",
        help="Use the single-graph evaluator or the Nx CLI reference planner",
    )
    parser.add_argument("--plan-file", default="", help="Detailed JSON plan artifact path")
    parser.add_argument("--root", default="", help="Workspace root (default: cwd)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument(
        "--max-output-chars",
        type=int,
        default=MAX_JOB_OUTPUT_CHARS,
        help="Maximum affected_projects JSON length emitted inline per scope",
    )
    parser.set_defaults(func=_cmd_candidate_plan)
