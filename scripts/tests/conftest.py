"""Shared pytest setup for scripts/tests.

Puts scripts/ on sys.path so `import seed` and `from fakes import ...` resolve
however pytest is invoked - from scripts/, from the repo root, or with a
rootdir above both.

Two isolation fixtures exist because ``_log`` reads its configuration from the
environment at import time:

- ``fresh_log`` resets mutable state in place (no re-import), re-importing only
  when the already-imported configuration does not match the test baseline.
- ``reimport_log`` always drops ``_log`` and every ``_log.*`` submodule so tests
  can exercise import-time configuration (LOG_FORMAT, VERBOSE, ...).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_CLEARED_ENV = (
    "GITHUB_ACTIONS",
    "NO_COLOR",
    "VERBOSE",
    "TRACE_COMMANDS",
    "DRY_RUN_DELAY",
    "RUN_LOG",
    "COMMAND_LOG",
    "STDOUT_LOG",
    "STDERR_LOG",
)


def _prepare_env(monkeypatch) -> None:
    monkeypatch.setenv("LOG_FORMAT", "local")
    for name in _CLEARED_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)


def _purge_log_modules() -> None:
    for name in [m for m in sys.modules if m == "_log" or m.startswith("_log.")]:
        sys.modules.pop(name, None)


def _config_is_stale() -> bool:
    config = sys.modules.get("_log.config")
    if config is None:
        return False
    return (
        config.LOG_FORMAT != "local"
        or config.CI
        or config.NO_COLOR
        or config.VERBOSE
        or not config.TRACE_COMMANDS
    )


@pytest.fixture
def fresh_log(monkeypatch):
    """Isolate shared log state without discarding the imported modules."""
    _prepare_env(monkeypatch)
    if _config_is_stale():
        _purge_log_modules()
    state = sys.modules.get("_log.state")
    if state is not None:
        state.reset()
    mocks = sys.modules.get("_log.mocks")
    if mocks is not None:
        mocks.reset_mocks()
    yield
    state = sys.modules.get("_log.state")
    if state is not None:
        state.reset()
    mocks = sys.modules.get("_log.mocks")
    if mocks is not None:
        mocks.reset_mocks()


@pytest.fixture
def reimport_log(monkeypatch):
    """Import ``_log`` and every submodule fresh, for import-time config tests."""
    _purge_log_modules()
    _prepare_env(monkeypatch)
    yield
    _purge_log_modules()
