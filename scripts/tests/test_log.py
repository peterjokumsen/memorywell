"""Tests for scripts/_log.py presentation layer."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def fresh_log(monkeypatch):
    for m in ("_log",):
        sys.modules.pop(m, None)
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
    sys.modules.pop("_log", None)


def import_log():
    import _log

    return _log


def test_all_human_messages_go_to_stderr(capsys):
    log = import_log()
    log.step("s")
    log.info("i")
    log.success("ok")
    log.warn("w")
    log.error("e")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "s" in captured.err
    assert "i" in captured.err
    assert "ok" in captured.err
    assert "w" in captured.err
    assert "e" in captured.err


def test_no_color_disables_color(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    log = import_log()
    assert log.COLOR is False
    assert log._RED == ""
    assert log._GREEN == ""


def test_ci_mode_uses_annotations(capsys, monkeypatch):
    monkeypatch.setenv("LOG_FORMAT", "github")
    log = import_log()
    assert log.CI is True
    log.step("groupname")
    log.success("notice msg")
    log.warn("warn msg")
    log.error("err msg")
    err = capsys.readouterr().err
    assert "##[group]groupname" in err
    assert "::notice::notice msg" in err
    assert "::warning::warn msg" in err
    assert "::error::err msg" in err


def test_init_command_log_creates_single_file(tmp_path, monkeypatch):
    log = import_log()
    monkeypatch.chdir(tmp_path)
    log.init_command_log("testrun")
    path = log.RUN_LOG
    assert path
    assert log.COMMAND_LOG == log.STDOUT_LOG == log.STDERR_LOG == path
    from pathlib import Path as _P

    assert _P(path).is_file()
    content = _P(path).read_text()
    assert "=== MemoryWell run log: testrun ===" in content


def test_run_hides_trace_by_default(capsys, tmp_path, monkeypatch):
    log = import_log()
    monkeypatch.chdir(tmp_path)
    log.init_command_log("runtest")
    rc = log.run("echo", "hello")
    assert rc == 0
    captured = capsys.readouterr()
    assert "hello" not in captured.out
    assert "hello" not in captured.err
    from pathlib import Path as P

    content = P(log.RUN_LOG).read_text()
    assert "hello" in content


def test_run_failure_prints_excerpt(capsys, tmp_path, monkeypatch):
    log = import_log()
    monkeypatch.chdir(tmp_path)
    log.init_command_log("failtest")
    rc = log.run("sh", "-c", "echo oops >&2; exit 3")
    assert rc == 3
    err = capsys.readouterr().err
    assert "oops" in err
    assert "Next step:" in err


def test_spinner_context_manager(capsys):
    log = import_log()
    with log.spinner("working"):
        pass
    err = capsys.readouterr().err
    assert "working" in err


def test_progress_wait_context_manager(capsys):
    log = import_log()
    with log.progress_wait("waiting"):
        pass
    err = capsys.readouterr().err
    assert "waiting" in err


def test_progress_steps_context_manager(capsys):
    log = import_log()
    with log.progress_steps(3, "stepping"):
        pass
    err = capsys.readouterr().err
    assert "stepping" in err


def test_progress_line(capsys):
    log = import_log()
    log.progress("step 1")
    assert "step 1" in capsys.readouterr().err


def test_summary_writes_step_summary(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "sum.md"))
    log = import_log()
    log.summary("hello summary")
    assert "hello summary" in (tmp_path / "sum.md").read_text()
    assert "hello summary" in capsys.readouterr().err


def test_run_capture_logs_output_only_to_combined_log(tmp_path, monkeypatch, capsys):
    log = import_log()
    monkeypatch.chdir(tmp_path)
    log.init_command_log("capture")
    result = log.run_capture(sys.executable, "-c", "print('InstrumentationKey=secret')")
    assert result.returncode == 0
    captured = capsys.readouterr()
    assert "secret" not in captured.out
    assert "secret" not in captured.err
    assert "InstrumentationKey=secret" in Path(log.RUN_LOG).read_text()
