"""Resolve git ranges for CI affected/target checks.

Emits the same key=value contract previously provided by the shell resolver:
  mode=affected|full
  reason=<reason>
  base=<cumulative merge-base for affected mode>
  head=<resolved head commit>
  incremental_base=<immediate PR base merge-base or direct base>
  cumulative_base=<main merge-base or direct base>
  incremental_reason=<scope reason for immediate base>
  cumulative_reason=<scope reason for cumulative main base>
"""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
from typing import Callable

from . import main_scope

DEFAULT_MAIN_REF = "origin/main"
ZERO_SHA = "0000000000000000000000000000000000000000"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MAIN_REFS = {"refs/heads/main", "main"}


@dataclasses.dataclass(frozen=True)
class ScopeOutcome:
    mode: str
    reason: str
    head: str
    base: str = ""
    incremental_base: str = ""
    cumulative_base: str = ""
    incremental_reason: str = ""
    cumulative_reason: str = ""


def _git(args: list[str]) -> tuple[int, str]:
    completed = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    )
    return completed.returncode, completed.stdout.strip()


def _full_outcome(reason: str, head: str) -> ScopeOutcome:
    return ScopeOutcome(
        mode="full",
        reason=reason,
        head=head,
        incremental_reason=reason,
        cumulative_reason=reason,
    )


def _outcome_lines(outcome: ScopeOutcome) -> list[str]:
    return [
        f"mode={outcome.mode}",
        f"reason={outcome.reason}",
        f"base={outcome.base}",
        f"head={outcome.head}",
        f"incremental_base={outcome.incremental_base}",
        f"cumulative_base={outcome.cumulative_base}",
        f"incremental_reason={outcome.incremental_reason}",
        f"cumulative_reason={outcome.cumulative_reason}",
    ]


def _resolve_head(
    git: Callable[[list[str]], tuple[int, str]], head_sha: str
) -> tuple[str, str]:
    if not head_sha:
        code, output = git(["rev-parse", "HEAD"])
        head_sha = output if code == 0 else ""
    if not head_sha:
        return "", "head-unavailable"
    code, output = git(["rev-parse", "--verify", f"{head_sha}^{{commit}}"])
    if code != 0 or not output:
        return "", "head-unavailable"
    code, shallow = git(["rev-parse", "--is-shallow-repository"])
    if code != 0 or shallow == "true":
        return output, "shallow-history"
    return output, ""


def _single_merge_base(
    git: Callable[[list[str]], tuple[int, str]],
    left: str,
    right: str,
    empty_reason: str,
    ambiguous_reason: str,
) -> tuple[str, str]:
    code, raw = git(["merge-base", "--all", left, right])
    bases = [line for line in raw.splitlines() if line] if code == 0 else []
    if not bases:
        return "", empty_reason
    if len(bases) > 1:
        return "", ambiguous_reason
    return bases[0], ""


def _resolve_base_and_merge(
    git: Callable[[list[str]], tuple[int, str]],
    base_sha: str,
    resolved_head: str,
) -> tuple[str, str, str]:
    if not base_sha:
        return "", "", "base-missing"
    code, resolved_base = git(["rev-parse", "--verify", f"{base_sha}^{{commit}}"])
    if code != 0 or not resolved_base:
        return "", "", "base-unavailable"
    merge_base, problem = _single_merge_base(
        git,
        resolved_base,
        resolved_head,
        "base-merge-base-failed",
        "ambiguous-base-merge-base",
    )
    if problem:
        return resolved_base, "", problem
    if merge_base == resolved_head:
        return resolved_base, merge_base, "head-not-ahead-of-base"
    return resolved_base, merge_base, ""


def _push_outcome(
    resolved_head: str, resolved_base: str, merge_base: str
) -> ScopeOutcome:
    if merge_base != resolved_base:
        return _full_outcome("base-not-ancestor", resolved_head)
    return ScopeOutcome(
        mode="affected",
        reason="direct-base",
        head=resolved_head,
        base=merge_base,
        incremental_base=merge_base,
        cumulative_base=merge_base,
        incremental_reason="direct-base",
        cumulative_reason="direct-base",
    )


def _main_push_outcome(
    git: Callable[[list[str]], tuple[int, str]],
    resolved_head: str,
    successful_main_heads: tuple[str, ...] | list[str],
) -> ScopeOutcome:
    candidates = [
        str(item).lower()
        for item in successful_main_heads
        if isinstance(item, str) and SHA_RE.fullmatch(str(item).lower())
    ]
    if not candidates:
        return _full_outcome("main-no-validated-ancestor", resolved_head)
    saw_unavailable = False
    saw_non_ancestor = False
    for candidate in candidates:
        code, resolved = git(
            ["rev-parse", "--verify", f"{candidate}^{{commit}}"]
        )
        if code != 0 or not resolved:
            saw_unavailable = True
            continue
        if resolved == resolved_head:
            return _full_outcome("main-head-already-validated", resolved_head)
        code, _ = git(["merge-base", "--is-ancestor", resolved, resolved_head])
        if code == 0:
            return ScopeOutcome(
                mode="affected",
                reason="main-validated-ancestor",
                head=resolved_head,
                base=resolved,
                incremental_base=resolved,
                cumulative_base=resolved,
                incremental_reason="main-validated-ancestor",
                cumulative_reason="main-validated-ancestor",
            )
        saw_non_ancestor = True
    if saw_non_ancestor:
        return _full_outcome("main-no-validated-ancestor", resolved_head)
    if saw_unavailable:
        return _full_outcome("main-validated-ancestor-unavailable", resolved_head)
    return _full_outcome("main-no-validated-ancestor", resolved_head)


def _pr_outcome(
    git: Callable[[list[str]], tuple[int, str]],
    main_ref: str,
    resolved_head: str,
    merge_base: str,
) -> ScopeOutcome:
    code, resolved_main = git(["rev-parse", "--verify", f"{main_ref}^{{commit}}"])
    if code != 0 or not resolved_main:
        return _full_outcome("main-unavailable", resolved_head)
    cumulative_base, problem = _single_merge_base(
        git,
        resolved_main,
        resolved_head,
        "main-merge-base-failed",
        "ambiguous-main-merge-base",
    )
    if problem:
        return _full_outcome(problem, resolved_head)
    if cumulative_base == resolved_head:
        return _full_outcome("head-already-in-main", resolved_head)
    code, _ = git(["merge-base", "--is-ancestor", cumulative_base, merge_base])
    if code != 0:
        return _full_outcome("base-not-descended-from-main", resolved_head)
    code, _ = git(["merge-base", "--is-ancestor", merge_base, resolved_head])
    if code != 0:
        return _full_outcome("base-not-ancestor", resolved_head)
    return ScopeOutcome(
        mode="affected",
        reason="pr-cumulative",
        head=resolved_head,
        base=cumulative_base,
        incremental_base=merge_base,
        cumulative_base=cumulative_base,
        incremental_reason="pr-incremental",
        cumulative_reason="pr-cumulative",
    )


def resolve_scope(
    event_name: str,
    base_sha: str,
    head_sha: str,
    main_ref: str = DEFAULT_MAIN_REF,
    git: Callable[[list[str]], tuple[int, str]] = _git,
    *,
    ref: str = "",
    successful_main_heads: tuple[str, ...] | list[str] | None = None,
    main_evidence_reason: str = "",
) -> list[str]:
    base_sha = "" if base_sha == ZERO_SHA else base_sha
    resolved_head, problem = _resolve_head(git, head_sha)
    if problem:
        fallback_head = resolved_head or head_sha
        return _outcome_lines(_full_outcome(problem, fallback_head))
    if event_name == "push" and ref in MAIN_REFS:
        if main_evidence_reason:
            return _outcome_lines(
                _full_outcome(main_evidence_reason, resolved_head)
            )
        if successful_main_heads is None:
            return _outcome_lines(
                _full_outcome("main-validation-evidence-unavailable", resolved_head)
            )
        return _outcome_lines(
            _main_push_outcome(git, resolved_head, successful_main_heads)
        )
    resolved_base, merge_base, problem = _resolve_base_and_merge(
        git, base_sha, resolved_head
    )
    if problem:
        return _outcome_lines(_full_outcome(problem, resolved_head))
    if event_name == "pull_request":
        outcome = _pr_outcome(git, main_ref, resolved_head, merge_base)
    else:
        outcome = _push_outcome(resolved_head, resolved_base, merge_base)
    return _outcome_lines(outcome)


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser("resolve-scope", help="Resolve CI affected git scope")
    parser.add_argument("--event-name", required=True)
    parser.add_argument("--base-sha", default="")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--main-ref", default=DEFAULT_MAIN_REF)
    parser.add_argument("--ref", default="")
    parser.add_argument("--repo", default="")
    parser.add_argument("--token", default="")
    parser.add_argument("--workflow-file", default=main_scope.DEFAULT_WORKFLOW_FILE)
    parser.add_argument("--api-url", default=main_scope.DEFAULT_API_URL)
    parser.add_argument("--api-timeout", type=int, default=main_scope.DEFAULT_TIMEOUT)
    parser.set_defaults(func=_cmd_resolve_scope)


def _main_push_evidence(
    args: object,
) -> tuple[tuple[str, ...] | None, str]:
    repo = str(getattr(args, "repo", "") or os.environ.get("GITHUB_REPOSITORY", ""))
    if not repo:
        return None, "main-validation-evidence-unavailable"
    token = str(getattr(args, "token", "") or os.environ.get("GITHUB_TOKEN", ""))
    heads, reason = main_scope.load_successful_main_heads(
        repo,
        token,
        workflow_file=str(
            getattr(args, "workflow_file", "") or main_scope.DEFAULT_WORKFLOW_FILE
        ),
        api_url=str(getattr(args, "api_url", "") or main_scope.DEFAULT_API_URL),
        timeout=int(getattr(args, "api_timeout", main_scope.DEFAULT_TIMEOUT) or main_scope.DEFAULT_TIMEOUT),
    )
    return heads, reason


def _cmd_resolve_scope(args: object) -> int:
    event_name = getattr(args, "event_name")
    if not event_name:
        print("--event-name is required", flush=True)
        return 2
    ref = str(getattr(args, "ref", "") or os.environ.get("GITHUB_REF", ""))
    successful_main_heads: tuple[str, ...] | None = None
    main_evidence_reason = ""
    if event_name == "push" and ref in MAIN_REFS:
        successful_main_heads, main_evidence_reason = _main_push_evidence(args)
    print(
        "\n".join(
            resolve_scope(
                event_name,
                getattr(args, "base_sha", ""),
                getattr(args, "head_sha", ""),
                getattr(args, "main_ref", DEFAULT_MAIN_REF),
                ref=ref,
                successful_main_heads=successful_main_heads,
                main_evidence_reason=main_evidence_reason,
            )
        )
    )
    return 0
