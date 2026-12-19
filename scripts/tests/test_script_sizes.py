"""Keep script files split: every Python module under scripts/ stays small.

Files still covered by open refactor issues are allowlisted with their issue
number; each refactor issue removes its own entry when it lands.
"""

from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
MAX_LINES = 500
EXCLUDED_DIRS = {"tests", ".venv", "__pycache__"}
ALLOWLIST = {
    "provision.py": 142,
    "publish.py": 144,
    "seed.py": 145,
}


def _script_files() -> list[Path]:
    files = []
    for path in sorted(SCRIPTS.rglob("*.py")):
        parts = path.relative_to(SCRIPTS).parts
        if EXCLUDED_DIRS.intersection(parts):
            continue
        files.append(path)
    return files


def _line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def test_script_files_stay_under_line_limit():
    oversized = {}
    for path in _script_files():
        rel = path.relative_to(SCRIPTS).as_posix()
        lines = _line_count(path)
        if lines > MAX_LINES and rel not in ALLOWLIST:
            oversized[rel] = lines
    assert not oversized, (
        f"Split these files (>{MAX_LINES} lines) or allowlist their refactor issue: {oversized}"
    )


def test_allowlist_entries_are_still_needed():
    stale = {}
    for rel, issue in ALLOWLIST.items():
        path = SCRIPTS / rel
        if not path.is_file():
            stale[rel] = f"missing - remove the #{issue} entry"
        elif _line_count(path) <= MAX_LINES:
            stale[rel] = f"only {_line_count(path)} lines - remove the #{issue} entry"
    assert not stale, f"Stale script-size allowlist entries: {stale}"
