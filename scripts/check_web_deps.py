#!/usr/bin/env python3
"""Guard against broken symlinks under apps/ before web builds.

Native Federation uses Sheriff to scan directories under ``apps/`` for barrel
files during Angular builds. When that scan encounters a broken symlink (for
example a stale legacy app's ``node_modules``), the build aborts with a cryptic
``FsPath: ... does not exist`` error. This preflight fails before Angular starts
with actionable guidance and leaves the workspace untouched so real dependency
issues remain visible.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_APPS_DIR = ROOT / "apps"


def find_broken_symlinks(apps_dir: Path) -> list[Path]:
    """Return broken symlinks under *apps_dir* in sorted order."""
    broken: list[Path] = []
    if not apps_dir.exists():
        return broken

    for current_dir, dirnames, filenames in os.walk(apps_dir, followlinks=False):
        dirnames.sort()
        for name in sorted((*dirnames, *filenames)):
            path = Path(current_dir) / name
            if path.is_symlink() and not path.exists():
                broken.append(path)
    return broken


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apps-dir",
        type=Path,
        default=DEFAULT_APPS_DIR,
        help="Directory to scan (defaults to the repository apps/ directory).",
    )
    args = parser.parse_args(argv)

    broken = find_broken_symlinks(args.apps_dir)
    if not broken:
        return 0

    print("Broken symlink(s) detected under apps/:", file=sys.stderr)
    for path in broken:
        try:
            target = os.readlink(path)
        except OSError:
            target = "<unreadable>"
        print(f"  - {_display_path(path)} -> {target}", file=sys.stderr)

    print(
        "\nNative Federation (Sheriff) scans apps/ during Angular builds and fails on "
        "broken symlinks.\n"
        "If these belong to stale legacy app directories (apps/web or apps/web-angular),\n"
        "move any files you still need (for example .env) out and remove the stale directory.\n"
        "Otherwise run `pnpm install` to refresh workspace links.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
