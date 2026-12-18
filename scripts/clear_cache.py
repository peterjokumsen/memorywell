"""Clear MemoryWell provision/publish caches.

Usage:
    python clear_cache.py            # clear both caches
    python clear_cache.py provision  # clear only provision cache
    python clear_cache.py publish    # clear only publish cache
    python clear_cache.py all        # clear both (default)
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from _common import BASE_NAME, CACHE_DIR, ENVIRONMENT, ROOT
except ImportError:  # pragma: no cover
    from pathlib import Path as _P

    ROOT = _P(__file__).resolve().parent.parent
    CACHE_DIR = ROOT / "logs"
    BASE_NAME = "memwell"
    ENVIRONMENT = "dev"

try:
    import os as _os

    PROVISION_CACHE = Path(
        _os.environ.get(
            "PROVISION_CACHE_FILE",
            str(CACHE_DIR / f"memorywell-{BASE_NAME}-{ENVIRONMENT}-provision-cache.json"),
        )
    )
except Exception:  # pragma: no cover
    PROVISION_CACHE = ROOT / ".provision-cache.json"
PUBLISH_CACHE = ROOT / ".publish-cache.json"


def clear(which: str = "all") -> int:
    targets = []
    if which in ("all", "provision"):
        targets.append(PROVISION_CACHE)
    if which in ("all", "publish"):
        targets.append(PUBLISH_CACHE)
    removed = 0
    for p in targets:
        if p.is_file():
            p.unlink()
            removed += 1
            print(f"Removed {p}")
        else:
            print(f"Not found: {p}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    which = argv[0] if argv else "all"
    if which not in ("all", "provision", "publish"):
        print(f"Unknown target: {which} (expected all|provision|publish)", file=sys.stderr)
        return 2
    return clear(which)


if __name__ == "__main__":
    sys.exit(main())
