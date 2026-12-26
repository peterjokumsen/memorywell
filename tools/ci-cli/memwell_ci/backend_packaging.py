"""Deterministic Python backend dependency exports and artifact contract checks.

Host rules enforce pinned requirements from the committed uv workspace lock and
keep the shared Core package as a real wheel dependency during publish.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import hashlib
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
REQUIREMENTS = re.compile(r"^([A-Za-z0-9_.-]+)==([^\s;]+)(?:\s*;.*)?$")
PYTHON_VERSION = "3.11"
REQUIREMENTS_FILE_NAME = "requirements.txt"
PYPROJECT_FILE_NAME = "pyproject.toml"
HOSTS = {
    "bff": "memorywell-bff",
    "workers": "memorywell-workers",
}
WORKSPACE_PACKAGES = {
    "memorywell-backends",
    "memorywell-core",
    "memorywell-bff",
    "memorywell-workers",
}


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def load_lock(root: Path) -> dict:
    path = root / "backends" / "uv.lock"
    if not path.is_file():
        raise ValueError(f"Missing uv lockfile: {path}")
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _lock_packages(lock: dict) -> dict[str, dict]:
    return {
        normalize_name(package["name"]): package
        for package in lock.get("package", [])
        if isinstance(package, dict) and isinstance(package.get("name"), str)
    }


def _extra_dependency_names(
    dependency: dict, packages: dict[str, dict]
) -> list[str]:
    extra_map = packages.get(normalize_name(dependency["name"]), {}).get(
        "optional-dependencies", {}
    ) or {}
    names: list[str] = []
    for extra in dependency.get("extra", []) or []:
        for entry in extra_map.get(extra, []) or []:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                names.append(normalize_name(entry["name"]))
    return names


def _declared_dependencies(package: dict, packages: dict[str, dict]) -> list[str]:
    names: list[str] = []
    for dependency in package.get("dependencies", []) or []:
        if not isinstance(dependency, dict) or not isinstance(
            dependency.get("name"), str
        ):
            continue
        names.append(normalize_name(dependency["name"]))
        names.extend(_extra_dependency_names(dependency, packages))
    return names


def dependency_closure(lock: dict, host: str) -> dict[str, str]:
    package_name = HOSTS.get(host)
    if package_name is None:
        raise ValueError(f"Unknown host: {host}")
    packages = _lock_packages(lock)
    selected: dict[str, str] = {}
    pending = [normalize_name(package_name)]
    visited: set[str] = set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        package = packages.get(name)
        if package is None:
            raise ValueError(f"Lock package not found: {name}")
        if name not in WORKSPACE_PACKAGES:
            selected[name] = str(package.get("version", ""))
        pending.extend(_declared_dependencies(package, packages))
    return selected


def parse_requirements(path: Path) -> dict[str, tuple[str, str | None]]:
    result: dict[str, tuple[str, str | None]] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("-", "./", "/")) or " @ " in line or "://" in line:
            raise ValueError(f"Non-pinned requirement line in {path}: {line}")
        match = REQUIREMENTS.match(line)
        if match is None:
            raise ValueError(f"Requirement must be exact-pinned in {path}: {line}")
        normalized = normalize_name(match.group(1))
        if normalized in WORKSPACE_PACKAGES:
            raise ValueError(f"Workspace package leaked into requirements: {line}")
        if normalized in result:
            raise ValueError(f"Duplicate requirement in {path}: {line}")
        marker = line.split(";", 1)[1].strip() if ";" in line else None
        result[normalized] = (match.group(2), marker)
    return result


def validate_requirements(root: Path, host: str, path: Path | None = None) -> list[str]:
    problems: list[str] = []
    requirements_path = path or (root / "backends" / host / REQUIREMENTS_FILE_NAME)
    if not requirements_path.is_file():
        return [f"missing requirements file: {requirements_path}"]
    try:
        parsed = parse_requirements(requirements_path)
    except (OSError, ValueError) as error:
        return [str(error)]
    try:
        lock = load_lock(root)
        expected = dependency_closure(lock, host)
    except (OSError, ValueError) as error:
        return [str(error)]
    if set(parsed) != set(expected):
        missing = sorted(set(expected) - set(parsed))
        extra = sorted(set(parsed) - set(expected))
        problems.append(
            f"{requirements_path}: lock closure mismatch missing={missing} extra={extra}"
        )
    for name in sorted(set(parsed) & set(expected)):
        actual_version = parsed[name][0]
        if actual_version != expected[name]:
            problems.append(
                f"{requirements_path}: {name}=={actual_version} does not match "
                f"lock version {expected[name]}"
            )
    return problems


def export_requirements(root: Path, host: str) -> int:
    package = HOSTS.get(host)
    if package is None:
        print(f"ERROR: unknown host {host}", file=sys.stderr)
        return 1
    uv = shutil.which("uv")
    if uv is None:
        print("ERROR: uv is required to refresh requirements exports", file=sys.stderr)
        return 1
    workspace = root / "backends"
    completed = subprocess.run(
        [
            uv,
            "export",
            "--frozen",
            "--package",
            package,
            "--no-dev",
            "--no-hashes",
            "--no-emit-workspace",
            "--no-emit-project",
            "--no-header",
            "--no-annotate",
            "--format",
            "requirements-txt",
        ],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        print(f"ERROR: uv export failed: {completed.stderr.strip()}", file=sys.stderr)
        return 1
    lines = sorted(
        line.strip()
        for line in completed.stdout.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )
    destination = root / "backends" / host / REQUIREMENTS_FILE_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


def validate_host_runtime(root: Path) -> list[str]:
    problems: list[str] = []
    for path in (
        root / ".github" / "toolchains" / "python-version",
        root / "backends" / PYPROJECT_FILE_NAME,
        root / "backends" / "core" / PYPROJECT_FILE_NAME,
        root / "backends" / "bff" / PYPROJECT_FILE_NAME,
        root / "backends" / "workers" / PYPROJECT_FILE_NAME,
    ):
        if not path.is_file():
            problems.append(f"missing runtime project file: {path}")
    version_file = root / ".github" / "toolchains" / "python-version"
    if version_file.is_file():
        version = version_file.read_text(encoding="utf-8").strip()
        if version != PYTHON_VERSION:
            problems.append(
                f"python-version must be {PYTHON_VERSION} (found {version})"
            )
    for host in HOSTS:
        requirement_path = root / "backends" / host / REQUIREMENTS_FILE_NAME
        if requirement_path.is_file():
            digest = hashlib.sha256(requirement_path.read_bytes()).hexdigest()
            if not digest:
                problems.append(f"empty requirements digest for {host}")
        problems.extend(validate_requirements(root, host))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("export", "validate"))
    parser.add_argument("--host", choices=tuple(HOSTS), default="bff")
    parser.add_argument("--root", default=str(WORKSPACE_ROOT))
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = Path(args.root).resolve()
    if args.command == "export":
        return export_requirements(root, args.host)
    problems = validate_host_runtime(root)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print("Python backend requirements and runtime contract valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
