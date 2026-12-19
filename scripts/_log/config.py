"""Environment-derived, immutable logging configuration.

Everything here is computed once at import time from the environment and never
mutated at runtime; mutable process state lives in :mod:`_log.state`.
"""

from __future__ import annotations

import os
import sys

# --- Rich availability -------------------------------------------------------
try:
    import rich  # noqa: F401
    from rich.console import Console

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover
    rich = None  # type: ignore
    Console = None  # type: ignore
    RICH_AVAILABLE = False

# --- backend selection -------------------------------------------------------
LOG_FORMAT = os.environ.get("LOG_FORMAT")
if not LOG_FORMAT:
    LOG_FORMAT = "github" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
if LOG_FORMAT not in ("local", "github"):
    print(f"Unknown LOG_FORMAT: {LOG_FORMAT} (expected local or github)", file=sys.stderr)
    sys.exit(1)

CI = LOG_FORMAT == "github" or os.environ.get("GITHUB_ACTIONS") == "true"
NO_COLOR = os.environ.get("NO_COLOR") is not None
IS_TTY = bool(getattr(sys.stderr, "isatty", lambda: False)())
COLOR = (not NO_COLOR) and (not CI) and IS_TTY


def _unicode_ok() -> bool:
    if not IS_TTY:
        return False
    enc = getattr(sys.stderr, "encoding", None) or "utf-8"
    try:
        "✓⚠✗ℹ▶".encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


UNICODE = _unicode_ok()

VERBOSE = os.environ.get("VERBOSE", "0") == "1"
TRACE_COMMANDS = os.environ.get("TRACE_COMMANDS", "1") != "0"

_RESET = "\033[0m" if COLOR else ""
_BOLD = "\033[1m" if COLOR else ""
_DIM = "\033[2m" if COLOR else ""
_RED = "\033[31m" if COLOR else ""
_GREEN = "\033[32m" if COLOR else ""
_YELLOW = "\033[33m" if COLOR else ""
_BLUE = "\033[34m" if COLOR else ""
_CYAN = "\033[36m" if COLOR else ""

# Delay (seconds) applied to mocked commands in dry-run mode.
DRY_RUN_DELAY = float(os.environ.get("DRY_RUN_DELAY", "2"))

RICH_CONSOLE = None
if RICH_AVAILABLE:
    try:
        RICH_CONSOLE = Console(
            stderr=True,
            color_system="standard" if COLOR else None,
            force_terminal=IS_TTY and COLOR,
            no_color=NO_COLOR or CI or not IS_TTY,
            highlight=False,
        )
    except Exception:  # pragma: no cover
        RICH_CONSOLE = None
        RICH_AVAILABLE = False


def is_github() -> bool:
    return LOG_FORMAT == "github"


def rich_active() -> bool:
    """True when Rich can render colored output to an interactive stderr."""
    return bool(RICH_AVAILABLE and RICH_CONSOLE is not None and not CI and IS_TTY and COLOR)
