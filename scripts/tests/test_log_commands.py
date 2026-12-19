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


@pytest.mark.usefixtures("reimport_log")
def test_log_cmd_traces_when_verbose(monkeypatch, capsys):
    monkeypatch.setenv("VERBOSE", "1")
    log = import_log()
    log.log_cmd("az", "group", "show")
    assert "+ az group show" in capsys.readouterr().err


@pytest.mark.usefixtures("reimport_log")
def test_run_dry_run_mocks_without_subprocess(monkeypatch, capsys):
    monkeypatch.setenv("DRY_RUN_DELAY", "0")
    log = import_log()
    log.set_dry_run(True)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append((a, k)))
    assert log.run("az", "group", "show") == 0
    assert calls == []
    assert "mocked" in capsys.readouterr().err


@pytest.mark.usefixtures("reimport_log")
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


class _FakeProgress:
    def __init__(self):
        self.descriptions = []
        self.advanced = []
        self.added = []
        self.removed = []

    def update(self, task_id, description=None):
        self.descriptions.append(description)

    def advance(self, task_id, n=1):
        self.advanced.append((task_id, n))

    def add_task(self, description, total=None):
        self.added.append((description, total))
        return len(self.added)

    def remove_task(self, task_id):
        self.removed.append(task_id)


@pytest.mark.usefixtures("reimport_log")
def test_log_cmd_skips_trace_when_disabled(monkeypatch, capsys):
    monkeypatch.setenv("VERBOSE", "1")
    monkeypatch.setenv("TRACE_COMMANDS", "0")
    log = import_log()
    log.log_cmd("az", "group", "show")
    assert capsys.readouterr().err == ""


def test_run_simple_success_without_run_log():
    log = import_log()
    assert log.run(sys.executable, "-c", "pass") == 0


@pytest.mark.usefixtures("reimport_log")
def test_run_verbose_without_run_log(monkeypatch):
    monkeypatch.setenv("VERBOSE", "1")
    log = import_log()
    assert log.run(sys.executable, "-c", "pass") == 0


@pytest.mark.usefixtures("reimport_log")
def test_run_verbose_writes_captured_output(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VERBOSE", "1")
    log = import_log()
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
    log.init_command_log("verbose")
    code = "import sys; print('vout'); sys.stderr.write('verr')"
    assert log.run(sys.executable, "-c", code) == 0
    captured = capsys.readouterr()
    assert "vout" in captured.out
    assert "verr" in captured.err


def test_run_failure_without_run_log_prints_command(capsys):
    log = import_log()
    assert log.run(sys.executable, "-c", "import sys; sys.exit(4)") == 4
    assert "+ " in capsys.readouterr().err


def test_run_updates_active_progress_description():
    log = import_log()
    from _log import progress_ui, state

    fake = _FakeProgress()
    handle = progress_ui._ProgressHandle(fake, 1)
    state.push_progress(handle)
    try:
        assert log.run(sys.executable, "-c", "pass", "y" * 80) == 0
    finally:
        state.pop_progress(handle)
    assert fake.descriptions[0].startswith("running: ")
    assert fake.descriptions[0].endswith("...")
    assert fake.descriptions[-1] == ""


def test_run_hide_stderr_success():
    log = import_log()
    assert log.run_hide_stderr(sys.executable, "-c", "pass") == 0


def test_run_hide_stderr_failure_reports_excerpt(capsys):
    log = import_log()
    code = "import sys; sys.stderr.write('hidden boom'); sys.exit(3)"
    assert log.run_hide_stderr(sys.executable, "-c", code) == 3
    err = capsys.readouterr().err
    assert "hidden boom" in err
    assert "Next step:" in err


@pytest.mark.usefixtures("reimport_log")
def test_run_hide_stderr_verbose(monkeypatch, capsys):
    monkeypatch.setenv("VERBOSE", "1")
    log = import_log()
    code = "import sys; sys.stderr.write('visible-err')"
    assert log.run_hide_stderr(sys.executable, "-c", code) == 0
    assert "visible-err" in capsys.readouterr().err


def test_run_hide_stderr_missing_command_returns_127(capsys):
    log = import_log()
    assert log.run_hide_stderr("memorywell-no-such-command") == 127
    assert "memorywell-no-such-command" in capsys.readouterr().err


def test_run_quiet_success(capsys):
    log = import_log()
    assert log.run_quiet(sys.executable, "-c", "print('quiet')") == 0
    assert capsys.readouterr().out == ""


@pytest.mark.usefixtures("reimport_log")
def test_run_quiet_verbose(monkeypatch, capsys):
    monkeypatch.setenv("VERBOSE", "1")
    log = import_log()
    code = "import sys; print('qout'); sys.stderr.write('qerr')"
    assert log.run_quiet(sys.executable, "-c", code) == 0
    captured = capsys.readouterr()
    assert "qout" in captured.out
    assert "qerr" in captured.err


def test_run_quiet_missing_command_returns_127(capsys):
    log = import_log()
    assert log.run_quiet("memorywell-no-such-command") == 127
    assert "memorywell-no-such-command" in capsys.readouterr().err


def test_run_capture_returns_completed_process(capsys):
    log = import_log()
    result = log.run_capture(sys.executable, "-c", "print('captured')")
    assert result.returncode == 0
    assert result.stdout.strip() == "captured"
    assert capsys.readouterr().err == ""


def test_run_capture_failure_reports_excerpt(capsys):
    log = import_log()
    code = "import sys; sys.stderr.write('cap boom'); sys.exit(6)"
    result = log.run_capture(sys.executable, "-c", code)
    assert result.returncode == 6
    assert "cap boom" in capsys.readouterr().err


def test_run_capture_failure_can_skip_report(capsys):
    log = import_log()
    code = "import sys; sys.stderr.write('quiet fail'); sys.exit(5)"
    result = log.run_capture(sys.executable, "-c", code, report_failure=False)
    assert result.returncode == 5
    assert "Relevant stderr" not in capsys.readouterr().err


@pytest.mark.usefixtures("reimport_log")
def test_dry_run_short_circuits_every_runner(monkeypatch, capsys):
    monkeypatch.setenv("DRY_RUN_DELAY", "0")
    log = import_log()
    log.set_dry_run(True)
    assert log.run("az", "x") == 0
    assert log.run_hide_stderr("az", "x") == 0
    assert log.run_quiet("az", "x") == 0
    assert log.run_capture("az", "x").returncode == 0
    assert capsys.readouterr().err.count("mocked") == 4


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        (("which", "func"), "/usr/bin/func\n"),
        (("az", "group", "show", "--name", "rg1", "--query", "name"), "rg1\n"),
        (("az", "group", "show", "--query", "provisioningState"), "Succeeded\n"),
        (("az", "functionapp", "show", "--query", "state"), "Running\n"),
        (
            ("az", "functionapp", "show", "--query", "defaultHostName"),
            "func-mock.azurewebsites.net\n",
        ),
        (
            ("az", "deployment", "show", "--query", "registryName"),
            "acrmemwell\tacrmemwell.azurecr.io\n",
        ),
        (("az", "deployment", "show", "--query", "outputs"), "mock\tmock\n"),
        (("az", "deployment", "show", "--query", "properties.error"), "{}\n"),
        (("az", "ad", "signed-in-user", "show"), "00000000-0000-0000-0000-000000000000\n"),
        (("az", "unknown", "cmd"), ""),
    ],
)
@pytest.mark.usefixtures("reimport_log")
def test_run_capture_dry_run_mock_outputs(monkeypatch, cmd, expected):
    monkeypatch.setenv("DRY_RUN_DELAY", "0")
    log = import_log()
    log.set_dry_run(True)
    assert log.run_capture(*cmd).stdout == expected


def test_join_quoted_quotes_arguments():
    from _log.commands import _join_quoted

    assert _join_quoted(["echo", "hello world"]) == "echo 'hello world'"
    assert _join_quoted(["a'b"]) == "'a'\"'\"'b'"


def test_truncate_cmd_short_and_long():
    from _log.commands import _truncate_cmd

    assert _truncate_cmd(["az", "group", "show"]) == "running: az group show"
    assert _truncate_cmd(["x" * 80]) == "running: " + "x" * 67 + "..."


def test_sanitize_kwargs_drops_output_overrides():
    from _log.commands import _sanitize_kwargs

    assert _sanitize_kwargs({"cwd": "/tmp", "stdout": 1, "stderr": 2}) == {"cwd": "/tmp"}


def test_progress_desc_sets_and_restores():
    from _log import progress_ui, state
    from _log.commands import _progress_desc

    fake = _FakeProgress()
    handle = progress_ui._ProgressHandle(fake, 1)
    state.push_progress(handle)
    try:
        with _progress_desc(["az", "group", "show"]):
            assert handle._description == "running: az group show"
        assert handle._description == ""
    finally:
        state.pop_progress(handle)


def test_exec_reports_failure_and_next_step(capsys):
    import subprocess

    from _log.commands import _exec

    result = _exec(["cmd"], lambda cmd: subprocess.CompletedProcess(cmd, 1, "", "boom"))
    assert result.returncode == 1
    err = capsys.readouterr().err
    assert "boom" in err
    assert "Next step:" in err


def test_exec_can_skip_failure_reporting(capsys):
    import subprocess

    from _log.commands import _exec

    _exec(
        ["cmd"],
        lambda cmd: subprocess.CompletedProcess(cmd, 1, "", "boom"),
        report_failure=False,
    )
    err = capsys.readouterr().err
    assert "boom" not in err
    assert "Next step:" not in err


def test_exec_returns_127_for_missing_command(capsys):
    from _log.commands import _exec

    def missing(cmd):
        raise FileNotFoundError("nope")

    result = _exec(["nope"], missing)
    assert result.returncode == 127
    assert "nope" in capsys.readouterr().err


def test_exec_reraises_missing_when_not_catching():
    from _log.commands import _exec

    def missing(cmd):
        raise FileNotFoundError("nope")

    with pytest.raises(FileNotFoundError):
        _exec(["nope"], missing, catch_missing=False)


def test_run_capture_returns_subprocess_result(monkeypatch):
    import subprocess

    log = import_log()
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0, "out", "err")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = log.run_capture("tool", "--flag")
    assert result.stdout == "out"
    assert result.stderr == "err"
    assert seen["kwargs"]["capture_output"] is True
