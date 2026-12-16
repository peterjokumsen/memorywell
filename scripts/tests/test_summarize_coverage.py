from __future__ import annotations

import json

from summarize_coverage import discover, load_reports, render_markdown


def test_loads_cobertura_report(tmp_path):
    report = tmp_path / "coverage.cobertura.xml"
    report.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<coverage line-rate="0.5" branch-rate="0.25" lines-covered="5" lines-valid="10"
  branches-covered="1" branches-valid="4">
  <packages />
</coverage>
""",
        encoding="utf-8",
    )

    reports = load_reports([str(report)])

    assert len(reports) == 1
    assert reports[0].lines_covered == 5
    assert reports[0].lines_total == 10
    assert reports[0].branches_covered == 1
    assert reports[0].branches_total == 4


def test_loads_vitest_json_summary(tmp_path):
    coverage_dir = tmp_path / "web-shell" / "coverage"
    coverage_dir.mkdir(parents=True)
    report = coverage_dir / "coverage-summary.json"
    report.write_text(
        json.dumps(
            {
                "total": {
                    "lines": {"total": 20, "covered": 18, "pct": 90},
                    "branches": {"total": 4, "covered": 3, "pct": 75},
                }
            }
        ),
        encoding="utf-8",
    )

    reports = load_reports(discover([str(tmp_path)]))

    assert len(reports) == 1
    assert reports[0].name == "web-shell"
    assert reports[0].lines_covered == 18
    assert reports[0].lines_total == 20
    assert reports[0].branches_covered == 3
    assert reports[0].branches_total == 4


def test_render_markdown_includes_totals():
    from summarize_coverage import Report

    markdown = render_markdown(
        "Web",
        [
            Report("a", lines_covered=1, lines_total=2, branches_covered=1, branches_total=2),
            Report("b", lines_covered=3, lines_total=4, branches_covered=0, branches_total=2),
        ],
    )

    assert "### Web coverage" in markdown
    assert "| a | 1/2 | 50.0% | 1/2 | 50.0% |" in markdown
    assert "| **Total** | **4/6** | **66.7%** | **1/4** | **25.0%** |" in markdown


def test_render_markdown_empty():
    markdown = render_markdown("Scripts", [])
    assert "_No coverage reports found._" in markdown
