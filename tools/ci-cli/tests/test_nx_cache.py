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
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
TASK_ID = "ci-cli:lint"


class NxCacheIndexRegressionTests(unittest.TestCase):
    def _run_lint(self, cache_dir: Path, data_dir: Path) -> tuple[str, str]:
        cache_dir.mkdir(parents=True, exist_ok=True)
        data_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        for key in (
            "NX_CLOUD_ACCESS_TOKEN",
            "NX_CLOUD_AUTH_TOKEN",
            "NX_DISABLE_NX_CACHE",
            "NX_PROJECT_GRAPH_CACHE_DIRECTORY",
            # An outer Nx fresh-validation run (--skip-nx-cache) exports this
            # to every child task; nested Nx invocations under test must still
            # exercise real local cache reads/writes.
            "NX_SKIP_NX_CACHE",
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
        cache_status = tasks[0].get("cacheStatus")
        task_hash = tasks[0].get("hash")
        self.assertIsInstance(cache_status, str, tasks[0])
        self.assertIsInstance(task_hash, str, tasks[0])
        return cache_status, task_hash

    def test_restored_outputs_need_workspace_data_cache_index_db(self):
        # Simulate the inherited environment of an outer fresh-validation Nx
        # run so the fixture's cache isolation stays covered on every run.
        inherited = {
            "NX_DISABLE_NX_CACHE": "true",
            "NX_SKIP_NX_CACHE": "true",
        }
        with mock.patch.dict(os.environ, inherited):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cold_cache = root / "cold-cache"
                cold_data = root / "cold-data"
                cold_status, cold_hash = self._run_lint(cold_cache, cold_data)
                self.assertEqual(cold_status, "cache-miss")
                index_files = sorted(cold_data.glob("*.db*"))
                self.assertTrue(
                    index_files, "Nx did not create a workspace-data cache index DB"
                )
                # Nx must use the workflow-pinned deterministic DB name, not the
                # host /etc/machine-id hash that differs across GitHub runners.
                self.assertTrue(
                    all(
                        name.startswith("ci-nx-cache-v6.db")
                        for name in (p.name for p in index_files)
                    ),
                    index_files,
                )

                # The restored index must actually carry this task's cache row.
                probe_data = root / "probe-data"
                probe_data.mkdir()
                for source in index_files:
                    shutil.copy2(source, probe_data / source.name)
                probe_db = probe_data / "ci-nx-cache-v6.db"
                self.assertTrue(probe_db.is_file(), index_files)
                with sqlite3.connect(probe_db) as connection:
                    index_rows = connection.execute(
                        "select hash, is_cache_entry from cache_outputs"
                    ).fetchall()
                self.assertIn((cold_hash, 1), index_rows)

                # Restoring only .nx/cache outputs on a fresh runner is not enough.
                outputs_only_cache = root / "outputs-only-cache"
                shutil.copytree(cold_cache, outputs_only_cache)
                outputs_only_status, outputs_only_hash = self._run_lint(
                    outputs_only_cache, root / "fresh-data-outputs-only"
                )
                self.assertEqual(outputs_only_status, "cache-miss")
                self.assertEqual(outputs_only_hash, cold_hash)

                # Restoring outputs plus the DB index yields a real local cache hit.
                indexed_cache = root / "indexed-cache"
                indexed_data = root / "indexed-data"
                shutil.copytree(cold_cache, indexed_cache)
                indexed_data.mkdir()
                for source in index_files:
                    shutil.copy2(source, indexed_data / source.name)
                indexed_status, indexed_hash = self._run_lint(
                    indexed_cache, indexed_data
                )
                self.assertEqual(indexed_status, "local-cache-hit")
                self.assertEqual(indexed_hash, cold_hash)


if __name__ == "__main__":
    unittest.main()
