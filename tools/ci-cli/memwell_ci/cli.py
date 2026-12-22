"""Command-line entry point for the CI automation CLI."""

from __future__ import annotations

import argparse
import sys

from . import release, remediation, scope, sonar


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="memwell-ci", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    scope.configure_parser(subparsers)
    sonar.configure_parser(subparsers)
    release.configure_parser(subparsers)
    remediation.configure_parser(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (remediation.RemediationError, sonar.SonarGateError, RuntimeError, OSError) as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
