"""Dry-run mock responses as an ordered registry of matching rules.

Each :class:`MockRule` pairs a predicate over the command with a responder that
returns plausible stdout. Rules are tried in order and the first match wins, so
ordering is significant (``group show`` must precede a generic ``az`` rule).
Add a response with :func:`register_mock` instead of editing a dispatcher.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

Command = list[str]
Predicate = Callable[[Command], bool]
Responder = Callable[[Command], str]

_SUCCEEDED = "Succeeded\n"


@dataclass(frozen=True)
class MockRule:
    """One dry-run response: match a command, then produce stdout."""

    name: str
    matches: Predicate
    respond: Responder


def _text(cmd: Command) -> str:
    return " ".join(str(part) for part in cmd)


def _has(*needles: str) -> Predicate:
    return lambda cmd: all(needle in cmd for needle in needles)


def _group_stdout(cmd: Command) -> str:
    text = _text(cmd)
    name = ""
    for index, part in enumerate(cmd):
        if part == "--name" and index + 1 < len(cmd):
            name = cmd[index + 1]
    if "provisioningState" in text:
        return _SUCCEEDED
    if "--query" in cmd and "name" in text:
        return f"{name}\n" if name else "rg-mock\n"
    return _SUCCEEDED


def _functionapp_stdout(cmd: Command) -> str:
    text = _text(cmd)
    if "state" in text:
        return "Running\n"
    if "defaultHostName" in text:
        return "func-mock.azurewebsites.net\n"
    return "Running\n"


def _deployment_stdout(cmd: Command) -> str:
    text = _text(cmd)
    if "registryName" in text or "loginServer" in text:
        return "acrmemwell\tacrmemwell.azurecr.io\n"
    if "outputs" in text:
        return "mock\tmock\n"
    if "provisioningState" in text or "properties.provisioningState" in text:
        return _SUCCEEDED
    if "properties.error" in text:
        return "{}\n"
    return _SUCCEEDED


def _default_rules() -> list[MockRule]:
    return [
        MockRule("which", _has("which"), lambda cmd: "/usr/bin/func\n"),
        MockRule("group-show", _has("group", "show"), _group_stdout),
        MockRule("functionapp-show", _has("functionapp", "show"), _functionapp_stdout),
        MockRule("deployment-show", _has("deployment", "show"), _deployment_stdout),
        MockRule(
            "azure-ad-user",
            _has("ad", "signed-in-user"),
            lambda cmd: "00000000-0000-0000-0000-000000000000\n",
        ),
    ]


_RULES: list[MockRule] = _default_rules()


def rules() -> tuple[MockRule, ...]:
    """The current rules, in matching order."""
    return tuple(_RULES)


def register_mock(rule: MockRule, *, prepend: bool = False) -> None:
    """Add a rule; ``prepend`` lets it win over the built-in matches."""
    if prepend:
        _RULES.insert(0, rule)
    else:
        _RULES.append(rule)


def reset_mocks() -> None:
    """Restore the built-in rules; used by tests to isolate the registry."""
    _RULES[:] = _default_rules()


def resolve_mock_stdout(cmd: Command) -> str:
    """Return the first matching rule's output, or ``""`` when none match."""
    for rule in _RULES:
        if rule.matches(cmd):
            return rule.respond(cmd)
    return ""
