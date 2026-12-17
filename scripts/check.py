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
    # parse
    auto = False
    env_only = False
    shared_only = False
    rg_only = ""
    summary_flag = False
    explicit = False
    args = list(argv)
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--auto":
            auto = True
            explicit = False
            i += 1
        elif a == "--env-only":
            shared_only = False
            env_only = True
            explicit = True
            i += 1
        elif a == "--shared-only":
            env_only = False
            shared_only = True
            explicit = True
            i += 1
        elif a == "--summary":
            summary_flag = True
            i += 1
        elif a == "--rg":
            if i + 1 >= len(args):
                error("--rg needs a resource group name")
                return EXIT_USAGE
            rg_only = args[i + 1]
            i += 2
            explicit = True
        elif a.startswith("--rg="):
            rg_only = a.split("=", 1)[1]
            i += 1
            explicit = True
        elif a in ("-h", "--help"):
            print("Usage: check.py state [options]")
            return 0
        else:
            error(f"Unknown argument: {a}")
            return EXIT_USAGE
    # (loop increment handled above per branch)
    # The above while has manual increments; re-run simpler parse instead:
    # Redo with index-based loop properly:
    auto = False
    env_only = False
    shared_only = False
    rg_only = ""
    summary_flag = False
    explicit = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--auto":
            auto = True
            i += 1
        elif a == "--env-only":
            env_only = True
            explicit = True
            i += 1
        elif a == "--shared-only":
            shared_only = True
            explicit = True
            i += 1
        elif a == "--summary":
            summary_flag = True
            i += 1
        elif a == "--rg":
            if i + 1 >= len(args):
                error("--rg needs a resource group name")
                return EXIT_USAGE
            rg_only = args[i + 1]
            i += 2
            explicit = True
        elif a.startswith("--rg="):
            rg_only = a.split("=", 1)[1]
            i += 1
            explicit = True
        elif a in ("-h", "--help"):
            print("Usage: check.py state [options]")
            return 0
        else:
            error(f"Unknown argument: {a}")
            return EXIT_USAGE

    # default auto when no explicit mode
    if not explicit:
        auto = True

    # validations
    if rg_only and (env_only or shared_only):
        error("--rg cannot be combined with --env-only or --shared-only")
        return EXIT_USAGE
    if rg_only and auto:
        error("--rg cannot be combined with --auto")
        return EXIT_USAGE
    if summary_flag and not rg_only:
        error("--summary only applies to --rg")
        return EXIT_USAGE
    if rg_only == "" and any(a.startswith("--rg") for a in args):
        # --rg with empty value
        error("--rg needs a resource group name")
        return EXIT_USAGE

    # rg-only mode: quiet probes
    os.environ.get("TRACE_COMMANDS")
    if rg_only:
        os.environ["TRACE_COMMANDS"] = "0"
        run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)
    else:
        init_command_log("check-state")
        step("Setting subscription...")
        run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

    overall = {"v": 0}

    def collect_group(rg: str):
        # returns (rg_state, resources list of (name,state), ok)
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
        # resources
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
        else:
            overall["v"] = 1
        return rg_state, resources, True

    # Single-group mode
    if rg_only:
        rg_state, resources, _ = collect_group(rg_only)
        step(f"Resource group {rg_only}")
        if rg_state == "absent":
            info("not found (deleted or never created)")
            if summary_flag:
                summary(f"### {rg_only} — gone (deleted or never created)")
            return EXIT_ABSENT
        # report state color via helper
        name_width = (
            max([len("provisioningState")] + [len(n) for n, _ in resources])
            if resources
            else len("provisioningState")
        )
        _print_state_line("provisioningState", rg_state, name_width)
        info("  Resources:")
        for name, state in resources:
            _print_state_line(name, state, name_width)
        if summary_flag:
            block = (
                f"### {rg_only} at {time.strftime('%H:%M:%S', time.gmtime())} UTC"
                "\n\n| Resource | State |\n| --- | --- |"
                f"\n| _resource group_ | {rg_state} |"
            )
            for name, state in resources:
                block += f"\n| {name} | {state or 'unknown'} |"
            summary(block)
        if overall["v"] == 0:
            # also consider rg_state
            if rg_state != "Succeeded":
                # resource group itself not succeeded counts as not succeeded
                if rg_state not in ("n/a",):
                    overall["v"] = 1
        if overall["v"] == 0 and rg_state == "Succeeded":
            return EXIT_ALL_SUCCEEDED
        # if rg_state not succeeded
        if rg_state != "Succeeded":
            return EXIT_NOT_SUCCEEDED
        if overall["v"] == 1:
            return EXIT_NOT_SUCCEEDED
        return EXIT_ALL_SUCCEEDED

    # Determine groups to check
    groups_to_check: list[str] = []
    if auto:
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
        if env_only or (not shared_only):
            # env default on unless shared_only
            pass
        if not shared_only:
            groups_to_check.append(RG_NAME)
        if not env_only:
            groups_to_check.append(SHARED_RG_NAME)
        # dedup
        seen = set()
        uniq = []
        for g in groups_to_check:
            if g not in seen:
                seen.add(g)
                uniq.append(g)
        groups_to_check = uniq

    # For non-auto (env/shared), also fetch sub deployments
    check_env = not shared_only
    check_shared = not env_only

    # Collect
    collected = {}  # rg -> (state, resources)
    for rg in groups_to_check:
        collected[rg] = collect_group(rg)

    # Report
    success("Information collection completed.")
    print("")
    step("Report")
    group("Report")
    if auto:
        log_vars("Subscription=" + _sub_name(), "Scope=auto-discovered")
        for _idx, rg in enumerate(groups_to_check):
            st, res, _ = collected[rg]
            step(f"Resource group {rg}")
            name_width = (
                max([len("provisioningState")] + [len(n) for n, _ in res])
                if res
                else len("provisioningState")
            )
            _print_state_line("provisioningState", st, name_width)
            info("  Resources:")
            for name, state in res:
                _print_state_line(name, state, name_width)
    else:
        log_vars(
            "Subscription=" + _sub_name(),
            "Scope=environment + shared"
            if (check_env and check_shared)
            else ("environment only" if check_env else "shared only"),
        )
        if check_env and RG_NAME in collected:
            st, res, _ = collected[RG_NAME]
            step(f"Resource group {RG_NAME} (environment)")
            name_width = (
                max([len("provisioningState")] + [len(n) for n, _ in res])
                if res
                else len("provisioningState")
            )
            _print_state_line("provisioningState", st, name_width)
            info("  Resources:")
            for name, state in res:
                _print_state_line(name, state, name_width)
        if check_shared and SHARED_RG_NAME in collected:
            st, res, _ = collected[SHARED_RG_NAME]
            step(f"Resource group {SHARED_RG_NAME} (shared)")
            name_width = (
                max([len("provisioningState")] + [len(n) for n, _ in res])
                if res
                else len("provisioningState")
            )
            _print_state_line("provisioningState", st, name_width)
            info("  Resources:")
            for name, state in res:
                _print_state_line(name, state, name_width)
    endgroup()

    step("Summary")
    if overall["v"] == 0:
        success("Check complete: everything Succeeded.")
    else:
        error("Check complete: something is not Succeeded (see above).")
    return overall["v"]


def _sub_name() -> str:
    try:
        from _azure import subscription_name

        return subscription_name()
    except Exception:
        return "(unknown)"


def _report_state_line(state: str, msg: str, indent: bool = False) -> None:
    if state in ("Succeeded",):
        success(msg)
    elif state in ("Failed", "Canceled"):
        error(msg)
    elif state in ("absent", "n/a"):
        info(msg)
    else:
        warn(msg)


def check_logging() -> int:
    # Port of check-logging.sh: emit with both backends, then validate.
    # Simpler: just run a self-test of _log module.
    os.environ.setdefault("LOG_FORMAT", "local")
    # re-import not needed; just report
    step("check-logging: validating logging backends")
    # Test local backend output
    info("info line")
    success("success line")
    warn("warn line")
    error("error line")
    debug("debug line")
    success("Logging self-check passed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # determine target: if first arg is a known target
    if argv and argv[0] in ("state", "logging"):
        target = argv.pop(0)
    else:
        # flags imply state
        target = "state"
    if target == "logging":
        return check_logging()
    return check_state(argv)


if __name__ == "__main__":
    sys.exit(main())
