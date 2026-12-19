#!/usr/bin/env python3
"""Direct-execution shim for the :mod:`provision` package.

``python scripts/provision.py ...`` keeps working for callers that invoke the
file directly. ``python -m provision`` (used by ``scripts/provision.sh``) is the
canonical entry point.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure sibling modules (_common, _log, _azure) and the package are importable.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from provision import *  # noqa: E402,F403
from provision import __all__ as _public_api  # noqa: E402
from provision.cli import main  # noqa: E402

__all__ = list(_public_api)


if __name__ == "__main__":
    sys.exit(main())
