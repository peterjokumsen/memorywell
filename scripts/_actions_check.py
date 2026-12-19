"""Validate that GitHub Actions pins stay centralized in local actions.

Workflows and local composites may only reference local actions. External
actions are pinned either in .github/actions/pinned/ as thin SHA-pinned
wrappers or directly inside a grouped composite under .github/actions/setup/
(to avoid nesting two composites around actions with post steps). Each pinned
wrapper holds one upstream action, and each upstream action is pinned exactly
once. actions/checkout is the one exception: it must run before the repository
exists, so workflows may pin it directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

try:
    from ._log import error, step, success
except ImportError:
    from _log import error, step, success

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = Path(".github/workflows")
ACTIONS_DIR = Path(".github/actions")
PINNED_PREFIX = ".github/actions/pinned/"
SETUP_PREFIX = ".github/actions/setup/"
YAML_SUFFIXES = {".yml", ".yaml"}

USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*(?P<value>.*?)\s*$")
EXTERNAL_PIN_RE = re.compile(
    r"^(?P<action>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@(?P<sha>[0-9a-f]{40})"
    r"\s+#\s+v\d+(?:\.\d+)*$"
)


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    message: str


def _yaml_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.rglob("*") if path.is_file() and path.suffix in YAML_SUFFIXES
    )


def _uses_entries(path: Path):
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        match = USES_RE.match(line)
        if match:
            yield lineno, match.group("value").strip()


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_allowed_direct_checkout(rel: str, value: str) -> bool:
    """actions/checkout must run before local actions can be loaded."""
    if not rel.startswith(".github/workflows/"):
        return False
    match = EXTERNAL_PIN_RE.match(value)
    return bool(match and match.group("action") == "actions/checkout")


def find_violations(root: Path | None = None) -> list[Violation]:
    base = Path(root) if root is not None else ROOT
    files = _yaml_files(base / WORKFLOWS_DIR) + _yaml_files(base / ACTIONS_DIR)
    violations: list[Violation] = []
    pins: list[tuple[str, str, int]] = []

    for path in files:
        rel = _relative(path, base)
        entries = list(_uses_entries(path))
        if rel.startswith(PINNED_PREFIX):
            external = [(line, value) for line, value in entries if not value.startswith("./")]
            if len(external) != 1:
                violations.append(
                    Violation(
                        rel,
                        0,
                        "pinned wrapper must contain exactly one external uses:, "
                        f"found {len(external)}",
                    )
                )
            for lineno, value in external:
                match = EXTERNAL_PIN_RE.match(value)
                if not match:
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            f"external uses: must be <owner>/<repo>@<40-hex> # vX, got {value!r}",
                        )
                    )
                    continue
                pins.append((match.group("action"), rel, lineno))
            continue

        if rel.startswith(SETUP_PREFIX):
            for lineno, value in entries:
                if value.startswith("./"):
                    continue
                match = EXTERNAL_PIN_RE.match(value)
                if not match:
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            f"external uses: must be <owner>/<repo>@<40-hex> # vX, got {value!r}",
                        )
                    )
                    continue
                pins.append((match.group("action"), rel, lineno))
            continue

        for lineno, value in entries:
            if value.startswith("./") or _is_allowed_direct_checkout(rel, value):
                continue
            violations.append(
                Violation(
                    rel,
                    lineno,
                    "workflows and local composites may only use local actions "
                    "(./...), except workflows may pin actions/checkout directly; "
                    f"got {value!r}",
                )
            )

    by_action: dict[str, list[tuple[str, int]]] = {}
    for action, rel, lineno in pins:
        by_action.setdefault(action, []).append((rel, lineno))
    for action, locations in sorted(by_action.items()):
        if len(locations) != 1:
            where = ", ".join(f"{rel}:{lineno}" for rel, lineno in locations)
            violations.append(
                Violation(
                    locations[1][0],
                    locations[1][1],
                    f"upstream action {action} must be pinned in exactly one local "
                    f"action file, found at {where}",
                )
            )

    return violations


def check_actions(root: Path | None = None) -> int:
    step("check-actions: validating GitHub Action pins")
    violations = find_violations(root)
    if not violations:
        success("GitHub Actions pin check passed.")
        return 0
    for violation in violations:
        location = violation.path
        if violation.line:
            location = f"{location}:{violation.line}"
        error(f"{location}: {violation.message}")
    return 1
