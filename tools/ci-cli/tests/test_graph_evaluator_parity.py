from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from memwell_ci import candidate_plan, graph_evaluator

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tools" / "ci-cli" / "tests" / "fixtures" / "affected-contracts.json"
NX_ENV = {**os.environ, "NX_NO_CLOUD": "true", "NX_DAEMON": "false"}


def run_git(*args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr or completed.stdout)
    return completed.stdout.strip()


def compact_edges(raw: object) -> list[tuple[str, str, str]]:
    edges: list[tuple[str, str, str]] = []
    if not isinstance(raw, dict):
        return edges
    for source, entries in raw.items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            target = entry.get("target") or entry.get("id")
            if isinstance(target, str) and target:
                edges.append(
                    (str(source), target, str(entry.get("type") or ""))
                )
    return sorted(edges)


def cli_projects(command_scope: list[str]) -> list[str]:
    completed = subprocess.run(
        [
            "pnpm",
            "exec",
            "nx",
            "show",
            "projects",
            "--affected",
            *command_scope,
            "--json",
        ],
        cwd=ROOT,
        env=NX_ENV,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    payload = json.loads(completed.stdout)
    if not isinstance(payload, list) or not all(
        isinstance(item, str) for item in payload
    ):
        raise AssertionError(f"unexpected nx show projects payload: {payload!r}")
    return sorted(payload)


def cli_task_graph(targets: list[str], command_scope: list[str]) -> dict:
    with tempfile.TemporaryDirectory(prefix="cli-graph-parity-") as tmp:
        graph_path = Path(tmp) / "graph.json"
        completed = subprocess.run(
            [
                "pnpm",
                "exec",
                "nx",
                "affected",
                "-t",
                *targets,
                *command_scope,
                f"--graph={graph_path}",
                "--skipSync",
            ],
            cwd=ROOT,
            env=NX_ENV,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if completed.returncode != 0:
            raise AssertionError(completed.stderr or completed.stdout)
        payload = json.loads(graph_path.read_text(encoding="utf-8"))
    tasks_section = payload.get("tasks", {})
    tasks = sorted(
        (
            str(item.get("id") or ""),
            str(item.get("target", {}).get("project") or ""),
            str(item.get("target", {}).get("target") or ""),
        )
        for item in tasks_section.get("tasks", {}).values()
        if isinstance(item, dict)
    )
    return {
        "tasks": tasks,
        "dependencies": compact_edges(tasks_section.get("dependencies")),
        "continuousDependencies": compact_edges(
            tasks_section.get("continuousDependencies")
        ),
    }


def evaluator_compact(result: dict) -> dict:
    task_graph = result.get("taskGraph")
    if not isinstance(task_graph, dict):
        return {"tasks": [], "dependencies": [], "continuousDependencies": []}
    tasks = sorted(
        (item["id"], item["project"], item["target"])
        for item in task_graph.get("tasks", [])
        if isinstance(item, dict)
    )
    return {
        "tasks": tasks,
        "dependencies": sorted(
            (item["source"], item["target"], item["type"])
            for item in task_graph.get("dependencies", [])
            if isinstance(item, dict)
        ),
        "continuousDependencies": sorted(
            (item["source"], item["target"], item["type"])
            for item in task_graph.get("continuousDependencies", [])
            if isinstance(item, dict)
        ),
    }


def command_scope(query: dict) -> list[str]:
    if "files" in query:
        return [f"--files={','.join(query['files'])}"]
    return [f"--base={query['base']}", f"--head={query['head']}"]


@unittest.skipUnless(
    shutil.which("node")
    and shutil.which("pnpm")
    and (ROOT / "node_modules" / "nx").exists(),
    "real Nx workspace and Node toolchain are required",
)
class GraphEvaluatorParityTests(unittest.TestCase):
    maxDiff = None

    def test_every_contract_case_matches_reference_cli_and_is_order_independent(self):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cases = [
            {
                "id": case["id"],
                "files": case["files"],
                "targets": sorted(
                    {task["target"] for task in case.get("requiredTasks", [])}
                ),
            }
            for case in payload["cases"]
        ]
        response = graph_evaluator.run_operations(
            [
                {"kind": "contracts", "cases": cases},
                {"kind": "contracts", "cases": list(reversed(cases))},
            ],
            root=ROOT,
            timeout=120,
        )
        self.assertTrue(response.ok, response.error)
        self.assertEqual(response.graph_initialization_count, 1)
        self.assertEqual(response.nx_subprocess_count, 0)
        operations = response.payload["operations"]
        forward = {item["id"]: item for item in operations[0]["results"]}
        reverse = {item["id"]: item for item in operations[1]["results"]}
        for case in cases:
            case_id = case["id"]
            with self.subTest(case=case_id):
                result = forward[case_id]
                self.assertIsNone(result["error"])
                self.assertEqual(
                    evaluator_compact(result),
                    evaluator_compact(reverse[case_id]),
                    f"{case_id} changed when case order changed",
                )
                scope = [f"--files={','.join(case['files'])}"]
                self.assertEqual(
                    sorted(result["projects"]), cli_projects(scope), case_id
                )
                if case["targets"]:
                    self.assertEqual(
                        evaluator_compact(result),
                        cli_task_graph(case["targets"], scope),
                        case_id,
                    )

    def test_extra_query_parity_deleted_renamed_root_empty_and_identical_ranges(self):
        head = run_git("rev-parse", "HEAD")
        queries = [
            {
                "id": "deleted-synthetic-file",
                "mode": "affected",
                "files": ["backends/core/memorywell_core/persistence/deleted_contract_file.py"],
                "targets": ["build"],
            },
            {
                "id": "root-package-json",
                "mode": "affected",
                "files": ["package.json"],
                "targets": ["lint"],
            },
            {
                "id": "identical-range",
                "mode": "affected",
                "base": head,
                "head": head,
                "targets": ["lint"],
            },
        ]
        for label, pattern in (("rename", "R"), ("delete", "D")):
            found = subprocess.run(
                [
                    "git",
                    "log",
                    "--all",
                    f"--diff-filter={pattern}",
                    "--format=%H",
                    "-n",
                    "1",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
            if not found:
                continue
            parent = subprocess.run(
                ["git", "rev-parse", f"{found}^"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            if parent.returncode == 0:
                queries.append(
                    {
                        "id": f"{label}-range",
                        "mode": "affected",
                        "base": parent.stdout.strip(),
                        "head": found,
                        "targets": ["lint"],
                    }
                )
        response = graph_evaluator.run_operations(
            [{"kind": "queries", "queries": queries}],
            root=ROOT,
            timeout=120,
        )
        self.assertTrue(response.ok, response.error)
        results = {item["id"]: item for item in response.operation_results("queries")}
        for query in queries:
            with self.subTest(query=query["id"]):
                result = results[query["id"]]
                self.assertIsNone(result["error"])
                scope = command_scope(query)
                self.assertEqual(
                    sorted(result["projects"]), cli_projects(scope), query["id"]
                )
                self.assertEqual(
                    evaluator_compact(result),
                    cli_task_graph(query["targets"], scope),
                    query["id"],
                )

    def test_candidate_incremental_cumulative_and_identical_scope_plans_match_cli(self):
        head = run_git("rev-parse", "HEAD")
        try:
            parent = run_git("rev-parse", "HEAD~1")
            grandparent = run_git("rev-parse", "HEAD~2")
        except RuntimeError:
            self.skipTest("repository needs at least three commits for stack parity")
        for label, incremental_base, cumulative_base in [
            ("distinct-stack", parent, grandparent),
            ("identical-root", parent, parent),
        ]:
            with self.subTest(label=label):
                resolved = {
                    "mode": "affected",
                    "reason": "pr-cumulative",
                    "base": cumulative_base,
                    "head": head,
                    "incremental_base": incremental_base,
                    "cumulative_base": cumulative_base,
                    "incremental_reason": "pr-incremental",
                    "cumulative_reason": "pr-cumulative",
                    "validation_mode": "affected",
                    "validation_reason": "pr-cumulative",
                }
                evaluator_plan = candidate_plan.build_candidate_plan(
                    event_name="pull_request",
                    base_sha=cumulative_base,
                    head_sha=head,
                    ref="refs/pull/413/merge",
                    timeout=120,
                    root=ROOT,
                    resolved_scope=resolved,
                    engine="evaluator",
                )
                cli_plan = candidate_plan.build_candidate_plan(
                    event_name="pull_request",
                    base_sha=cumulative_base,
                    head_sha=head,
                    ref="refs/pull/413/merge",
                    timeout=120,
                    root=ROOT,
                    resolved_scope=resolved,
                    engine="nx-cli",
                )
                self.assertEqual(evaluator_plan["evaluation"]["engine"], "evaluator")
                for plan in (evaluator_plan, cli_plan):
                    plan.pop("generatedAt", None)
                    plan.pop("evaluation", None)
                self.assertEqual(evaluator_plan, cli_plan, label)


if __name__ == "__main__":
    unittest.main()
