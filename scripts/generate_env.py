#!/usr/bin/env python3
"""Generate .env from .env.example, filling secrets.

Single entry point for the former generate-env.sh.

Usage:
  generate_env.py [--base-name NAME] [--environment dev|test|prod] [--location REGION] [--force]
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import string
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _log import error, info, step, success, warn

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / ".env.example"
TARGET = ROOT / ".env"

REQUIRED_KEYS = (
    "BASE_NAME",
    "ENVIRONMENT",
    "LOCATION",
    "SUBSCRIPTION_ID",
    "POSTGRES_ADMIN_PASSWORD",
    "DEVELOPER_OBJECT_ID",
)


def example_value(key: str) -> str:
    for line in EXAMPLE.read_text().splitlines():
        if line.startswith(key + "="):
            return line[len(key) + 1 :]
    return ""


def _validate_example() -> bool:
    lines = EXAMPLE.read_text().splitlines()
    for key in REQUIRED_KEYS:
        if not any(line.startswith(key + "=") for line in lines):
            error(f"{EXAMPLE} is missing {key}=; update the template first.")
            return False
    return True


def _resolve_subscription() -> str | None:
    step("Resolving subscription...")
    r = subprocess.run(
        ["az", "account", "show", "--query", "id", "-o", "tsv"], capture_output=True, text=True
    )
    subscription_id = (r.stdout or "").strip()
    if r.returncode != 0 or not subscription_id:
        error("Could not read the current subscription. Run 'az login' first.")
        return None
    success(f"  Subscription: {subscription_id}")
    return subscription_id


def _resolve_developer_oid() -> str:
    step("Resolving signed-in user for Cosmos data-plane access...")
    r = subprocess.run(
        ["az", "ad", "signed-in-user", "show", "--query", "id", "-o", "tsv"],
        capture_output=True,
        text=True,
    )
    developer_oid = (r.stdout or "").strip() if r.returncode == 0 else ""
    if developer_oid:
        success(f"  Cosmos principal: {developer_oid}")
    else:
        developer_oid = ""
        warn("  No signed-in user (service principal?); DEVELOPER_OBJECT_ID left empty.")
    return developer_oid


def _generate_password() -> str:
    step("Generating Postgres admin password...")
    password = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32))
    if len(password) != 32:
        error("Password generation failed (expected 32 characters).")
        return ""
    success("  Generated 32-character password (not shown).")
    return password


def _build_lines(
    base_name, environment, location, subscription_id, password, developer_oid
) -> list[str]:
    lines_out = []
    for line in EXAMPLE.read_text().splitlines():
        if line.startswith("BASE_NAME="):
            lines_out.append(f"BASE_NAME={base_name}")
        elif line.startswith("ENVIRONMENT="):
            lines_out.append(f"ENVIRONMENT={environment}")
        elif line.startswith("LOCATION="):
            lines_out.append(f"LOCATION={location}")
        elif line.startswith("SUBSCRIPTION_ID="):
            lines_out.append(f"SUBSCRIPTION_ID={subscription_id}")
        elif line.startswith("POSTGRES_ADMIN_PASSWORD="):
            lines_out.append(f"POSTGRES_ADMIN_PASSWORD={password}")
        elif line.startswith("DEVELOPER_OBJECT_ID="):
            lines_out.append(f"DEVELOPER_OBJECT_ID={developer_oid}")
        else:
            lines_out.append(line)
    return lines_out


def _backup_existing() -> None:
    if not TARGET.exists():
        return
    backup = TARGET.with_name(TARGET.name + ".bak." + datetime.now(UTC).strftime("%Y%m%d-%H%M%S"))
    backup.write_bytes(TARGET.read_bytes())
    os.chmod(backup, 0o600)
    warn(f"  Backed up existing .env to {backup.relative_to(ROOT)}")


def main(argv: list | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="generate_env.py")
    parser.add_argument("--base-name", default=None)
    parser.add_argument("--environment", default=None)
    parser.add_argument("--location", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    if not EXAMPLE.is_file():
        error(f"Missing {EXAMPLE}")
        return 1
    if not _validate_example():
        return 1
    if TARGET.exists() and not args.force:
        error(f"{TARGET} already exists. Re-run with --force to replace it.")
        return 1

    base_name = args.base_name if args.base_name is not None else example_value("BASE_NAME")
    environment = args.environment if args.environment is not None else example_value("ENVIRONMENT")
    location = args.location if args.location is not None else example_value("LOCATION")

    if not base_name:
        error("--base-name is required (no default in .env.example)")
        return 1
    if not re.match(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$", base_name):
        error(f"Invalid --base-name '{base_name}' (lowercase letters, digits and '-' only)")
        return 1
    if environment not in ("dev", "test", "prod"):
        error(f"Invalid --environment '{environment}' (expected dev, test or prod)")
        return 1
    if not location:
        error("--location is required (no default in .env.example)")
        return 1

    if subprocess.run(["which", "az"], capture_output=True).returncode != 0:
        error("az CLI not found. Install it and run 'az login' first.")
        return 1

    subscription_id = _resolve_subscription()
    if subscription_id is None:
        return 1
    password = _generate_password()
    if not password:
        return 1
    developer_oid = _resolve_developer_oid()

    step(f"Writing {TARGET.relative_to(ROOT)}...")
    _backup_existing()

    lines_out = _build_lines(
        base_name, environment, location, subscription_id, password, developer_oid
    )

    tmp = ROOT / f".env.{os.getpid()}"
    tmp.write_text("\n".join(lines_out) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(TARGET)

    success(f"Created {TARGET.relative_to(ROOT)} (mode 600).")
    info(f"  BASE_NAME={base_name}")
    info(f"  ENVIRONMENT={environment}")
    info(f"  LOCATION={location}")
    info(f"  SUBSCRIPTION_ID={subscription_id}")
    info("  POSTGRES_ADMIN_PASSWORD=<generated>")
    info(f"  DEVELOPER_OBJECT_ID={developer_oid or '<empty>'}")
    info("Next: ./scripts/provision (or provision.py)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
