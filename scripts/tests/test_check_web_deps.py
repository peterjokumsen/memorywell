"""Tests for scripts/check_web_deps.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import check_web_deps


def _broken_symlink(path: Path, target: str = "/nonexistent/store/pkg") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    return path


def test_find_broken_symlinks_ignores_missing_apps_dir(tmp_path):
    assert check_web_deps.find_broken_symlinks(tmp_path / "missing") == []


def test_find_broken_symlinks_reports_only_broken_links(tmp_path):
    apps = tmp_path / "apps"
    real_file = apps / "web-shell" / "src" / "main.ts"
    real_file.parent.mkdir(parents=True)
    real_file.write_text("export {};\n")
    valid_link = real_file.parent / "valid-link.ts"
    valid_link.symlink_to(real_file)

    broken = _broken_symlink(apps / "web" / "node_modules" / "@testing-library" / "jest-dom")

    assert check_web_deps.find_broken_symlinks(apps) == [broken]


def test_main_succeeds_when_no_broken_symlinks(tmp_path, capsys):
    (tmp_path / "web-shell" / "src").mkdir(parents=True)

    assert check_web_deps.main(["--apps-dir", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_main_reports_broken_symlinks_with_remediation(tmp_path, capsys):
    broken = _broken_symlink(tmp_path / "web" / "node_modules" / "@testing-library" / "jest-dom")

    assert check_web_deps.main(["--apps-dir", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert str(broken) in captured.err
    assert "pnpm install" in captured.err
    assert "legacy" in captured.err
