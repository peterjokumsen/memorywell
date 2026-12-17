#!/usr/bin/env python3
"""Tear down MemoryWell environment (and optionally shared) resource groups.

Single entry point for the former teardown.sh.

Usage:
  teardown.py [--purge-vault] [--shared]
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _azure import group_exists, vault_is_soft_deleted
from _common import RG_NAME, ROOT, SHARED_RG_NAME, SUBSCRIPTION_ID, VAULT_NAME
from _log import endgroup, error, group, info, init_command_log, log_vars, run, step, success, warn

OUTPUTS_FILE = ROOT / ".provision-outputs.json"


def _parse_args(argv: list[str]) -> tuple[bool, bool] | None:
    purge_vault = False
    delete_shared = False
    for a in argv:
        if a in ("-h", "--help"):
            print("Usage: teardown.py [--purge-vault] [--shared]")
            return None
        if a == "--purge-vault":
            purge_vault = True
        elif a == "--shared":
            delete_shared = True
        else:
            error(f"Unknown argument: {a}")
            print("Usage: teardown.py [--purge-vault] [--shared]", file=sys.stderr)
            return None
    return purge_vault, delete_shared


def _vault_is_live() -> bool:
    r = subprocess.run(
        ["az", "keyvault", "show", "--name", VAULT_NAME], capture_output=True, text=True
    )
    return r.returncode == 0


def _wait_for_soft_deleted(wait_minutes: int) -> bool:
    max_attempts = wait_minutes * 60 // 10
    step(f"Waiting for soft-deleted Key Vault {VAULT_NAME} (up to ~{wait_minutes} min)...")
    group(f"Waiting for {VAULT_NAME} to become soft-deleted")
    attempt = 1
    while not vault_is_soft_deleted():
        if attempt >= max_attempts:
            endgroup()
            error(f"Vault {VAULT_NAME} not soft-deleted in time; purge skipped.")
            return False
        warn(f"Attempt {attempt}/{max_attempts}: not soft-deleted yet, retrying in 10s...")
        time.sleep(10)
        attempt += 1
    endgroup()
    return True


def _purge_vault(env_rg_existed: bool, vault_was_live: bool) -> None:
    if env_rg_existed and vault_was_live:
        wait_minutes = int(os.environ.get("VAULT_PURGE_WAIT_MINUTES", "10"))
        if not _wait_for_soft_deleted(wait_minutes):
            return
        step(f"Purging soft-deleted Key Vault {VAULT_NAME}...")
        run("az", "keyvault", "purge", "--name", VAULT_NAME)
        success("Environment resource group deleted, vault purged.")
    elif vault_is_soft_deleted():
        step(f"Purging soft-deleted Key Vault {VAULT_NAME}...")
        run("az", "keyvault", "purge", "--name", VAULT_NAME)
        success(f"Key Vault {VAULT_NAME} purged.")
    else:
        success(f"Key Vault {VAULT_NAME} is neither live nor soft-deleted; nothing to purge.")


def _delete_shared() -> None:
    step(f"Deleting shared resource group {SHARED_RG_NAME}...")
    shared_exists = group_exists(SHARED_RG_NAME)
    if shared_exists == "true":
        run("az", "group", "delete", "--name", SHARED_RG_NAME, "--yes", "--no-wait")
    else:
        info(f"Shared resource group {SHARED_RG_NAME} not found; skipping delete.")
    success("Teardown complete (environment and shared resource groups deleting).")


def main(argv: list | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print("Usage: teardown.py [--purge-vault] [--shared]")
        return 0
    parsed = _parse_args(argv)
    if parsed is None:
        return 1
    purge_vault, delete_shared = parsed

    init_command_log("teardown")
    log_vars(
        "Subscription=" + SUBSCRIPTION_ID,
        "Resource group=" + RG_NAME,
        "KeyVault=" + VAULT_NAME,
        "PurgeVault=" + str(purge_vault),
        "DeleteShared=" + str(delete_shared),
    )
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)
    step("Groups in subscription:")
    run("az", "group", "list", "--query", "[].name", "-o", "tsv")

    step(f"Deleting resource group {RG_NAME}...")
    env_rg_exists = group_exists(RG_NAME)
    if env_rg_exists == "true":
        run("az", "group", "delete", "--name", RG_NAME, "--yes", "--no-wait")
    else:
        info(f"Resource group {RG_NAME} not found; skipping delete.")

    vault_was_live = False
    if purge_vault:
        if _vault_is_live():
            vault_was_live = True
            info(f"Key Vault {VAULT_NAME} live; waiting for soft-deleted.")
        else:
            info(f"Key Vault {VAULT_NAME} not live before delete.")

    if purge_vault:
        _purge_vault(env_rg_exists == "true", vault_was_live)

    if delete_shared:
        _delete_shared()
    else:
        info(f"Shared resource group {SHARED_RG_NAME} kept (pass --shared to delete it too).")

    return 0


if __name__ == "__main__":
    sys.exit(main())
