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
    import provision

    states = iter(["Running", "Running", "Succeeded"])
    monkeypatch.setattr(provision.subprocess, "run", lambda *a, **k: _completed(next(states)))
    monkeypatch.setattr(provision.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    rc = provision._wait_for_shared_deployment("dep")
    assert rc == 0
    err = capsys.readouterr().err
    assert "Waiting for shared deployment dep to succeed..." in err
    assert "Attempt 1/60" in err
    assert "Attempt 2/60" in err


def test_wait_for_shared_deployment_tty_suppresses_poll_lines(monkeypatch, capsys):
    import provision

    states = iter(["Running", "Running", "Succeeded"])
    monkeypatch.setattr(provision.subprocess, "run", lambda *a, **k: _completed(next(states)))
    monkeypatch.setattr(provision.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(provision, "CI", False)
    rc = provision._wait_for_shared_deployment("dep")
    assert rc == 0
    err = capsys.readouterr().err
    assert "Attempt 1/60" not in err
    assert "Attempt 2/60" not in err
