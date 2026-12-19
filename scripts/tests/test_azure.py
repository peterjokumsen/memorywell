"""Tests for _azure.py capturing helpers (no console leaks)."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def test_fetch_outputs_once_captures_once_without_console(monkeypatch, capsys):
    import _azure

    calls = []

    def fake_capture(*args, **kwargs):
        calls.append(args)
        return _completed(stdout="acr\nlogin\n")

    monkeypatch.setattr(_azure, "run_capture", fake_capture)
    out = _azure._fetch_outputs_once("dep", "query")
    assert out == "acr\tlogin"
    assert len(calls) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_report_missing_outputs_does_not_leak_stdout(monkeypatch, capsys):
    import _azure

    monkeypatch.setattr(_azure, "run_capture", lambda *a, **k: _completed(stdout="secret-output"))
    _azure._report_missing_outputs("dep")
    captured = capsys.readouterr()
    assert "secret-output" not in captured.out
    assert "Deployment missing expected outputs: dep" in captured.err


def test_vault_is_soft_deleted_does_not_leak(monkeypatch, capsys):
    import _azure

    monkeypatch.setattr(_azure, "VAULT_NAME", "kv-test")
    monkeypatch.setattr(_azure, "run_capture", lambda *a, **k: _completed(stdout="kv-test\n"))
    assert _azure.vault_is_soft_deleted() is True
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_group_exists_does_not_leak(monkeypatch, capsys):
    import _azure

    monkeypatch.setattr(_azure, "run_capture", lambda *a, **k: _completed(stdout="true\n"))
    assert _azure.group_exists("rg-test") == "true"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_wait_for_shared_deployment_non_tty_keeps_periodic_line(monkeypatch, capsys):
    import provision.steps.shared as shared

    states = iter(["Running", "Running", "Succeeded"])
    monkeypatch.setattr(shared, "run_capture", lambda *a, **k: _completed(next(states)))
    monkeypatch.setattr(shared.time, "sleep", lambda s: None)
    monkeypatch.setattr(shared.state, "_is_dry_run", lambda: False)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    rc = shared._wait_for_shared_deployment("dep")
    assert rc == 0
    err = capsys.readouterr().err
    assert "Waiting for shared deployment dep to succeed..." in err
    assert "Attempt 1/60" in err
    assert "Attempt 2/60" in err


def test_wait_for_shared_deployment_tty_suppresses_poll_lines(monkeypatch, capsys):
    import provision.steps.shared as shared

    states = iter(["Running", "Running", "Succeeded"])
    monkeypatch.setattr(shared, "run_capture", lambda *a, **k: _completed(next(states)))
    monkeypatch.setattr(shared.time, "sleep", lambda s: None)
    monkeypatch.setattr(shared.state, "_is_dry_run", lambda: False)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(shared, "CI", False)
    rc = shared._wait_for_shared_deployment("dep")
    assert rc == 0
    err = capsys.readouterr().err
    assert "Attempt 1/60" not in err
    assert "Attempt 2/60" not in err


def test_run_deployment_captures_combined_output(monkeypatch, tmp_path):
    import _azure

    out = tmp_path / "out"
    err = tmp_path / "err"

    class FakeProc:
        returncode = 0

        def poll(self):
            return 0

    def fake_popen(cmd, stdout=None, stderr=None):
        # run_deployment opens the temp files itself; write through those handles
        # the way az would.
        stdout.write("~ modify rg-x\n- delete rg-y\n")
        stdout.flush()
        stderr.write("warning text\n")
        stderr.flush()
        return FakeProc()

    monkeypatch.setattr(_azure, "_prepare_tempfiles", lambda: (str(out), str(err)))
    monkeypatch.setattr(_azure.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(_azure, "LAST_DEPLOYMENT_OUTPUT", "")

    rc = _azure.run_deployment("rg-test", "dep-test", "what-if", "--location", "westeurope")
    assert rc == 0
    assert "- delete rg-y" in _azure.LAST_DEPLOYMENT_OUTPUT
    assert "warning text" in _azure.LAST_DEPLOYMENT_OUTPUT


def test_run_deployment_rejects_non_rg_name(capsys):
    import _azure

    rc = _azure.run_deployment("not-a-rg", "dep")
    assert rc == 64
    assert "Expected a resource group name" in capsys.readouterr().err
