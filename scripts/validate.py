#!/usr/bin/env python3
"""Validate MemoryWell Bicep templates and provisioned Azure resources.

Single entry point for the former validate-*.sh scripts. Targets:
  bicep      (default) compile every Bicep file in infra/
  resources  read-only probes of provisioned Azure resources

Usage:
  validate.py [target] [flags]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from ._bicep_validator import BicepValidator
    from ._resource_validator import ResourceValidator
except ImportError:
    from _bicep_validator import BicepValidator
    from _resource_validator import ResourceValidator


def validate_bicep(outdir: str = "build/bicep", skip_params: bool = False) -> int:
    return BicepValidator(outdir, skip_params).run()


def validate_resources() -> int:
    return ResourceValidator().run()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="validate.py")
    parser.add_argument("target", nargs="?", default="bicep", choices=["bicep", "resources"])
    parser.add_argument("--outdir", default="build/bicep")
    parser.add_argument("--skip-params", action="store_true")
    args = parser.parse_args(argv)
    if args.target == "bicep":
        return validate_bicep(args.outdir, args.skip_params)
    return validate_resources()


if __name__ == "__main__":
    sys.exit(main())
