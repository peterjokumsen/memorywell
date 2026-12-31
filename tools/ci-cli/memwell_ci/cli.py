"""Command-line entry point for the CI automation CLI."""

from __future__ import annotations

import argparse
import sys

from . import (
    affected_contracts,
    candidate_plan,
    coverage,
    distributed,
    e2e_benchmark,
    e2e_matrix,
    main_sonar,
    nightly_gate,
    parallel_benchmark,
    preflight,
    release,
    reports,
    scope,
    screenshot_publish,
    sonar,
    sonar_local,
    sonar_scanner,
    test_only,
    validation,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="memwell-ci", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    affected_contracts.configure_parser(subparsers)
    candidate_plan.configure_parser(subparsers)
    nightly_gate.configure_parser(subparsers)
    scope.configure_parser(subparsers)
    coverage.configure_parser(subparsers)
    sonar.configure_parser(subparsers)
    sonar_local.configure_parser(subparsers)
    sonar_scanner.configure_parser(subparsers)
    main_sonar.configure_parser(subparsers)
    test_only.configure_parser(subparsers)
    release.configure_parser(subparsers)
    validation.configure_parser(subparsers)
    preflight.configure_parser(subparsers)
    parallel_benchmark.configure_parser(subparsers)
    reports.configure_parser(subparsers)
    screenshot_publish.configure_parser(subparsers)
    distributed.configure_parser(subparsers)
    e2e_matrix.configure_parser(subparsers)
    e2e_benchmark.configure_parser(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args[:1] == ["sonar-local"]:
        return sonar_local.run_cli(raw_args[1:])
    parser = build_parser()
    args = parser.parse_args(raw_args)
    try:
        return int(args.func(args))
    except validation.ValidationError as error:
        print(f"::error::{error}", file=sys.stderr)
        return error.exit_code
    except (RuntimeError, OSError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
