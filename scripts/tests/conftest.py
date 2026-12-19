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


PROVISION_ENV = {
    "BASE_NAME": "memwell",
    "ENVIRONMENT": "dev",
    "LOCATION": "westeurope",
    "SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000000",
}


def _purge_provision_modules() -> None:
    """Drop provision and its cached dependencies, including all submodules."""
    for name in list(sys.modules):
        if (
            name == "provision"
            or name.startswith("provision.")
            or name == "_log"
            or name.startswith("_log.")
            or name in ("_common", "_azure")
        ):
            sys.modules.pop(name, None)


@pytest.fixture
def provision_env(monkeypatch):
    """Clean provision import state with deterministic environment variables."""
    for key, value in PROVISION_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.chdir(Path(__file__).resolve().parent.parent)
    _purge_provision_modules()
    yield
