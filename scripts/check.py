#!/usr/bin/env python3
"""Check MemoryWell provisioning state and logging backends.

Single entry point for the former check-*.sh scripts. Targets:
  state     (default) resource provisioning state (check-state)
  logging   validate logging backends (check-logging)

Usage:
  check.py [target] [flags]
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
BASE_NAME = RG_NAME = SHARED_RG_NAME = SUBSCRIPTION_ID = ""
from _log import (  # noqa: E402
    _BOLD,
    _CYAN,
    _GREEN,
    _RED,
    _RESET,
    _YELLOW,
    debug,
    endgroup,
    error,
    group,
    info,
    init_command_log,
    log_vars,
    run,
    step,
    success,
    summary,
    warn,
)

# exit codes for state single-group mode
EXIT_ABSENT = 0
EXIT_NOT_SUCCEEDED = 1
EXIT_ALL_SUCCEEDED = 2
EXIT_USAGE = 64

CONST_PROVISIONING_STATE = "provisioningState"
CONST_RESOURCES_HEADER = "  Resources:"
CONST_RG_NEEDS_NAME = "--rg needs a resource group name"


def _state_color(state: str) -> str:
    if state == "Succeeded":
        return f"{_GREEN}{_BOLD}"
    if state in ("Failed", "Canceled"):
        return f"{_RED}{_BOLD}"
    if state in ("absent", "n/a"):
        return _CYAN
    return f"{_YELLOW}{_BOLD}"


def _status_token(state: str) -> str:
    if state in ("absent", "n/a"):
        return " " * 7
    color = _state_color(state)
    if state == "Succeeded":
        label = "OK:"
    elif state in ("Failed", "Canceled"):
        label = "ERROR:"
    else:
        label = "WARN:"
    return f"{color}{label:<6}{_RESET} "


def _print_state_line(name: str, state: str, name_width: int, state_width: int = 12) -> None:
    color = _state_color(state)
    colored_state = f"{color}{str(state):<{state_width}}{_RESET}"
    status = _status_token(state)
    info(f"  {name:<{name_width}}: {colored_state}  {status}")


def _name_width(resources) -> int:
    if resources:
        return max([len(CONST_PROVISIONING_STATE)] + [len(n) for n, _ in resources])
    return len(CONST_PROVISIONING_STATE)


@dataclass
class CheckStateOptions:
    auto: bool = False
    env_only: bool = False
    shared_only: bool = False
    rg_only: str = ""
    summary: bool = False
    explicit: bool = False


def _parse_check_state_args(argv: list[str]):
    opts = CheckStateOptions()
    args = list(argv)
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--auto":
            opts.auto = True
            i += 1
        elif a == "--env-only":
            opts.env_only = True
            opts.explicit = True
            i += 1
        elif a == "--shared-only":
            opts.shared_only = True
            opts.explicit = True
            i += 1
        elif a == "--summary":
            opts.summary = True
            i += 1
        elif a == "--rg":
            if i + 1 >= len(args):
                error(CONST_RG_NEEDS_NAME)
                return None, EXIT_USAGE
            opts.rg_only = args[i + 1]
            i += 2
            opts.explicit = True
        elif a.startswith("--rg="):
            opts.rg_only = a.split("=", 1)[1]
            i += 1
            opts.explicit = True
        elif a in ("-h", "--help"):
            print("Usage: check.py state [options]")
            return None, 0
        else:
            error(f"Unknown argument: {a}")
            return None, EXIT_USAGE
    if not opts.explicit:
        opts.auto = True
    rc = _validate_check_opts(opts, args)
    if rc is not None:
        return None, rc
    return opts, None


def _validate_check_opts(opts: CheckStateOptions, args: list[str]) -> int | None:
    if opts.rg_only and (opts.env_only or opts.shared_only):
        error("--rg cannot be combined with --env-only or --shared-only")
        return EXIT_USAGE
    if opts.rg_only and opts.auto:
        error("--rg cannot be combined with --auto")
        return EXIT_USAGE
    if opts.summary and not opts.rg_only:
        error("--summary only applies to --rg")
        return EXIT_USAGE
    if opts.rg_only == "" and any(a.startswith("--rg") for a in args):
        error(CONST_RG_NEEDS_NAME)
        return EXIT_USAGE
    return None


def _collect_group(rg: str, overall: dict) -> tuple:
    r = subprocess.run(
        [
            "az",
            "group",
            "show",
            "--name",
            rg,
            "--query",
            "properties.provisioningState",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        return "absent", [], True
    rg_state = (r.stdout or "").strip()
    r2 = subprocess.run(
        [
            "az",
            "resource",
            "list",
            "--resource-group",
            rg,
            "--query",
            "sort_by(@, &name)[].{n:name, i:id}",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    resources = []
    if r2.returncode == 0:
        _collect_resources(r2, resources, overall)
    else:
        overall["v"] = 1
    return rg_state, resources, True


def _collect_resources(r2, resources, overall) -> None:
    for line in (r2.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name, rid = parts[0], parts[1]
        if not name:
            continue
        r3 = subprocess.run(
            [
                "az",
                "resource",
                "show",
                "--ids",
                rid,
                "--query",
                "properties.provisioningState || provisioningState",
                "-o",
                "tsv",
            ],
            capture_output=True,
            text=True,
        )
        state = (r3.stdout or "").strip() or "n/a"
        if state in ("None", "null"):
            state = "n/a"
        resources.append((name, state))
        if state not in ("Succeeded", "n/a"):
            overall["v"] = 1


def _sub_name() -> str:
    try:
        from _azure import subscription_name

        return subscription_name()
    except Exception:
        return "(unknown)"


def _handle_single_group(opts: CheckStateOptions, overall: dict) -> int:
    rg_state, resources, _ = _collect_group(opts.rg_only, overall)
    step(f"Resource group {opts.rg_only}")
    if rg_state == "absent":
        info("not found (deleted or never created)")
        if opts.summary:
            summary(f"### {opts.rg_only} — gone (deleted or never created)")
        return EXIT_ABSENT
    nw = _name_width(resources)
    _print_state_line(CONST_PROVISIONING_STATE, rg_state, nw)
    info(CONST_RESOURCES_HEADER)
    for name, state in resources:
        _print_state_line(name, state, nw)
    if opts.summary:
        block = (
            f"### {opts.rg_only} at {time.strftime('%H:%M:%S', time.gmtime())} UTC"
            "\n\n| Resource | State |\n| --- | --- |"
            f"\n| _resource group_ | {rg_state} |"
        )
        for name, state in resources:
            block += f"\n| {name} | {state or 'unknown'} |"
        summary(block)
    if overall["v"] == 0 and rg_state != "Succeeded" and rg_state not in ("n/a",):
        overall["v"] = 1
    if overall["v"] == 0 and rg_state == "Succeeded":
        return EXIT_ALL_SUCCEEDED
    if rg_state != "Succeeded":
        return EXIT_NOT_SUCCEEDED
    if overall["v"] == 1:
        return EXIT_NOT_SUCCEEDED
    return EXIT_ALL_SUCCEEDED


def _render_report(opts: CheckStateOptions, groups_to_check, collected) -> None:
    check_env = not opts.shared_only
    check_shared = not opts.env_only
    success("Information collection completed.")
    print("")
    step("Report")
    group("Report")
    if opts.auto:
        _render_auto(groups_to_check, collected)
    else:
        _render_explicit(check_env, check_shared, collected)
    endgroup()


def _render_auto(groups_to_check, collected) -> None:
    log_vars("Subscription=" + _sub_name(), "Scope=auto-discovered")
    for rg in groups_to_check:
        st, res, _ = collected[rg]
        step(f"Resource group {rg}")
        nw = _name_width(res)
        _print_state_line(CONST_PROVISIONING_STATE, st, nw)
        info(CONST_RESOURCES_HEADER)
        for name, state in res:
            _print_state_line(name, state, nw)


def _render_explicit(check_env, check_shared, collected) -> None:
    if check_env and check_shared:
        scope = "environment + shared"
    elif check_env:
        scope = "environment only"
    else:
        scope = "shared only"
    log_vars("Subscription=" + _sub_name(), "Scope=" + scope)
    if check_env and RG_NAME in collected:
        st, res, _ = collected[RG_NAME]
        step(f"Resource group {RG_NAME} (environment)")
        nw = _name_width(res)
        _print_state_line(CONST_PROVISIONING_STATE, st, nw)
        info(CONST_RESOURCES_HEADER)
        for name, state in res:
            _print_state_line(name, state, nw)
    if check_shared and SHARED_RG_NAME in collected:
        st, res, _ = collected[SHARED_RG_NAME]
        step(f"Resource group {SHARED_RG_NAME} (shared)")
        nw = _name_width(res)
        _print_state_line(CONST_PROVISIONING_STATE, st, nw)
        info(CONST_RESOURCES_HEADER)
        for name, state in res:
            _print_state_line(name, state, nw)


def check_state(argv: list[str]) -> int:
    global BASE_NAME, RG_NAME, SHARED_RG_NAME, SUBSCRIPTION_ID
    try:
        import _common as _c

        BASE_NAME = _c.BASE_NAME
        RG_NAME = _c.RG_NAME
        SHARED_RG_NAME = _c.SHARED_RG_NAME
        SUBSCRIPTION_ID = _c.SUBSCRIPTION_ID
    except Exception:
        pass

    opts, rc = _parse_check_state_args(argv)
    if rc is not None:
        return rc
    assert opts is not None

    # rg-only mode: quiet probes
    if opts.rg_only:
        os.environ["TRACE_COMMANDS"] = "0"
        run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)
    else:
        init_command_log("check-state")
        step("Setting subscription...")
        run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

    overall = {"v": 0}

    if opts.rg_only:
        return _handle_single_group(opts, overall)

    # Determine groups to check
    groups_to_check: list[str] = []
    if opts.auto:
        r = subprocess.run(
            [
                "az",
                "group",
                "list",
                "--query",
                f"[?starts_with(name, 'rg-{BASE_NAME}-')].name",
                "-o",
                "tsv",
            ],
            capture_output=True,
            text=True,
        )
        groups_to_check = [g for g in (r.stdout or "").splitlines() if g.strip()]
        if not groups_to_check:
            info(f"No resource groups found matching rg-{BASE_NAME}-*")
            success("Check complete: nothing deployed yet.")
            return 0
        info(f"Found {len(groups_to_check)} group(s): {' '.join(groups_to_check)}")
    else:
        if not opts.shared_only:
            groups_to_check.append(RG_NAME)
        if not opts.env_only:
            groups_to_check.append(SHARED_RG_NAME)
        seen = set()
        uniq = []
        for g in groups_to_check:
            if g not in seen:
                seen.add(g)
                uniq.append(g)
        groups_to_check = uniq

    # Collect
    collected = {}
    for rg in groups_to_check:
        collected[rg] = _collect_group(rg, overall)

    _render_report(opts, groups_to_check, collected)

    step("Summary")
    if overall["v"] == 0:
        success("Check complete: everything Succeeded.")
    else:
        error("Check complete: something is not Succeeded (see above).")
    return overall["v"]


def check_logging() -> int:
    os.environ.setdefault("LOG_FORMAT", "local")
    step("check-logging: validating logging backends")
    info("info line")
    success("success line")
    warn("warn line")
    error("error line")
    debug("debug line")
    success("Logging self-check passed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("state", "logging"):
        target = argv.pop(0)
    else:
        target = "state"
    if target == "logging":
        return check_logging()
    return check_state(argv)


if __name__ == "__main__":
    sys.exit(main())
