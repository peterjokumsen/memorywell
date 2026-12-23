"""Resolve git ranges for CI affected/target checks.

Emits the same key=value contract previously provided by the shell resolver:
  mode=affected|full
  reason=<reason>
  base=<cumulative merge-base for affected mode>
  head=<resolved head commit>
  incremental_base=<immediate PR base merge-base or direct base>
  cumulative_base=<main merge-base or direct base>
"""

from __future__ import annotations

import dataclasses
import subprocess
from typing import Callable

DEFAULT_MAIN_REF = "origin/main"
ZERO_SHA = "0000000000000000000000000000000000000000"
IMAGE_INPUT_PATHS = (
    ".github/docker/workspace/",
    ".github/actions/build-workspace-image/",
)
IMAGE_INPUT_FILES = (
    ".github/workflows/workspace-image.yml",
    ".github/workflows/workspace-image-validate.yml",
    ".github/workflows/ci.yml",
)


@dataclasses.dataclass(frozen=True)
class ScopeOutcome:
    mode: str
    reason: str
    head: str
    base: str = ""
    incremental_base: str = ""
    cumulative_base: str = ""


@dataclasses.dataclass(frozen=True)
class ImageScopeOutcome:
    mode: str
    reason: str
    scope_mode: str
    base: str
    head: str
    matched: tuple[str, ...] = ()


def _git(args: list[str]) -> tuple[int, str]:
    completed = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    )
    return completed.returncode, completed.stdout.strip()


def _full_outcome(reason: str, head: str) -> ScopeOutcome:
    return ScopeOutcome(mode="full", reason=reason, head=head)


def _outcome_lines(outcome: ScopeOutcome) -> list[str]:
    return [
        f"mode={outcome.mode}",
        f"reason={outcome.reason}",
        f"base={outcome.base}",
        f"head={outcome.head}",
        f"incremental_base={outcome.incremental_base}",
        f"cumulative_base={outcome.cumulative_base}",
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
    )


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
    )


def resolve_scope(
    event_name: str,
    base_sha: str,
    head_sha: str,
    main_ref: str = DEFAULT_MAIN_REF,
    git: Callable[[list[str]], tuple[int, str]] = _git,
) -> list[str]:
    base_sha = "" if base_sha == ZERO_SHA else base_sha
    resolved_head, problem = _resolve_head(git, head_sha)
    if problem:
        fallback_head = resolved_head or head_sha
        return _outcome_lines(_full_outcome(problem, fallback_head))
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


def matches_image_input(path: str) -> bool:
    normalized = path.strip().replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    if not normalized:
        return False
    if normalized in IMAGE_INPUT_FILES:
        return True
    return any(normalized.startswith(prefix) for prefix in IMAGE_INPUT_PATHS)


def resolve_image_scope(
    scope_mode: str,
    base: str,
    head: str,
    git: Callable[[list[str]], tuple[int, str]] = _git,
) -> ImageScopeOutcome:
    if scope_mode == "full":
        return ImageScopeOutcome(
            mode="build",
            reason="full-scope",
            scope_mode=scope_mode,
            base=base,
            head=head,
        )
    if scope_mode != "affected":
        return ImageScopeOutcome(
            mode="build",
            reason="unknown-scope",
            scope_mode=scope_mode,
            base=base,
            head=head,
        )
    if not base or not head:
        return ImageScopeOutcome(
            mode="build",
            reason="range-unavailable",
            scope_mode=scope_mode,
            base=base,
            head=head,
        )
    code, output = git(["diff", "--name-only", base, head])
    if code != 0:
        return ImageScopeOutcome(
            mode="build",
            reason="diff-failed",
            scope_mode=scope_mode,
            base=base,
            head=head,
        )
    changed = [line.strip() for line in output.splitlines() if line.strip()]
    if not changed:
        return ImageScopeOutcome(
            mode="skip",
            reason="unchanged",
            scope_mode=scope_mode,
            base=base,
            head=head,
        )
    matched = tuple(sorted(path for path in changed if matches_image_input(path)))
    if not matched:
        return ImageScopeOutcome(
            mode="skip",
            reason="unrelated-changes",
            scope_mode=scope_mode,
            base=base,
            head=head,
        )
    return ImageScopeOutcome(
        mode="build",
        reason="matched-inputs",
        scope_mode=scope_mode,
        base=base,
        head=head,
        matched=matched,
    )


def _image_scope_lines(outcome: ImageScopeOutcome) -> list[str]:
    return [
        f"mode={outcome.mode}",
        f"reason={outcome.reason}",
        f"scope_mode={outcome.scope_mode}",
        f"base={outcome.base}",
        f"head={outcome.head}",
        f"matched={','.join(outcome.matched)}",
    ]


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser("resolve-scope", help="Resolve CI affected git scope")
    parser.add_argument("--event-name", required=True)
    parser.add_argument("--base-sha", default="")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--main-ref", default=DEFAULT_MAIN_REF)
    parser.set_defaults(func=_cmd_resolve_scope)

    image = subparsers.add_parser(
        "image-scope",
        help="Decide whether the workspace image candidate must be built",
    )
    image.add_argument("--scope-mode", default="")
    image.add_argument("--scope-base", default="")
    image.add_argument("--scope-head", default="")
    image.set_defaults(func=_cmd_image_scope)


def _cmd_resolve_scope(args: object) -> int:
    event_name = getattr(args, "event_name")
    if not event_name:
        print("--event-name is required", flush=True)
        return 2
    print(
        "\n".join(
            resolve_scope(
                event_name,
                getattr(args, "base_sha", ""),
                getattr(args, "head_sha", ""),
                getattr(args, "main_ref", DEFAULT_MAIN_REF),
            )
        )
    )
    return 0


def _cmd_image_scope(args: object) -> int:
    outcome = resolve_image_scope(
        getattr(args, "scope_mode", ""),
        getattr(args, "scope_base", ""),
        getattr(args, "scope_head", ""),
    )
    print("\n".join(_image_scope_lines(outcome)))
    return 0
