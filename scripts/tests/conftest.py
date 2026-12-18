"""Shared pytest setup for scripts/tests.

Puts scripts/ on sys.path so `import seed` and `from fakes import ...` resolve
however pytest is invoked — from scripts/, from the repo root, or with a
rootdir above both.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _purge_log_modules() -> None:
    for name in [m for m in sys.modules if m == "_log" or m.startswith("_log.")]:
        sys.modules.pop(name, None)


@pytest.fixture
def fresh_log(monkeypatch):
    """Import ``_log`` (and every ``_log.*`` submodule) fresh for one test."""
    _purge_log_modules()
    monkeypatch.setenv("LOG_FORMAT", "local")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("VERBOSE", raising=False)
    monkeypatch.delenv("RUN_LOG", raising=False)
    monkeypatch.delenv("COMMAND_LOG", raising=False)
    monkeypatch.delenv("STDOUT_LOG", raising=False)
    monkeypatch.delenv("STDERR_LOG", raising=False)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    yield
    _purge_log_modules()
