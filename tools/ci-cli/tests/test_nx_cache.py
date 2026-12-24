"""Regression test for cross-run Nx 24 task cache restore semantics.

Nx 24 stores task outputs under ``NX_CACHE_DIRECTORY`` but indexes them in a
SQLite ``cache_outputs`` DB under ``NX_WORKSPACE_DATA_DIRECTORY``. Restoring
only the output directory on a fresh runner therefore produces cache misses.
This test simulates a fresh runner using isolated temporary cache and
workspace-data directories and verifies both halves of that contract.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TASK_ID = "ci-cli:lint"


class NxCacheIndexRegressionTests(unittest.TestCase):
    def _run_lint(self, cache_dir: Path, data_dir: Path) -> str:
        cache_dir.mkdir(parents=True, exist_ok=True)
        data_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        for key in (
            "NX_CLOUD_ACCESS_TOKEN",
            "NX_CLOUD_AUTH_TOKEN",
            "NX_PROJECT_GRAPH_CACHE_DIRECTORY",
            "NX_DB_NAME",
            "NX_SKIP_NX_CACHE",
            "NX_DISABLE_NX_CACHE",
            "NX_DISABLE_REMOTE_CACHE",
            "NX_SKIP_REMOTE_CACHE",
        ):
            env.pop(key, None)
        env.update(
            {
                "NX_NO_CLOUD": "true",
                "NX_DAEMON": "false",
                "NX_CACHE_DIRECTORY": str(cache_dir),
                "NX_WORKSPACE_DATA_DIRECTORY": str(data_dir),
                "NX_DB_NAME": "ci-nx-cache",
                "NX_PARALLEL": "1",
            }
        )
        completed = subprocess.run(
            ["pnpm", "exec", "nx", "run", TASK_ID, "--skipSync"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            f"Nx lint failed:\n{completed.stdout[-2000:]}\n{completed.stderr[-2000:]}",
        )
        run_path = cache_dir / "run.json"
        self.assertTrue(run_path.is_file(), "Nx did not write cache/run.json")
        payload = json.loads(run_path.read_text(encoding="utf-8"))
        tasks = [
            item
            for item in payload.get("tasks", [])
            if isinstance(item, dict) and item.get("taskId") == TASK_ID
        ]
        self.assertEqual(len(tasks), 1, tasks)
        return str(tasks[0].get("cacheStatus"))

    def test_restored_outputs_need_workspace_data_cache_index_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cold_cache = root / "cold-cache"
            cold_data = root / "cold-data"
            self.assertEqual(self._run_lint(cold_cache, cold_data), "cache-miss")
            index_files = sorted(cold_data.glob("*.db*"))
            self.assertTrue(index_files, "Nx did not create a workspace-data cache index DB")
            # Nx must use the workflow-pinned deterministic DB name, not the
            # host /etc/machine-id hash that differs across GitHub runners.
            self.assertTrue(
                all(name.startswith("ci-nx-cache-v6.db") for name in (p.name for p in index_files)),
                index_files,
            )

            # Restoring only .nx/cache outputs on a fresh runner is not enough.
            outputs_only_cache = root / "outputs-only-cache"
            shutil.copytree(cold_cache, outputs_only_cache)
            self.assertEqual(
                self._run_lint(outputs_only_cache, root / "fresh-data-outputs-only"),
                "cache-miss",
            )

            # Restoring outputs plus the DB index yields a real local cache hit.
            indexed_cache = root / "indexed-cache"
            indexed_data = root / "indexed-data"
            shutil.copytree(cold_cache, indexed_cache)
            indexed_data.mkdir()
            for source in index_files:
                shutil.copy2(source, indexed_data / source.name)
            self.assertEqual(
                self._run_lint(indexed_cache, indexed_data), "local-cache-hit"
            )


if __name__ == "__main__":
    unittest.main()
