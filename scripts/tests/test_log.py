"""Tests for the scripts/_log presentation layer."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

pytestmark = pytest.mark.usefixtures("fresh_log")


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


@pytest.mark.usefixtures("reimport_log")
def test_no_color_disables_color(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    log = import_log()
    assert log.COLOR is False
    assert log._RED == ""
    assert log._GREEN == ""


@pytest.mark.usefixtures("reimport_log")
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
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
    log.init_command_log("testrun")
    path = log.run_log_path()
    assert path
    from pathlib import Path as _P

    assert _P(path).is_file()
    content = _P(path).read_text()
    assert "=== MemoryWell run log: testrun ===" in content


def test_init_command_log_reuses_existing_file(tmp_path, monkeypatch):
    log = import_log()
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
    log.init_command_log("first")
    path = log.run_log_path()
    log.init_command_log("second")
    assert log.run_log_path() == path
    assert "=== second ===" in Path(path).read_text()


def test_run_hides_trace_by_default(capsys, tmp_path, monkeypatch):
    log = import_log()
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
    log.init_command_log("runtest")
    rc = log.run("echo", "hello")
    assert rc == 0
    captured = capsys.readouterr()
    assert "hello" not in captured.out
    assert "hello" not in captured.err
    from pathlib import Path as P

    content = P(log.run_log_path()).read_text()
    assert "hello" in content


def test_run_failure_prints_excerpt(capsys, tmp_path, monkeypatch):
    log = import_log()
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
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


def test_spinner_propagates_body_exception():
    log = import_log()
    with pytest.raises(RuntimeError, match="boom"):
        with log.spinner("working"):
            raise RuntimeError("boom")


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


def test_summary_writes_step_summary(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "sum.md"))
    log = import_log()
    log.summary("hello summary")
    assert "hello summary" in (tmp_path / "sum.md").read_text()
    assert "hello summary" in capsys.readouterr().err


def test_section_is_available_from_the_facade(capsys):
    log = import_log()
    log.section("Heading")
    assert "Heading" in capsys.readouterr().err


def test_run_capture_logs_output_only_to_combined_log(tmp_path, monkeypatch, capsys):
    log = import_log()
    monkeypatch.setattr("_log.console.ROOT", tmp_path)
    log.init_command_log("capture")
    result = log.run_capture(sys.executable, "-c", "print('InstrumentationKey=secret')")
    assert result.returncode == 0
    captured = capsys.readouterr()
    assert "secret" not in captured.out
    assert "secret" not in captured.err
    assert "InstrumentationKey=secret" in Path(log.run_log_path()).read_text()


@pytest.mark.usefixtures("reimport_log")
def test_unknown_log_format_exits(monkeypatch, capsys):
    monkeypatch.setenv("LOG_FORMAT", "bogus")
    with pytest.raises(SystemExit) as excinfo:
        import_log()
    assert excinfo.value.code == 1
    assert "Unknown LOG_FORMAT" in capsys.readouterr().err


def test_group_endgroup_indents_and_resets(capsys):
    log = import_log()
    log.group("section")
    log.info("nested")
    log.endgroup()
    log.endgroup()  # depth never goes negative
    err = capsys.readouterr().err
    assert "--- section ---" in err
    assert "  nested" in err


@pytest.mark.usefixtures("reimport_log")
def test_group_endgroup_github(capsys, monkeypatch):
    monkeypatch.setenv("LOG_FORMAT", "github")
    log = import_log()
    log.group("section")
    log.endgroup()
    err = capsys.readouterr().err
    assert "##[group]section" in err
    assert "::endgroup::" in err


def test_action_success_and_failure(capsys):
    log = import_log()
    with log.action("ok action"):
        pass
    with pytest.raises(RuntimeError):
        with log.action("bad action"):
            raise RuntimeError("boom")
    err = capsys.readouterr().err
    assert "ok action" in err
    assert "bad action" in err


def test_printers_inside_action(capsys):
    log = import_log()
    with log.action("outer"):
        log.step("inside step")
        log.info("inside info")
        log.success("inside success")
        log.warn("inside warn")
        log.error("inside error")
    err = capsys.readouterr().err
    for text in ("inside step", "inside info", "inside success", "inside warn", "inside error"):
        assert text in err


@pytest.mark.usefixtures("reimport_log")
def test_debug_github_mode(capsys, monkeypatch):
    monkeypatch.setenv("LOG_FORMAT", "github")
    log = import_log()
    log.debug("dbg")
    assert "::debug::dbg" in capsys.readouterr().err


@pytest.mark.usefixtures("reimport_log")
def test_debug_inside_action_and_verbose(monkeypatch, capsys):
    monkeypatch.setenv("VERBOSE", "1")
    log = import_log()
    with log.action("act"):
        log.debug("nested debug")
    assert "nested debug" in capsys.readouterr().err


def test_status_markers_with_unicode(monkeypatch, capsys):
    import _log.console as console

    monkeypatch.setattr("_log.config.UNICODE", True)
    console.step("u step")
    console.info("u info")
    err = capsys.readouterr().err
    assert "▶" in err
    assert "ℹ" in err


def test_write_console_prefers_rich(monkeypatch):
    log = import_log()
    import _log.console as console

    printed = []

    class FakeConsole:
        def print(self, msg):
            printed.append(msg)

    monkeypatch.setattr("_log.config.RICH_AVAILABLE", True)
    monkeypatch.setattr("_log.config.RICH_CONSOLE", FakeConsole())
    monkeypatch.setattr(console, "CI", False)
    monkeypatch.setattr("_log.config.IS_TTY", True)
    monkeypatch.setattr("_log.config.COLOR", True)
    log.info("rich message")
    assert printed == ["rich message"]


def test_write_console_falls_back_when_rich_fails(monkeypatch, capsys):
    log = import_log()
    import _log.console as console

    class BrokenConsole:
        def print(self, msg):
            raise RuntimeError("no tty")

    monkeypatch.setattr("_log.config.RICH_AVAILABLE", True)
    monkeypatch.setattr("_log.config.RICH_CONSOLE", BrokenConsole())
    monkeypatch.setattr(console, "CI", False)
    monkeypatch.setattr("_log.config.IS_TTY", True)
    monkeypatch.setattr("_log.config.COLOR", True)
    log.info("fallback message")
    assert "fallback message" in capsys.readouterr().err


def test_spinner_rich_path(monkeypatch):
    from contextlib import nullcontext

    log = import_log()
    import _log.console as console

    class FakeConsole:
        def status(self, msg, spinner=None):
            return nullcontext()

    monkeypatch.setattr("_log.config.RICH_AVAILABLE", True)
    monkeypatch.setattr("_log.config.RICH_CONSOLE", FakeConsole())
    monkeypatch.setattr(console, "CI", False)
    monkeypatch.setattr("_log.config.IS_TTY", True)
    monkeypatch.setattr("_log.config.COLOR", True)
    with log.spinner("spin"):
        pass


def test_spinner_falls_back_when_rich_fails(monkeypatch, capsys):
    log = import_log()
    import _log.console as console

    class BrokenConsole:
        def status(self, msg, spinner=None):
            raise RuntimeError("no tty")

    monkeypatch.setattr("_log.config.RICH_AVAILABLE", True)
    monkeypatch.setattr("_log.config.RICH_CONSOLE", BrokenConsole())
    monkeypatch.setattr(console, "CI", False)
    monkeypatch.setattr("_log.config.IS_TTY", True)
    monkeypatch.setattr("_log.config.COLOR", True)
    with log.spinner("fallback spin"):
        pass
    assert "fallback spin" in capsys.readouterr().err
