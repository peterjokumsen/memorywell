"""Decide whether a main push should run the full nightly E2E flow.

Scheduled and authorized manual runs always qualify. Main pushes are resolved
against the exact ``before`` -> ``after`` commit range and only qualify when
Nx selects the ``screenshot-report`` project as affected. Invalid ranges,
graph failures and malformed responses fail closed instead of silently
skipping the refresh.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

from . import graph_evaluator, scope
from .command_runner import nx_env
from .validation import sanitize_text

DEFAULT_TIMEOUT = 300
MAX_DETAIL_CHARS = 500
MAX_PROJECT_ITEMS = 50
TARGET_PROJECT = "screenshot-report"
GATE_QUERY_ID = "nightly-gate"
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
ZERO_SHA = "0" * 40
MAIN_REFS = {"main", "refs/heads/main"}

GitResolver = Callable[[list[str]], tuple[int, str]]
Evaluator = Callable[..., graph_evaluator.EvaluationResponse]


@dataclasses.dataclass(frozen=True)
class GateResult:
    eligible: bool
    reason: str
    event_name: str
    ref: str
    base: str = ""
    head: str = ""
    affected_projects: tuple[str, ...] = ()
    detail: str = ""
    failed: bool = False
    policy: str = ""

    def output_lines(self) -> list[str]:
        affected_projects, affected_truncated = _affected_output(self.affected_projects)
        values = {
            "eligible": _bool(self.eligible),
            "failed": _bool(self.failed),
            "reason": self.reason,
            "event_name": self.event_name,
            "ref": self.ref,
            "base": self.base,
            "head": self.head,
            "affected_project_count": str(len(self.affected_projects)),
            "affected_projects": affected_projects,
            "affected_projects_truncated": _bool(affected_truncated),
        }
        return [f"{key}={_single_line(value)}" for key, value in values.items()]

    def document(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "eligible": self.eligible,
            "failed": self.failed,
            "reason": self.reason,
            "eventName": self.event_name,
            "ref": self.ref,
            "base": self.base,
            "head": self.head,
            "affectedProjects": list(self.affected_projects),
            "detail": self.detail,
            "policy": self.policy,
        }

    def summary_markdown(self) -> str:
        lines = [
            "### Nightly E2E eligibility gate",
            "",
            f"- Event: `{self.event_name or 'unknown'}` · ref `{self.ref or 'unknown'}`",
        ]
        if self.event_name == "push":
            lines.append(f"- Exact range: `{self.base or 'missing'}` → `{self.head or 'missing'}`")
        if self.policy:
            lines.append(f"- Trigger policy: {self.policy}")
        lines.append(f"- Eligible: **{_bool(self.eligible)}**")
        lines.append(f"- Reason: `{self.reason}`")
        if self.affected_projects or self.reason in {
            "screenshot-report-affected",
            "screenshot-report-not-affected",
        }:
            lines.append(
                f"- Affected projects ({len(self.affected_projects)}): {_summary_projects(self.affected_projects)}"
            )
        if self.detail:
            lines.append(f"- Detail: {_single_line(self.detail)}")
        if self.failed:
            lines.append(
                "- Result: gate failed closed; heavy E2E jobs and Pages deployment did not start."
            )
        elif self.eligible:
            lines.append(
                "- Result: full Web/BFF E2E, screenshot capture/comparison and report publication will run."
            )
        else:
            lines.append(
                "- Result: verified unaffected main push; heavy E2E jobs and Pages deployment are skipped."
            )
        lines.append("")
        return "\n".join(lines)


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _single_line(value: str) -> str:
    return sanitize_text(str(value), MAX_DETAIL_CHARS).replace("\n", " ").replace("\r", " ")


def _affected_output(projects: tuple[str, ...]) -> tuple[str, bool]:
    selected: list[str] = []
    for project in projects[:MAX_PROJECT_ITEMS]:
        candidate = [*selected, project]
        if len(json.dumps(candidate)) > MAX_DETAIL_CHARS:
            break
        selected = candidate
    return _single_line(json.dumps(selected)), len(selected) < len(projects)


def _summary_projects(projects: tuple[str, ...]) -> str:
    if not projects:
        return "none"
    listed = ", ".join(f"`{project}`" for project in projects[:MAX_PROJECT_ITEMS])
    if len(projects) > MAX_PROJECT_ITEMS:
        listed += f", … (+{len(projects) - MAX_PROJECT_ITEMS} more)"
    return listed


def _failed(
    event_name: str,
    ref: str,
    base: str,
    reason: str,
    detail: str,
    *,
    head: str = "",
) -> GateResult:
    return GateResult(
        eligible=False,
        reason=reason,
        event_name=event_name,
        ref=ref,
        base=base,
        head=head,
        detail=_single_line(detail),
        failed=True,
    )


def _range_problem(base: str, head: str) -> str:
    if not base:
        return "Push event did not provide a before commit."
    if not head:
        return "Push event did not provide an after commit."
    if base == ZERO_SHA:
        return "Push before commit is the all-zero SHA; an exact comparison range is unavailable."
    if head == ZERO_SHA:
        return "Push after commit is the all-zero SHA; an exact comparison range is unavailable."
    if not SHA_RE.fullmatch(base):
        return "Push before commit is not a full 40-character commit SHA."
    if not SHA_RE.fullmatch(head):
        return "Push after commit is not a full 40-character commit SHA."
    return ""


def _parse_scope_lines(lines: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in lines:
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def _resolve_scope(
    base: str,
    head: str,
    git: GitResolver | None,
) -> dict[str, str]:
    lines = scope.resolve_scope("push", base, head, git=git) if git else scope.resolve_scope(
        "push", base, head
    )
    return _parse_scope_lines(lines)


def _scope_problem(values: dict[str, str], base: str, head: str) -> str:
    mode = values.get("mode", "")
    reason = values.get("reason", "")
    if mode != "affected" or reason != "direct-base":
        return (
            "Push scope did not resolve to a verified exact affected range "
            f"(mode={mode or 'missing'}, reason={reason or 'missing'})."
        )
    if values.get("base", "").lower() != base or values.get("head", "").lower() != head:
        return "Resolved push scope did not preserve the exact before-to-after commit range."
    return ""


def _parse_affected_projects(
    payload: Any,
) -> tuple[tuple[str, ...] | None, str, str]:
    if not isinstance(payload, dict):
        return None, "malformed-evaluator-response", "Evaluator response payload is not an object."
    operations = payload.get("operations")
    if not isinstance(operations, list):
        return None, "malformed-evaluator-response", "Evaluator response is missing operations."
    for operation in operations:
        if not isinstance(operation, dict) or operation.get("kind") != "queries":
            continue
        return _parse_query_operation(operation)
    return None, "malformed-evaluator-response", "Evaluator response has no queries operation."


def _parse_query_operation(
    operation: dict[str, Any],
) -> tuple[tuple[str, ...] | None, str, str]:
    results = operation.get("results")
    if not isinstance(results, list):
        return None, "malformed-evaluator-response", "Queries operation is missing results."
    matches = [
        result
        for result in results
        if isinstance(result, dict) and result.get("id") == GATE_QUERY_ID
    ]
    if len(matches) != 1:
        return (
            None,
            "malformed-evaluator-response",
            f"Expected one {GATE_QUERY_ID} query result, found {len(matches)}.",
        )
    result = matches[0]
    error = result.get("error")
    if isinstance(error, str) and error.strip():
        return (
            None,
            "graph-query-failed",
            f"Nx graph query failed: {sanitize_text(error, MAX_DETAIL_CHARS)}",
        )
    projects = result.get("projects")
    if not isinstance(projects, list) or not all(
        isinstance(project, str) and project.strip() for project in projects
    ):
        return (
            None,
            "malformed-evaluator-response",
            "Nx graph query projects must be a list of project names.",
        )
    return tuple(sorted(set(projects))), "", ""


def _evaluate_push_scope(
    *,
    event_name: str,
    ref: str,
    base: str,
    head: str,
    root: Path,
    timeout: int,
    evaluator: Evaluator | None,
    env: dict[str, str] | None,
) -> GateResult:
    evaluator_fn = evaluator or graph_evaluator.run_operations
    operations = [
        {
            "kind": "queries",
            "queries": [
                {
                    "id": GATE_QUERY_ID,
                    "mode": "affected",
                    "base": base,
                    "head": head,
                }
            ],
        }
    ]
    try:
        response = evaluator_fn(
            operations,
            root=root,
            timeout=timeout,
            env=env or nx_env(),
        )
    except Exception as error:  # pragma: no cover - defensive integration boundary
        return _failed(
            event_name,
            ref,
            base,
            "graph-evaluator-failed",
            f"Nx graph evaluator raised an error: {error}",
            head=head,
        )
    if not response.ok:
        return _failed(
            event_name,
            ref,
            base,
            "graph-evaluator-failed",
            response.error or "Nx graph evaluator failed without an error message.",
            head=head,
        )
    projects, reason, detail = _parse_affected_projects(response.payload)
    if projects is None:
        return _failed(event_name, ref, base, reason, detail, head=head)
    if TARGET_PROJECT in projects:
        return GateResult(
            eligible=True,
            reason="screenshot-report-affected",
            event_name=event_name,
            ref=ref,
            base=base,
            head=head,
            affected_projects=projects,
            policy="main push qualifies when Nx selects screenshot-report",
        )
    return GateResult(
        eligible=False,
        reason="screenshot-report-not-affected",
        event_name=event_name,
        ref=ref,
        base=base,
        head=head,
        affected_projects=projects,
        policy="main push qualifies when Nx selects screenshot-report",
    )


def evaluate_gate(
    event_name: str,
    ref: str,
    base_sha: str,
    head_sha: str,
    *,
    root: Path | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    git: GitResolver | None = None,
    evaluator: Evaluator | None = None,
    env: dict[str, str] | None = None,
) -> GateResult:
    event = (event_name or "").strip()
    normalized_ref = (ref or "").strip()
    supplied_head = (head_sha or "").strip().lower()
    if event == "schedule":
        return GateResult(
            eligible=True,
            reason="schedule-full",
            event_name=event,
            ref=normalized_ref,
            head=supplied_head,
            policy="scheduled full nightly execution (affected scope bypassed)",
        )
    if event == "workflow_dispatch":
        return GateResult(
            eligible=True,
            reason="workflow-dispatch-full",
            event_name=event,
            ref=normalized_ref,
            head=supplied_head,
            policy="authorized manual dispatch full nightly execution (affected scope bypassed)",
        )
    if event != "push":
        return _failed(
            event,
            normalized_ref,
            "",
            "unsupported-event",
            f"Event {event or 'missing'!r} is not handled by the nightly E2E gate.",
        )
    if normalized_ref not in MAIN_REFS:
        return _failed(
            event,
            normalized_ref,
            "",
            "non-main-push",
            f"Push ref {normalized_ref or 'missing'!r} is not main.",
        )
    base = (base_sha or "").strip().lower()
    problem = _range_problem(base, supplied_head)
    if problem:
        return _failed(event, normalized_ref, base, "invalid-range", problem, head=supplied_head)
    scope_values = _resolve_scope(base, supplied_head, git)
    problem = _scope_problem(scope_values, base, supplied_head)
    if problem:
        return _failed(
            event,
            normalized_ref,
            base,
            "invalid-range",
            problem,
            head=scope_values.get("head", supplied_head),
        )
    resolved_head = scope_values.get("head", supplied_head).lower()
    return _evaluate_push_scope(
        event_name=event,
        ref=normalized_ref,
        base=base,
        head=resolved_head,
        root=root or Path.cwd(),
        timeout=timeout,
        evaluator=evaluator,
        env=env,
    )


def write_output_lines(path: str, result: GateResult) -> None:
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as output:
        output.write("\n".join(result.output_lines()))
        output.write("\n")


def write_summary(path: str, result: GateResult) -> None:
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as summary:
        summary.write(result.summary_markdown())


def write_document(path: str, result: GateResult) -> None:
    if not path:
        return
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(f"{json.dumps(result.document(), indent=2)}\n", encoding="utf-8")


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser(
        "nightly-gate",
        help="Decide whether a nightly E2E run is eligible for the triggering event",
    )
    parser.add_argument("--event-name", required=True)
    parser.add_argument("--ref", default="")
    parser.add_argument("--base-sha", default="")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--github-output", default="")
    parser.add_argument("--summary-file", default="")
    parser.add_argument("--output", default="")
    parser.add_argument("--root", default="")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.set_defaults(func=_cmd_nightly_gate)


def _cmd_nightly_gate(args: object) -> int:
    result = evaluate_gate(
        getattr(args, "event_name"),
        getattr(args, "ref", ""),
        getattr(args, "base_sha", ""),
        getattr(args, "head_sha", ""),
        root=Path(getattr(args, "root", "") or ".")
        if getattr(args, "root", "")
        else None,
        timeout=int(getattr(args, "timeout", DEFAULT_TIMEOUT)),
    )
    write_output_lines(getattr(args, "github_output", ""), result)
    write_summary(getattr(args, "summary_file", ""), result)
    write_document(getattr(args, "output", ""), result)
    print(f"Nightly E2E gate: eligible={_bool(result.eligible)} reason={result.reason}")
    if result.detail:
        print(result.detail)
    if result.failed:
        print(
            f"::error::Nightly E2E gate failed closed: {result.reason}: {_single_line(result.detail)}",
            file=sys.stderr,
        )
        return 1
    return 0
