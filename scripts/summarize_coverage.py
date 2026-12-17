#!/usr/bin/env python3
"""Summarize coverage reports as a GitHub-flavored Markdown table.

Reads Cobertura XML, Istanbul/Vitest JSON summary, and LCOV files.
Prints a Markdown table to stdout. Intended for $GITHUB_STEP_SUMMARY.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass


@dataclass
class Report:
    name: str
    lines_covered: int
    lines_total: int
    branches_covered: int | None = None
    branches_total: int | None = None

    @property
    def line_pct(self) -> float | None:
        return pct(self.lines_covered, self.lines_total)

    @property
    def branch_pct(self) -> float | None:
        if self.branches_total is None or self.branches_covered is None:
            return None
        return pct(self.branches_covered, self.branches_total)


def pct(covered: int, total: int) -> float | None:
    if total <= 0:
        return None
    return covered / total * 100


def fmt_pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.1f}%"


def fmt_fraction(covered: int | None, total: int | None) -> str:
    if covered is None or total is None or total <= 0:
        return "n/a"
    return f"{covered}/{total}"


def _has_traversal(path: str) -> bool:
    """Reject inputs that try to escape via ``..`` or NUL bytes."""
    if "\x00" in path:
        return True
    for part in path.replace("\\", "/").split("/"):
        if part == "..":
            return True
    return False


def _base_dir_for(raw: str) -> str:
    """Base directory used to contain resolved paths for an input.

    A directory input is contained within itself; a file input is contained
    within its parent directory. Relative inputs with no parent fall back to
    the current working directory.
    """
    if os.path.isdir(raw) and not os.path.islink(raw):
        return raw
    parent = os.path.dirname(raw)
    if parent:
        return parent
    return os.getcwd()


def _safe_path(path: str, base_dir: str) -> bool:
    """Resolve a path canonically and ensure it stays within base_dir."""
    try:
        resolved = os.path.realpath(path)
        base = os.path.realpath(base_dir)
    except (OSError, ValueError):
        return False
    if resolved == base:
        return True
    return resolved.startswith(base + os.sep)


def discover(inputs: list[str]) -> list[str]:
    files: list[str] = []
    for raw in inputs:
        if _has_traversal(raw):
            continue
        base_dir = _base_dir_for(raw)
        matches = glob.glob(raw, recursive=True)
        candidates = matches if matches else [raw]
        for path in candidates:
            if _has_traversal(path):
                continue
            if not _safe_path(path, base_dir):
                continue
            if os.path.isdir(path) and not os.path.islink(path):
                # Use discover itself for directories so containment is
                # re-evaluated per directory and traversal checks stay uniform.
                try:
                    children = sorted(os.listdir(path))
                except OSError:
                    children = []
                child_paths = [os.path.join(path, name) for name in children]
                files.extend(discover(child_paths))
            elif os.path.isfile(path):
                files.append(path)
    # de-dupe while preserving order
    seen: set[str] = set()
    out: list[str] = []
    for path in files:
        norm = os.path.normpath(path)
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def parse_cobertura(path: str) -> Report | None:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return None
    if root.tag != "coverage":
        return None
    lines_valid = root.attrib.get("lines-valid")
    lines_covered = root.attrib.get("lines-covered")
    if lines_valid is None or lines_covered is None:
        # Python coverage xml uses line-rate only sometimes; compute from packages if needed.
        lines = root.findall(".//line")
        if not lines:
            return None
        lines_total = len(lines)
        lines_hit = sum(1 for line in lines if int(line.attrib.get("hits", "0")) > 0)
        branches_total = sum(1 for line in lines if line.attrib.get("branch") == "true")
        branches_hit = sum(
            1
            for line in lines
            if line.attrib.get("branch") == "true"
            and _branch_covered(line.attrib.get("condition-coverage", ""))
        )
        return Report(
            _name_for(path),
            lines_hit,
            lines_total,
            branches_hit or None,
            branches_total or None,
        )

    lv = int(float(lines_valid))
    lc = int(float(lines_covered))
    bv = root.attrib.get("branches-valid")
    bc = root.attrib.get("branches-covered")
    branches_total = int(float(bv)) if bv is not None else None
    branches_covered = int(float(bc)) if bc is not None else None
    return Report(_name_for(path), lc, lv, branches_covered, branches_total)


def _branch_covered(condition_coverage: str) -> bool:
    # Format: "50% (1/2)"
    if "(" in condition_coverage and "/" in condition_coverage:
        inside = condition_coverage.split("(", 1)[1].split(")", 1)[0]
        covered, total = inside.split("/", 1)
        try:
            return int(covered) > 0 and int(covered) >= int(total)
        except ValueError:
            return False
    return False


def parse_json_summary(path: str) -> Report | None:
    try:
        data = json.load(open(path))
    except (OSError, json.JSONDecodeError):
        return None
    total = data.get("total")
    if not isinstance(total, dict):
        return None
    lines = total.get("lines")
    if not isinstance(lines, dict) or "covered" not in lines or "total" not in lines:
        return None
    branches = total.get("branches") if isinstance(total.get("branches"), dict) else {}
    bc = branches.get("covered") if isinstance(branches.get("covered"), int) else None
    bt = branches.get("total") if isinstance(branches.get("total"), int) else None
    return Report(_name_for(path), int(lines["covered"]), int(lines["total"]), bc, bt)


def parse_lcov(path: str) -> Report | None:
    try:
        text = open(path).read()
    except OSError:
        return None
    if "LF:" not in text:
        return None
    lf = lh = brf = brh = 0
    found = False
    for line in text.splitlines():
        if line.startswith("LF:"):
            lf += int(line[3:])
            found = True
        elif line.startswith("LH:"):
            lh += int(line[3:])
            found = True
        elif line.startswith("BRF:"):
            brf += int(line[4:])
            found = True
        elif line.startswith("BRH:"):
            brh += int(line[4:])
            found = True
    if not found:
        return None
    return Report(_name_for(path), lh, lf, brh if brf else None, brf if brf else None)


def _name_for(path: str) -> str:
    norm = path.replace("\\", "/")
    # Common layouts
    if "/TestResults/" in norm:
        prefix = norm.split("/TestResults/", 1)[0].rstrip("/")
        parts = prefix.split("/")
        # backends/api/tests -> MemoryWell.Api.Tests style fallback to api
        if len(parts) >= 2 and parts[-1] == "tests":
            return parts[-2]
        return parts[-1] if parts else prefix
    if "/coverage/" in norm:
        prefix = norm.split("/coverage/", 1)[0]
        name = prefix.rstrip("/").split("/")[-1]
        if name:
            return name
    base = os.path.basename(norm)
    parent = os.path.basename(os.path.dirname(norm))
    if base in {"coverage.cobertura.xml", "coverage.xml", "lcov.info", "coverage-summary.json"}:
        if parent and parent not in {"coverage", "TestResults"}:
            return parent
    return parent or base


def load_reports(paths: list[str]) -> list[Report]:
    reports: list[Report] = []
    seen: set[tuple[str, str, int, int, object, object]] = set()
    for path in paths:
        name = os.path.basename(path)
        report = None
        if name.endswith(".xml") and "coverage" in name.lower():
            report = parse_cobertura(path)
        elif name == "coverage-summary.json":
            report = parse_json_summary(path)
        elif name == "lcov.info":
            report = parse_lcov(path)
        if report is None:
            continue
        key = (
            report.name,
            path,
            report.lines_covered,
            report.lines_total,
            report.branches_covered,
            report.branches_total,
        )
        if key in seen:
            continue
        seen.add(key)
        reports.append(report)
    # prefer json-summary/lcov over cobertura duplicates? no, different formats.
    # de-dupe by (name, lines_total, lines_covered, branches_total, branches_covered)
    deduped: list[Report] = []
    seen2: set[tuple] = set()
    for r in reports:
        k = (r.name, r.lines_covered, r.lines_total, r.branches_covered, r.branches_total)
        if k in seen2:
            continue
        seen2.add(k)
        deduped.append(r)
    deduped.sort(key=lambda r: r.name.lower())
    return deduped


def render_markdown(label: str, reports: list[Report]) -> str:
    lines: list[str] = []
    lines.append(f"### {label} coverage")
    if not reports:
        lines.append("")
        lines.append("_No coverage reports found._")
        lines.append("")
        return "\n".join(lines)

    total_lines_covered = sum(r.lines_covered for r in reports)
    total_lines = sum(r.lines_total for r in reports)
    total_branches_covered = sum(r.branches_covered or 0 for r in reports)
    total_branches = sum(r.branches_total or 0 for r in reports)
    has_branches = any(r.branches_total for r in reports)

    lines.append("")
    lines.append("| Project | Lines | Line % | Branches | Branch % |")
    lines.append("|---|---:|---:|---:|---:|")
    for r in reports:
        lines.append(
            f"| {r.name} | {fmt_fraction(r.lines_covered, r.lines_total)} | "
            f"{fmt_pct(r.line_pct)} | "
            f"{fmt_fraction(r.branches_covered, r.branches_total)} | {fmt_pct(r.branch_pct)} |"
        )
    if len(reports) > 1:
        total_line_pct = fmt_pct(pct(total_lines_covered, total_lines))
        total_branch_frac = (
            fmt_fraction(total_branches_covered, total_branches) if has_branches else "n/a"
        )
        total_branch_pct = (
            fmt_pct(pct(total_branches_covered, total_branches)) if has_branches else "n/a"
        )
        lines.append(
            f"| **Total** | **{fmt_fraction(total_lines_covered, total_lines)}** | "
            f"**{total_line_pct}** | **{total_branch_frac}** | **{total_branch_pct}** |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="Coverage files, directories, or glob patterns")
    parser.add_argument("--label", default="Test", help="Label shown in the summary heading")
    args = parser.parse_args(argv)

    files = discover(args.paths)
    reports = load_reports(files)
    sys.stdout.write(render_markdown(args.label, reports))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
