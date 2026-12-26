"""Local Ruff/complexipy complexity gate for ci-cli.

SonarCloud S3776 remains the authoritative cognitive-complexity gate; this
command enforces calibrated local/Nx blocking limits and advisory targets.
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import json
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from .python_tools import (
    WORKSPACE_ROOT,
    ToolingError,
    verify_tool,
)

POLICY_RELATIVE = Path("tools/ci-cli/complexity.toml")
RUFF_METRICS = {
    "C901": "cyclomatic",
    "PLR0912": "branches",
    "PLR0915": "statements",
}
MAX_COMPLEXITY = "999999"


@dataclasses.dataclass(frozen=True)
class Policy:
    paths: tuple[str, ...]
    advisory_cognitive: int
    advisory_statements: int
    blocking_cognitive: int
    blocking_cyclomatic: int
    blocking_branches: int
    blocking_statements: int


@dataclasses.dataclass(frozen=True)
class Diagnostic:
    level: str
    path: str
    line: int
    function: str
    metric: str
    actual: int
    limit: int

    def render(self) -> str:
        return (
            f"{self.level} {self.path}:{self.line} {self.function} "
            f"{self.metric} actual={self.actual} limit={self.limit}"
        )


def _positive_int(data: dict[str, object], section: str, key: str) -> int:
    raw_section = data.get(section)
    if not isinstance(raw_section, dict):
        raise ToolingError(f"Complexity policy section [{section}] is missing")
    value = raw_section.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ToolingError(f"Complexity policy [{section}].{key} must be a positive integer")
    return value


def load_policy(root: Path, policy_path: Path | None = None) -> Policy:
    path = policy_path or (root / POLICY_RELATIVE)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ToolingError(f"Could not read complexity policy {path}: {error}") from error
    scope = data.get("scope") if isinstance(data, dict) else None
    paths = scope.get("paths") if isinstance(scope, dict) else None
    if (
        not isinstance(paths, list)
        or not paths
        or not all(isinstance(item, str) and item for item in paths)
    ):
        raise ToolingError("Complexity policy [scope].paths must be a non-empty string list")
    return Policy(
        paths=tuple(paths),
        advisory_cognitive=_positive_int(data, "advisory", "cognitive"),
        advisory_statements=_positive_int(data, "advisory", "statements"),
        blocking_cognitive=_positive_int(data, "blocking", "cognitive"),
        blocking_cyclomatic=_positive_int(data, "blocking", "cyclomatic"),
        blocking_branches=_positive_int(data, "blocking", "branches"),
        blocking_statements=_positive_int(data, "blocking", "statements"),
    )


def validate_syntax(root: Path) -> int:
    base = root / "tools" / "ci-cli"
    checked = 0
    for path in sorted(base.rglob("*.py")):
        relative_parts = path.relative_to(base).parts
        if any(part in {".venv", "__pycache__"} for part in relative_parts):
            continue
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as error:
            location = f"{path.relative_to(root)}:{error.lineno or 0}"
            raise ToolingError(f"Python syntax check failed at {location}: {error.msg}") from error
        except (OSError, UnicodeDecodeError) as error:
            raise ToolingError(f"Python syntax check could not read {path}: {error}") from error
        checked += 1
    return checked


def _relative_path(root: Path, raw_path: str) -> str:
    path = Path(raw_path)
    if not path.is_absolute():
        return path.as_posix()
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return raw_path


def _source_files(root: Path, relative: str) -> list[Path]:
    base = root / relative
    return sorted(base.rglob("*.py")) if base.is_dir() else [base]


def _collect_function_names(
    path: Path, names: dict[tuple[str, int], str]
) -> None:
    if not path.is_file() or "__pycache__" in path.parts:
        return
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return
    resolved = str(path.resolve())
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names[(resolved, node.lineno)] = node.name


def _function_names(root: Path, paths: tuple[str, ...]) -> dict[tuple[str, int], str]:
    names: dict[tuple[str, int], str] = {}
    for relative in paths:
        for path in _source_files(root, relative):
            _collect_function_names(path, names)
    return names


def _existing_scope(root: Path, policy: Policy) -> tuple[str, ...]:
    paths = tuple(path for path in policy.paths if (root / path).exists())
    return paths or policy.paths


def _ruff_command(root: Path, binary: str, policy: Policy) -> list[str]:
    return [
        binary,
        "check",
        "--no-cache",
        "--isolated",
        "--select",
        ",".join(RUFF_METRICS),
        "--config",
        f"lint.mccabe.max-complexity={policy.blocking_cyclomatic}",
        "--config",
        f"lint.pylint.max-branches={policy.blocking_branches}",
        "--config",
        f"lint.pylint.max-statements={policy.advisory_statements}",
        "--output-format",
        "json",
        *_existing_scope(root, policy),
    ]


def _classify_ruff(
    metric: str, actual: int, policy: Policy
) -> tuple[str, int] | None:
    if metric == "statements":
        if actual > policy.blocking_statements:
            return "BLOCKING", policy.blocking_statements
        if actual > policy.advisory_statements:
            return "ADVISORY", policy.advisory_statements
        return None
    if metric == "cyclomatic":
        return ("BLOCKING", policy.blocking_cyclomatic) if actual > policy.blocking_cyclomatic else None
    return ("BLOCKING", policy.blocking_branches) if actual > policy.blocking_branches else None


def _ruff_diagnostic(
    root: Path,
    item: object,
    names: dict[tuple[str, int], str],
    policy: Policy,
) -> Diagnostic | None:
    if not isinstance(item, dict):
        return None
    code = item.get("code")
    metric = RUFF_METRICS.get(code) if isinstance(code, str) else None
    if metric is None:
        return None
    location = item.get("location") if isinstance(item.get("location"), dict) else {}
    line = location.get("row")
    filename = item.get("filename")
    message = item.get("message") if isinstance(item.get("message"), str) else ""
    if not isinstance(line, int) or not isinstance(filename, str):
        return None
    match = re.search(r"\((\d+)\s*>", message)
    actual = int(match.group(1)) if match else 0
    classification = _classify_ruff(metric, actual, policy)
    if classification is None:
        return None
    level, limit = classification
    function = names.get((str(Path(filename).resolve()), line), "<unknown>")
    return Diagnostic(level, _relative_path(root, filename), line, function, metric, actual, limit)


def _run_ruff(
    root: Path, binary: str, policy: Policy
) -> list[Diagnostic]:
    try:
        completed = subprocess.run(
            _ruff_command(root, binary, policy),
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        raise ToolingError(f"Could not execute ruff: {error}") from error
    if completed.returncode not in {0, 1}:
        detail = (completed.stderr or completed.stdout).strip()
        raise ToolingError(f"ruff failed to analyze Python sources: {detail}")
    try:
        findings = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise ToolingError(f"ruff returned invalid JSON: {error}") from error
    if not isinstance(findings, list):
        raise ToolingError("ruff returned an unexpected JSON payload")
    names = _function_names(root, policy.paths)
    diagnostics = [
        diagnostic
        for item in findings
        if (diagnostic := _ruff_diagnostic(root, item, names, policy)) is not None
    ]
    return diagnostics


def _complexipy_command(
    root: Path, binary: str, policy: Policy, output_path: Path, cache_dir: Path
) -> list[str]:
    return [
        binary,
        "--max-complexity-allowed",
        MAX_COMPLEXITY,
        "--output-format",
        "json",
        "--output",
        str(output_path),
        "--cache-dir",
        str(cache_dir),
        *_existing_scope(root, policy),
    ]


def _complexipy_diagnostic(
    root: Path, item: object, policy: Policy
) -> Diagnostic | None:
    if not isinstance(item, dict):
        return None
    complexity = item.get("complexity")
    line = item.get("line_start")
    filename = item.get("path")
    function = item.get("function_name")
    if (
        not isinstance(complexity, int)
        or isinstance(complexity, bool)
        or not isinstance(line, int)
        or not isinstance(filename, str)
        or not isinstance(function, str)
    ):
        return None
    if complexity > policy.blocking_cognitive:
        level, limit = "BLOCKING", policy.blocking_cognitive
    elif complexity > policy.advisory_cognitive:
        level, limit = "ADVISORY", policy.advisory_cognitive
    else:
        return None
    return Diagnostic(
        level,
        _relative_path(root, filename),
        line,
        function,
        "cognitive",
        complexity,
        limit,
    )


def _run_complexipy(
    root: Path, binary: str, policy: Policy
) -> list[Diagnostic]:
    with tempfile.TemporaryDirectory(prefix="ci-cli-complexity-") as tmp:
        output_path = Path(tmp) / "complexipy.json"
        cache_dir = Path(tmp) / "cache"
        try:
            completed = subprocess.run(
                _complexipy_command(root, binary, policy, output_path, cache_dir),
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as error:
            raise ToolingError(f"Could not execute complexipy: {error}") from error
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()
            raise ToolingError(f"complexipy failed to analyze Python sources: {detail}")
        try:
            payload = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ToolingError(f"complexipy did not produce valid JSON: {error}") from error
    if not isinstance(payload, list):
        raise ToolingError("complexipy returned an unexpected JSON payload")
    return [
        diagnostic
        for item in payload
        if (diagnostic := _complexipy_diagnostic(root, item, policy)) is not None
    ]


def collect_diagnostics(
    root: Path,
    policy: Policy,
    *,
    ruff_binary: str,
    complexipy_binary: str,
) -> list[Diagnostic]:
    diagnostics = _run_ruff(root, ruff_binary, policy)
    diagnostics.extend(_run_complexipy(root, complexipy_binary, policy))
    return sorted(
        diagnostics,
        key=lambda item: (item.path, item.line, item.function, item.metric, item.level),
    )


def _print_result(diagnostics: list[Diagnostic]) -> int:
    for diagnostic in diagnostics:
        print(diagnostic.render())
    blocking = sum(1 for item in diagnostics if item.level == "BLOCKING")
    advisory = len(diagnostics) - blocking
    print(
        f"ci-cli Python complexity check: {blocking} blocking, {advisory} advisory "
        "(advisory limits: cognitive <=8, statements <=30; Sonar S3776 remains authoritative)."
    )
    if blocking:
        print(
            "BLOCKING complexity violations found; refactor the affected functions "
            "without suppressions or threshold changes (see docs/PYTHON_QUALITY.md).",
            file=sys.stderr,
        )
        return 1
    return 0


def run_lint(root: Path = WORKSPACE_ROOT) -> int:
    validate_syntax(root)
    policy = load_policy(root)
    ruff_binary = verify_tool(root, "ruff")
    complexipy_binary = verify_tool(root, "complexipy")
    diagnostics = collect_diagnostics(
        root,
        policy,
        ruff_binary=ruff_binary,
        complexipy_binary=complexipy_binary,
    )
    return _print_result(diagnostics)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="lint", choices=("lint",))
    parser.parse_args(argv)
    try:
        return run_lint()
    except ToolingError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
