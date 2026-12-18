#!/usr/bin/env python3
"""Report Azure cost (month-to-date) for the MemoryWell subscription.

Usage:
  cost.py [--days N]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _azure import run_capture
from _common import SUBSCRIPTION_ID
from _log import error, info, init_command_log, run, success


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="cost.py")
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)

    init_command_log("cost")
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

    info("Querying month-to-date cost...")
    r = run_capture(
        "az",
        "consumption",
        "usage",
        "list",
        "--start-date",
        _start_date(args.days),
        "--end-date",
        _today(),
        "-o",
        "json",
        report_failure=False,
    )
    if r.returncode != 0:
        error("Cost query failed (requires Cost Management Reader).")
        return 1

    try:
        data = json.loads(r.stdout or "[]")
    except json.JSONDecodeError:
        error("Could not parse cost response.")
        return 1

    total = 0.0
    for item in data if isinstance(data, list) else []:
        try:
            total += float(item.get("pretaxCost", 0) or 0)
        except (TypeError, ValueError):
            pass

    success(f"Month-to-date cost (last {args.days} days): ${total:.2f}")
    info("Expected idle cost with no environment deployed: $0 (ACR removed/teardownable).")
    return 0


def _today() -> str:
    from datetime import date

    return date.today().isoformat()


def _start_date(days: int) -> str:
    from datetime import date, timedelta

    return (date.today() - timedelta(days=days)).isoformat()


if __name__ == "__main__":
    sys.exit(main())
