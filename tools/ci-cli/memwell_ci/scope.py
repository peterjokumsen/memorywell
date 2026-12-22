"""Resolve git ranges for CI affected/target checks.

Emits the same key=value contract previously provided by
the previous shell resolver:
  mode=affected|full
  reason=<reason>
  base=<cumulative merge-base for affected mode>
  head=<resolved head commit>
  incremental_base=<immediate PR base merge-base or direct base>
  cumulative_base=<main merge-base or direct base>
"""

from __future__ import annotations

import subprocess
from typing import Callable


def _git(args: list[str]) -> tuple[int, str]:
    completed = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    )
    return completed.returncode, completed.stdout.strip()


def resolve_scope(
    event_name: str,
    base_sha: str,
    head_sha: str,
    main_ref: str = "origin/main",
    git: Callable[[list[str]], tuple[int, str]] = _git,
) -> list[str]:
    lines: list[str] = []

    def emit(key: str, value: str) -> None:
        lines.append(f"{key}={value}")

    def finish_full(reason: str, resolved_head: str) -> list[str]:
        emit("mode", "full")
        emit("reason", reason)
        emit("base", "")
        emit("head", resolved_head or head_sha)
        emit("incremental_base", "")
        emit("cumulative_base", "")
        return lines

    if base_sha == "0000000000000000000000000000000000000000":
        base_sha = ""
    resolved_head = ""
    if not head_sha:
        code, output = git(["rev-parse", "HEAD"])
        head_sha = output if code == 0 else ""
    if not head_sha:
        return finish_full("head-unavailable", resolved_head)
    code, output = git(["rev-parse", "--verify", f"{head_sha}^{{commit}}"])
    if code != 0 or not output:
        return finish_full("head-unavailable", resolved_head)
    resolved_head = output

    code, shallow = git(["rev-parse", "--is-shallow-repository"])
    if code != 0 or shallow == "true":
        return finish_full("shallow-history", resolved_head)
    if not base_sha:
        return finish_full("base-missing", resolved_head)
    code, resolved_base = git(["rev-parse", "--verify", f"{base_sha}^{{commit}}"])
    if code != 0 or not resolved_base:
        return finish_full("base-unavailable", resolved_head)
    code, base_merges_raw = git(["merge-base", "--all", resolved_base, resolved_head])
    base_merges = [line for line in base_merges_raw.splitlines() if line] if code == 0 else []
    if not base_merges:
        return finish_full("base-merge-base-failed", resolved_head)
    if len(base_merges) > 1:
        return finish_full("ambiguous-base-merge-base", resolved_head)
    merge_base = base_merges[0]
    if merge_base == resolved_head:
        return finish_full("head-not-ahead-of-base", resolved_head)

    if event_name != "pull_request":
        if merge_base != resolved_base:
            return finish_full("base-not-ancestor", resolved_head)
        emit("mode", "affected")
        emit("reason", "direct-base")
        emit("base", merge_base)
        emit("head", resolved_head)
        emit("incremental_base", merge_base)
        emit("cumulative_base", merge_base)
        return lines

    code, resolved_main = git(["rev-parse", "--verify", f"{main_ref}^{{commit}}"])
    if code != 0 or not resolved_main:
        return finish_full("main-unavailable", resolved_head)
    code, main_merges_raw = git(["merge-base", "--all", resolved_main, resolved_head])
    main_merges = [line for line in main_merges_raw.splitlines() if line] if code == 0 else []
    if not main_merges:
        return finish_full("main-merge-base-failed", resolved_head)
    if len(main_merges) > 1:
        return finish_full("ambiguous-main-merge-base", resolved_head)
    cumulative_base = main_merges[0]
    if cumulative_base == resolved_head:
        return finish_full("head-already-in-main", resolved_head)
    code, _ = git(["merge-base", "--is-ancestor", cumulative_base, merge_base])
    if code != 0:
        return finish_full("base-not-descended-from-main", resolved_head)
    code, _ = git(["merge-base", "--is-ancestor", merge_base, resolved_head])
    if code != 0:
        return finish_full("base-not-ancestor", resolved_head)

    emit("mode", "affected")
    emit("reason", "pr-cumulative")
    emit("base", cumulative_base)
    emit("head", resolved_head)
    emit("incremental_base", merge_base)
    emit("cumulative_base", cumulative_base)
    return lines


def configure_parser(subparsers: object) -> None:
    parser = subparsers.add_parser("resolve-scope", help="Resolve CI affected git scope")
    parser.add_argument("--event-name", required=True)
    parser.add_argument("--base-sha", default="")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--main-ref", default="origin/main")
    parser.set_defaults(func=_cmd_resolve_scope)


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
                getattr(args, "main_ref", "origin/main"),
            )
        )
    )
    return 0
