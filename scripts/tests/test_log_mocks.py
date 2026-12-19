"""Focused tests for the _log.mocks dry-run registry."""

import pytest

pytestmark = pytest.mark.usefixtures("fresh_log")

_DEFAULT_NAMES = ["which", "group-show", "functionapp-show", "deployment-show", "azure-ad-user"]


def test_default_rule_order():
    from _log import mocks

    assert [rule.name for rule in mocks.rules()] == _DEFAULT_NAMES


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        (["which", "func"], "/usr/bin/func\n"),
        (["az", "group", "show", "--name", "rg1", "--query", "name"], "rg1\n"),
        (["az", "group", "show", "--query", "provisioningState"], "Succeeded\n"),
        (["az", "functionapp", "show", "--query", "state"], "Running\n"),
        (
            ["az", "functionapp", "show", "--query", "defaultHostName"],
            "func-mock.azurewebsites.net\n",
        ),
        (
            ["az", "deployment", "show", "--query", "registryName"],
            "acrmemwell\tacrmemwell.azurecr.io\n",
        ),
        (["az", "deployment", "show", "--query", "outputs"], "mock\tmock\n"),
        (["az", "deployment", "show", "--query", "properties.error"], "{}\n"),
        (["az", "ad", "signed-in-user", "show"], "00000000-0000-0000-0000-000000000000\n"),
        (["az", "unknown", "cmd"], ""),
    ],
)
def test_resolve_default_rules(cmd, expected):
    from _log import mocks

    assert mocks.resolve_mock_stdout(cmd) == expected


def test_first_matching_rule_wins():
    from _log import mocks

    assert mocks.resolve_mock_stdout(["which", "func"]) == "/usr/bin/func\n"
    mocks.register_mock(
        mocks.MockRule("override", lambda cmd: "which" in cmd, lambda cmd: "override\n"),
        prepend=True,
    )
    assert mocks.resolve_mock_stdout(["which", "func"]) == "override\n"


def test_register_mock_appends_by_default():
    from _log import mocks

    mocks.register_mock(
        mocks.MockRule("custom", lambda cmd: "custom" in cmd, lambda cmd: "custom output\n")
    )
    assert mocks.resolve_mock_stdout(["custom"]) == "custom output\n"


def test_reset_mocks_restores_defaults():
    from _log import mocks

    mocks.register_mock(mocks.MockRule("custom", lambda cmd: True, lambda cmd: "x\n"))
    mocks.reset_mocks()
    assert [rule.name for rule in mocks.rules()] == _DEFAULT_NAMES
    assert mocks.resolve_mock_stdout(["custom"]) == ""
