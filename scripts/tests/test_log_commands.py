"""Focused tests for _log.commands execution and dry-run behavior."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("fresh_log")


def import_log():
    import _log

    return _log


def test_log_cmd_records_last_command(capsys):
    log = import_log()
    log.log_cmd("az", "group", "show")
    from _log import state

    assert state.last_cmd() == "az group show"
    assert capsys.readouterr().err == ""


def test_log_cmd_traces_when_verbose(monkeypatch, capsys):
    monkeypatch.setenv("VERBOSE", "1")
    log = import_log()
    log.log_cmd("az", "group", "show")
    assert "+ az group show" in capsys.readouterr().err


def test_run_dry_run_mocks_without_subprocess(monkeypatch, capsys):
    monkeypatch.setenv("DRY_RUN_DELAY", "0")
    log = import_log()
    log.set_dry_run(True)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append((a, k)))
    assert log.run("az", "group", "show") == 0
    assert calls == []
    assert "mocked" in capsys.readouterr().err


def test_run_capture_dry_run_returns_mock_stdout(monkeypatch):
    monkeypatch.setenv("DRY_RUN_DELAY", "0")
    log = import_log()
    log.set_dry_run(True)
    result = log.run_capture("az", "deployment", "show", "--query", "provisioningState")
    assert result.returncode == 0
    assert result.stdout == "Succeeded\n"


def test_run_executes_and_captures_into_run_log(tmp_path, monkeypatch):
    log = import_log()
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
    log.init_command_log("commands")
    rc = log.run(sys.executable, "-c", "print('captured output')")
    assert rc == 0
    content = Path(log.run_log_path()).read_text()
    assert "captured output" in content


def test_run_missing_command_returns_127(capsys):
    log = import_log()
    assert log.run("memorywell-no-such-command") == 127
    assert "memorywell-no-such-command" in capsys.readouterr().err


def test_run_quiet_failure_reports_excerpt(capsys):
    log = import_log()
    rc = log.run_quiet(sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(2)")
    assert rc == 2
    err = capsys.readouterr().err
    assert "boom" in err
    assert "Next step:" in err
