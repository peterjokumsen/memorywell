"""End-to-end coverage through the public _log facade."""

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest


def _facade():
    import _log

    return _log


class _FakeProgress:
    def __init__(self):
        self.descriptions = []

    def update(self, task_id, description=None):
        self.descriptions.append(description)

    def advance(self, task_id, n=1):
        pass

    def add_task(self, description, total=None):
        return 1

    def remove_task(self, task_id):
        pass


def test_local_run_writes_combined_log(tmp_path, monkeypatch, capsys):
    log = _facade()
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
    log.init_command_log("integration")
    log.step("starting")
    log.info("working")
    log.success("done")

    err = capsys.readouterr().err
    assert "starting" in err
    assert "working" in err
    assert "done" in err

    log_file = Path(log.run_log_path())
    date_dir = datetime.now(UTC).strftime("%Y%m%d")
    assert log_file.parent == tmp_path / "logs" / date_dir
    text = log_file.read_text()
    assert "=== MemoryWell run log: integration ===" in text
    assert "--- step ---" in text
    assert "done" in text


@pytest.mark.usefixtures("reimport_log")
def test_github_run_annotates_and_writes_step_summary(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOG_FORMAT", "github")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    log = _facade()
    log.group("build")
    log.success("ok")
    log.warn("careful")
    log.error("bad")
    log.endgroup()
    log.summary("### report")

    err = capsys.readouterr().err
    assert "##[group]build" in err
    assert "::endgroup::" in err
    assert "::notice::ok" in err
    assert "::warning::careful" in err
    assert "::error::bad" in err
    assert "### report" in err
    assert summary.read_text() == "### report\n"


@pytest.mark.usefixtures("reimport_log")
def test_dry_run_capture_skips_subprocess_and_progress(monkeypatch, capsys):
    monkeypatch.setenv("DRY_RUN_DELAY", "0")
    log = _facade()
    from _log import progress_ui, state

    log.set_dry_run(True)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append((a, k)))

    fake = _FakeProgress()
    handle = progress_ui._ProgressHandle(fake, 1)
    state.push_progress(handle)
    try:
        result = log.run_capture("az", "deployment", "show", "--query", "provisioningState")
    finally:
        state.pop_progress(handle)

    assert result.returncode == 0
    assert result.stdout == "Succeeded\n"
    assert calls == []
    assert fake.descriptions == []
    assert state.get_active_progress() is None
    assert "mocked" in capsys.readouterr().err


def test_facade_keeps_its_public_api():
    import _log

    expected = {
        "CI",
        "COLOR",
        "DRY_RUN_DELAY",
        "IS_TTY",
        "_BLUE",
        "_BOLD",
        "_CYAN",
        "_DIM",
        "_GREEN",
        "_RED",
        "_RESET",
        "_YELLOW",
        "_append_run_log",
        "action",
        "debug",
        "endgroup",
        "error",
        "failure_excerpt",
        "get_active_progress",
        "group",
        "info",
        "init_command_log",
        "is_dry_run",
        "log_cmd",
        "log_vars",
        "next_step",
        "progress_steps",
        "progress_wait",
        "run",
        "run_capture",
        "run_hide_stderr",
        "run_log_path",
        "run_quiet",
        "section",
        "set_dry_run",
        "spinner",
        "step",
        "success",
        "summary",
        "warn",
    }
    assert expected <= set(_log.__all__)
    for name in expected:
        assert hasattr(_log, name)
