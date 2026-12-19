"""Tests for the GitHub Actions pin centralization check."""

from pathlib import Path

from _actions_check import check_actions, find_violations

ROOT = Path(__file__).resolve().parent.parent.parent
SHA = "0123456789abcdef0123456789abcdef01234567"


def _write(root: Path, rel: str, content: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _workflow(uses: str) -> str:
    return f"jobs:\n  test:\n    steps:\n      - {uses}\n"


def _pin(action: str, ref: str = SHA, comment: str = "# v1") -> str:
    return f"uses: {action}@{ref} {comment}\n"


def _wrapper(pinned: str) -> str:
    return f"runs:\n  using: composite\n  steps:\n    - name: Run\n      {pinned}"


def test_repo_pins_are_centralized():
    assert find_violations(ROOT) == []
    assert check_actions(ROOT) == 0


def test_workflow_must_use_local_actions(tmp_path):
    _write(tmp_path, ".github/workflows/ci.yml", _workflow(f"uses: actions/setup-node@{SHA} # v6"))

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert violations[0].path == ".github/workflows/ci.yml"
    assert "may only use local actions" in violations[0].message


def test_workflow_allows_directly_pinned_checkout(tmp_path):
    _write(tmp_path, ".github/workflows/ci.yml", _workflow(f"uses: actions/checkout@{SHA} # v7"))

    assert find_violations(tmp_path) == []


def test_workflow_checkout_exception_requires_valid_pin(tmp_path):
    _write(tmp_path, ".github/workflows/ci.yml", _workflow("uses: actions/checkout@v7 # v7"))

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert "may only use local actions" in violations[0].message


def test_local_composite_cannot_use_direct_checkout(tmp_path):
    _write(
        tmp_path,
        ".github/actions/nx-affected/action.yml",
        _wrapper(f"uses: actions/checkout@{SHA} # v7\n"),
    )

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert "may only use local actions" in violations[0].message


def test_local_composite_must_use_local_actions(tmp_path):
    _write(
        tmp_path,
        ".github/actions/nx-affected/action.yml",
        _wrapper(f"uses: actions/setup-node@{SHA} # v6\n"),
    )

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert violations[0].path == ".github/actions/nx-affected/action.yml"


def test_setup_composite_may_pin_external_action(tmp_path):
    _write(
        tmp_path,
        ".github/actions/setup/node-pnpm/action.yml",
        _wrapper(_pin("actions/setup-node", comment="# v6")),
    )

    assert find_violations(tmp_path) == []


def test_setup_composite_rejects_unpinned_external_action(tmp_path):
    _write(
        tmp_path,
        ".github/actions/setup/node-pnpm/action.yml",
        _wrapper("uses: actions/setup-node@v6 # v6\n"),
    )

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert "must be <owner>/<repo>@<40-hex> # vX" in violations[0].message


def test_pinned_wrapper_allows_external_action(tmp_path):
    _write(
        tmp_path,
        ".github/actions/pinned/actions-cache/action.yml",
        _wrapper(_pin("actions/cache", comment="# v5")),
    )

    assert find_violations(tmp_path) == []


def test_pinned_wrapper_rejects_mutable_or_malformed_refs(tmp_path):
    cases = [
        "uses: actions/cache@v5 # v5\n",
        f"uses: actions/cache@{SHA}\n",
        f"uses: actions/cache@{SHA.upper()} # v5\n",
        f"uses: actions/cache@{SHA} # latest\n",
    ]
    for index, line in enumerate(cases):
        root = tmp_path / str(index)
        _write(
            root,
            ".github/actions/pinned/actions-cache/action.yml",
            _wrapper(line),
        )

        violations = find_violations(root)

        assert len(violations) == 1, line
        assert "must be <owner>/<repo>@<40-hex> # vX" in violations[0].message


def test_pinned_wrapper_requires_exactly_one_external_uses(tmp_path):
    zero = tmp_path / "zero"
    _write(
        zero,
        ".github/actions/pinned/actions-checkout/action.yml",
        _wrapper("uses: ./.github/actions/other\n"),
    )
    two = tmp_path / "two"
    _write(
        two,
        ".github/actions/pinned/combined/action.yml",
        "runs:\n  using: composite\n  steps:\n"
        f"    - {_pin('actions/checkout')}"
        f"    - {_pin('actions/cache')}",
    )

    zero_violations = find_violations(zero)
    two_violations = find_violations(two)

    assert len(zero_violations) == 1
    assert "exactly one external uses:" in zero_violations[0].message
    assert len(two_violations) == 1
    assert "exactly one external uses:" in two_violations[0].message


def test_upstream_action_must_pin_in_one_wrapper(tmp_path):
    _write(
        tmp_path,
        ".github/actions/pinned/actions-cache/action.yml",
        _wrapper(_pin("actions/cache")),
    )
    _write(
        tmp_path,
        ".github/actions/setup/cache-again/action.yml",
        _wrapper(_pin("actions/cache")),
    )

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert "must be pinned in exactly one local action file" in violations[0].message
    assert "actions/cache" in violations[0].message
