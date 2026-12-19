"""Tests for azure_helpers: preflight, what-if analysis and prompts."""

import sys
from types import SimpleNamespace

import pytest
from provision_helpers import result

pytestmark = pytest.mark.usefixtures("provision_env")


def test_preflight_ok(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "shutil", SimpleNamespace(which=lambda tool: "/usr/bin/az"))
    monkeypatch.setattr(azh, "run_capture", lambda *a, **k: result(0, "sub-id\n"))
    monkeypatch.setattr(azh, "run", lambda *a, **k: None)
    assert azh.preflight() == 0


def test_preflight_skip():
    import provision.azure_helpers as azh

    assert azh.preflight(skip=True) == 0


def test_preflight_missing_base_name(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "BASE_NAME", "")
    assert azh.preflight() == 1


def test_preflight_missing_subscription(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "SUBSCRIPTION_ID", "")
    assert azh.preflight() == 1


def test_preflight_missing_tool(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "shutil", SimpleNamespace(which=lambda tool: None))
    assert azh.preflight() == 1


def test_preflight_not_logged_in(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setattr(azh, "shutil", SimpleNamespace(which=lambda tool: "/usr/bin/az"))
    monkeypatch.setattr(azh, "run_capture", lambda *a, **k: result(1))
    assert azh.preflight() == 1


def test_curl_client_ip_failure(monkeypatch):
    import provision.azure_helpers as azh

    def boom(*a, **k):
        raise RuntimeError("no curl")

    monkeypatch.setattr(azh, "run_capture", boom)
    assert azh._curl_client_ip() == ""


def test_analyze_what_if_output_variants():
    import provision.azure_helpers as azh

    assert azh.analyze_what_if_output("") is False
    assert azh.analyze_what_if_output("+ create rg-x") is False
    assert azh.analyze_what_if_output("~ modify rg-x") is False
    assert azh.analyze_what_if_output("- rg-x") is True
    assert azh.analyze_what_if_output("resource will be DELETE") is True


def test_summarize_what_if_drift_filters():
    import provision.azure_helpers as azh

    text = "+ create a\n- delete b\n~ modify c"
    out = azh.summarize_what_if_drift(text)
    assert len(out) == 1
    assert "delete b" in out[0]


def test_what_if_analysis_is_pure(monkeypatch):
    import provision.azure_helpers as azh

    def boom(*a, **k):
        raise AssertionError("pure helpers must not touch subprocesses or prompts")

    monkeypatch.setattr(azh, "run", boom)
    monkeypatch.setattr(azh, "run_capture", boom)
    monkeypatch.setattr("builtins.input", boom)
    assert azh.analyze_what_if_output("- delete rg-x") is True
    assert azh.summarize_what_if_drift("- delete rg-x") == ["- delete rg-x"]


def test_yes_global_is_gone():
    import provision.azure_helpers as azh

    assert not hasattr(azh, "YES")


def test_prompt_destructive_confirmation_ci(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setenv("CI", "true")
    assert azh.prompt_destructive_confirmation("delete x", yes=False) is True


def test_prompt_destructive_confirmation_no_drift(monkeypatch):
    import provision.azure_helpers as azh

    def boom(*a):
        raise AssertionError("must not prompt without destructive changes")

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", boom)
    assert azh.prompt_destructive_confirmation("+ create only") is True


def test_prompt_destructive_confirmation_declines(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    assert azh.prompt_destructive_confirmation("- delete rg-x") is False


def test_prompt_destructive_confirmation_uses_context(monkeypatch):
    import provision.azure_helpers as azh
    from provision.context import RunContext

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("ctx.yes must skip the prompt"))
    assert azh.prompt_destructive_confirmation("delete x", ctx=RunContext(yes=True)) is True


def test_confirm_destructive_yes_flag():
    import provision.azure_helpers as azh

    assert azh.confirm_destructive(yes=True) is True


def test_confirm_destructive_context():
    import provision.azure_helpers as azh
    from provision.context import RunContext

    assert azh.confirm_destructive(ctx=RunContext(yes=True)) is True


def test_confirm_destructive_ci(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.setenv("CI", "true")
    assert azh.confirm_destructive() is True


def test_confirm_destructive_non_tty(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert azh.confirm_destructive() is True


def test_confirm_destructive_tty_accepts(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "y")
    assert azh.confirm_destructive() is True


def test_confirm_destructive_tty_declines(monkeypatch):
    import provision.azure_helpers as azh

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    assert azh.confirm_destructive() is False


def test_confirm_destructive_eof(monkeypatch):
    import provision.azure_helpers as azh

    def boom(*a):
        raise EOFError

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", boom)
    assert azh.confirm_destructive() is False
