"""Command-line interface and interactive menu for provisioning."""

from __future__ import annotations

import argparse
import os
import sys

from _common import ROOT
from _log import set_dry_run, warn

from . import azure_helpers, state
from .orchestrate import (
    ENV_SUBSTEPS,
    normalize_only,
    provision_all,
    provision_env,
)
from .steps.shared import provision_shared


def _interactive_menu() -> list[str]:
    try:
        import questionary
    except ImportError:
        warn("questionary missing; defaulting to 'all'.")
        return ["all"]

    target = questionary.select(
        "What would you like to provision?",
        choices=[
            questionary.Choice("all — shared + environment (default)", value="all"),
            questionary.Choice("shared — shared resource group + ACR", value="shared"),
            questionary.Choice("env — environment resource group", value="env"),
        ],
    ).ask()
    if target is None:
        sys.exit(0)

    # If env, allow multi-select substeps.
    extra: list[str] = []
    if target == "env":
        sub = questionary.checkbox(
            "Which env sub-steps? (empty = all)",
            choices=[questionary.Choice(s, value=s) for s in ENV_SUBSTEPS],
        ).ask()
        if sub:
            extra = ["--only", ",".join(sub)]

    # Build the equivalent command string.
    cmd = ["provision.py", target, *extra]
    print("Equivalent command:", " ".join(cmd))

    return [target, *extra]


def _only_arg(value: str) -> str:
    """Validate a comma-separated --only value but keep it a string."""
    try:
        normalize_only(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="provision.py", description="Provision MemoryWell Azure resources."
    )
    p.add_argument(
        "target",
        nargs="?",
        default=None,
        choices=["all", "shared", "env"],
        help="Target to provision (default: all when non-interactive).",
    )
    p.add_argument("--action", default="create", choices=["create", "what-if"])
    p.add_argument("--bicep-only", action="store_true")
    p.add_argument(
        "--deployment-mode", default="all", choices=["all", "container-apps", "databases"]
    )
    p.add_argument(
        "--only",
        default=None,
        type=_only_arg,
        metavar="SUBSTEP[,SUBSTEP...]",
        help=("Only run these env sub-steps (comma-separated): " + ", ".join(ENV_SUBSTEPS) + "."),
    )
    p.add_argument(
        "--ignore-cache",
        "--no-cache",
        "--skip-cache",
        "--force",
        dest="ignore_cache",
        action="store_true",
        help="Ignore cached successful provision results and re-run.",
    )
    p.add_argument(
        "--skip-verify",
        dest="skip_verify",
        action="store_true",
        help="Skip post-deploy smoke validation.",
    )
    p.add_argument(
        "--skip-preflight",
        dest="skip_preflight",
        action="store_true",
        help="Skip prerequisite checks.",
    )
    p.add_argument(
        "-y",
        "--yes",
        "--non-interactive",
        "--ci",
        dest="yes",
        action="store_true",
        help="Non-interactive mode: skip destructive-change confirmations.",
    )
    p.add_argument(
        "--clear-cache",
        action="store_true",
        help="Delete provision (and publish) cache files before running.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Mock shell commands (sleep instead of running) for testing progress UI.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Interactive only when zero args and TTY.
    if not argv and sys.stdin.isatty():
        argv = _interactive_menu()

    # If still no target, default to all (non-TTY).
    if not argv:
        argv = ["all"]

    parser = build_parser()
    args = parser.parse_args(argv)

    if getattr(args, "dry_run", False):
        set_dry_run(True)
        os.environ["DRY_RUN"] = "1"

    if getattr(args, "clear_cache", False):
        for _cf in (state.PROVISION_CACHE_FILE, ROOT / ".publish-cache.json"):
            try:
                _cf.unlink(missing_ok=True)
            except OSError:
                pass

    skip_verify = getattr(args, "skip_verify", False)
    ctx = state.RunContext(
        yes=getattr(args, "yes", False),
        dry_run=getattr(args, "dry_run", False),
        ignore_cache=getattr(args, "ignore_cache", False),
    )

    # Preflight checks before mutating resources (unless skipped or under test).
    if not getattr(args, "skip_preflight", False) and not os.environ.get("PYTEST_CURRENT_TEST"):
        rc = azure_helpers.preflight(args.target or "all")
        if rc != 0:
            return rc

    if args.target == "shared":
        return provision_shared(
            args.action,
            args.bicep_only,
            ignore_cache=args.ignore_cache,
            skip_verify=skip_verify,
            ctx=ctx,
        )
    if args.target == "env":
        return provision_env(
            args.action,
            args.bicep_only,
            args.deployment_mode,
            args.only,
            ignore_cache=args.ignore_cache,
            skip_verify=skip_verify,
            ctx=ctx,
        )
    # all
    return provision_all(
        args.action,
        args.bicep_only,
        args.deployment_mode,
        ignore_cache=args.ignore_cache,
        skip_verify=skip_verify,
        ctx=ctx,
    )
