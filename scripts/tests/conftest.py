"""Shared pytest setup for scripts/tests.

Puts scripts/ on sys.path so `import seed` and `from fakes import ...` resolve
however pytest is invoked — from scripts/, from the repo root, or with a
rootdir above both.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
