from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from memwell_ci import affected_contracts, command_runner, graph_evaluator

ROOT = Path(__file__).resolve().parents[3]


class FakeNodeRunner:
    def __init__(
        self,
        payload: dict | None = None,
        *,
        code: int = 0,
        timed_out: bool = False,
        write_output: bool = True,
        raw_output: str | None = None,
    ) -> None:
        self.payload = payload
        self.code = code
        self.timed_out = timed_out
        self.write_output = write_output
        self.raw_output = raw_output
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []
        self.requests: list[dict] = []

    def __call__(self, command, env, timeout, cwd):
        self.calls.append(list(command))
        self.envs.append(dict(env))
        input_path = Path(command[command.index("--input") + 1])
        output_path = Path(command[command.index("--output") + 1])
        self.requests.append(json.loads(input_path.read_text(encoding="utf-8")))
        if self.write_output:
            if self.raw_output is not None:
                output_path.write_text(self.raw_output, encoding="utf-8")
            elif self.payload is not None:
                output_path.write_text(json.dumps(self.payload), encoding="utf-8")
        return command_runner.CommandResult(
            self.code,
            "stdout",
            "stderr detail" if self.code else "",
            timed_out=self.timed_out,
            duration_seconds=0.25,
        )


def valid_payload() -> dict:
    return {
        "schemaVersion": 1,
        "evaluator": {
            "name": "memwell-ci-nx-graph-evaluator",
            "version": 1,
            "nxVersion": "24.1.1",
        },
        "metrics": {
            "graphInitializationCount": 1,
            "nxSubprocessCount": 0,
            "graphInitializationMs": 42.5,
            "totalDurationMs": 60.0,
            "workspaceRoot": str(ROOT),
        },
        "workspace": {
            "projects": ["web"],
            "targetsByProject": {"web": ["build", "lint"]},
        },
        "operations": [
            {
                "kind": "contracts",
                "results": [
                    {
                        "id": "case",
                        "projects": ["web"],
                        "taskGraph": {
                            "tasks": [
                                {"id": "web:build", "project": "web", "target": "build"}
                            ],
                            "dependencies": [],
                            "continuousDependencies": [],
                        },
                        "durationMs": 1.5,
                        "error": None,
                    }
                ],
            }
        ],
    }


class GraphEvaluatorInvocationTests(unittest.TestCase):
    def test_success_writes_request_and_validates_metrics(self):
        runner = FakeNodeRunner(valid_payload())
        response = graph_evaluator.run_operations(
            [{"kind": "queries", "queries": []}],
            root=ROOT,
            timeout=10,
            env={"CUSTOM": "1"},
            runner=runner,
        )
        self.assertTrue(response.ok)
        self.assertEqual(response.graph_initialization_count, 1)
        self.assertEqual(response.nx_subprocess_count, 0)
        self.assertEqual(response.nx_version, "24.1.1")
        self.assertEqual(runner.requests[0]["protocolVersion"], 1)
        self.assertEqual(
            runner.requests[0]["workspaceRoot"], str(ROOT.resolve())
        )
        self.assertEqual(runner.envs[0]["NX_DAEMON"], "false")
        self.assertEqual(runner.envs[0]["NX_NO_CLOUD"], "true")
        self.assertEqual(runner.envs[0]["CUSTOM"], "1")
        self.assertEqual(
            response.operation_results("contracts")[0]["projects"], ["web"]
        )

    def test_fatal_timeout_missing_and_malformed_responses_fail_closed(self):
        cases = [
            FakeNodeRunner(
                {
                    "schemaVersion": 1,
                    "fatalError": "unsupported-nx-major: adapter expects 24.x",
                    "metrics": {"graphInitializationCount": 0, "nxSubprocessCount": 0},
                },
                code=1,
            ),
            FakeNodeRunner({"schemaVersion": 1}, code=0, timed_out=True),
            FakeNodeRunner(None, write_output=False),
            FakeNodeRunner(None, raw_output="{not-json"),
        ]
        for runner in cases:
            with self.subTest(runner=runner):
                response = graph_evaluator.run_operations(
                    [{"kind": "queries", "queries": []}],
                    root=ROOT,
                    timeout=10,
                    runner=runner,
                )
                self.assertFalse(response.ok)
                self.assertTrue(response.error)

    def test_response_contract_requires_one_graph_and_no_nx_subprocesses(self):
        bad_payloads = [
            {**valid_payload(), "schemaVersion": 2},
            {
                **valid_payload(),
                "metrics": {**valid_payload()["metrics"], "graphInitializationCount": 2},
            },
            {
                **valid_payload(),
                "metrics": {**valid_payload()["metrics"], "nxSubprocessCount": 1},
            },
            {
                key: value
                for key, value in valid_payload().items()
                if key != "metrics"
            },
            {
                key: value
                for key, value in valid_payload().items()
                if key != "evaluator"
            },
            {**valid_payload(), "operations": []},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload.get("schemaVersion")):
                response = graph_evaluator.run_operations(
                    [{"kind": "queries", "queries": []}],
                    root=ROOT,
                    timeout=10,
                    runner=FakeNodeRunner(payload),
                )
                self.assertFalse(response.ok)


class GraphEvaluatorCompatibilityTests(unittest.TestCase):
    @unittest.skipUnless(
        __import__("shutil").which("node") and graph_evaluator.EVALUATOR_TS.is_file(),
        "Node runtime is required for evaluator compatibility checks",
    )
    def test_incompatible_nx_major_and_missing_modules_fail_closed(self):
        cases = [
            ("25.0.0", "unsupported-nx-major"),
            ("24.1.1", "incompatible-nx-api"),
        ]
        for version, expected in cases:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "package.json").write_text('{"name":"fake"}', encoding="utf-8")
                nx_dir = root / "node_modules" / "nx"
                nx_dir.mkdir(parents=True)
                (nx_dir / "package.json").write_text(
                    json.dumps({"name": "nx", "version": version}),
                    encoding="utf-8",
                )
                response = graph_evaluator.run_operations(
                    [
                        {
                            "kind": "queries",
                            "queries": [
                                {"id": "full", "mode": "full"}
                            ],
                        }
                    ],
                    root=root,
                    timeout=20,
                )
                self.assertFalse(response.ok)
                self.assertIn(expected, response.error)


class EvaluatorContractTests(unittest.TestCase):
    def write_fixture(self, root: Path) -> Path:
        fixture = root / "fixture.json"
        fixture.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "cases": [
                        {
                            "id": "case",
                            "files": ["src/a.ts"],
                            "requiredProjects": ["web"],
                            "requiredTasks": [
                                {"project": "web", "target": "build"}
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return fixture

    def test_evaluator_mode_uses_response_without_cli_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self.write_fixture(root)
            runner = FakeNodeRunner(valid_payload())
            calls: list[list[str]] = []

            def forbidden_cli(*args, **kwargs):
                calls.append(list(args[0]))
                raise AssertionError("reference CLI runner must not be called")

            outcome = affected_contracts.run_contracts(
                fixture,
                root=root,
                tracked_files={"src/a.ts"},
                runner=forbidden_cli,
                engine="evaluator",
                evaluator=lambda operations, **kwargs: graph_evaluator.run_operations(
                    operations, runner=runner, **kwargs
                ),
            )
        self.assertTrue(outcome.passed, affected_contracts.render_outcome(outcome))
        self.assertEqual(outcome.engine, "evaluator")
        self.assertEqual(outcome.graph_initializations, 1)
        self.assertEqual(outcome.nx_subprocesses, 0)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(calls, [])
        self.assertIn("engine: evaluator", affected_contracts.render_outcome(outcome))

    def test_evaluator_errors_and_malformed_results_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = self.write_fixture(root)
            cases = [
                (
                    "fatal",
                    graph_evaluator.EvaluationResponse(
                        payload=None,
                        duration_seconds=0.1,
                        error="incompatible-nx-api: missing filterAffected",
                    ),
                ),
                (
                    "missing-workspace",
                    graph_evaluator.EvaluationResponse(
                        payload={
                            "schemaVersion": 1,
                            "metrics": {
                                "graphInitializationCount": 1,
                                "nxSubprocessCount": 0,
                            },
                            "evaluator": {"nxVersion": "24.1.1"},
                            "operations": [{"kind": "contracts", "results": []}],
                        },
                        duration_seconds=0.1,
                    ),
                ),
                (
                    "case-error",
                    graph_evaluator.EvaluationResponse(
                        payload={
                            **valid_payload(),
                            "operations": [
                                {
                                    "kind": "contracts",
                                    "results": [
                                        {
                                            "id": "case",
                                            "projects": None,
                                            "taskGraph": None,
                                            "durationMs": 1,
                                            "error": "native graph failure",
                                        }
                                    ],
                                }
                            ],
                        },
                        duration_seconds=0.1,
                        graph_initialization_count=1,
                    ),
                ),
                (
                    "malformed-graph",
                    graph_evaluator.EvaluationResponse(
                        payload={
                            **valid_payload(),
                            "operations": [
                                {
                                    "kind": "contracts",
                                    "results": [
                                        {
                                            "id": "case",
                                            "projects": ["web"],
                                            "taskGraph": {"tasks": "bad"},
                                            "durationMs": 1,
                                            "error": None,
                                        }
                                    ],
                                }
                            ],
                        },
                        duration_seconds=0.1,
                        graph_initialization_count=1,
                    ),
                ),
            ]
            for label, response in cases:
                with self.subTest(label=label):
                    outcome = affected_contracts.run_contracts(
                        fixture,
                        root=root,
                        tracked_files={"src/a.ts"},
                        engine="evaluator",
                        evaluator=lambda *args, _response=response, **kwargs: _response,
                    )
                    self.assertFalse(outcome.passed)
                    if outcome.results:
                        self.assertFalse(outcome.results[0].passed)
                    else:
                        self.assertTrue(outcome.errors)


if __name__ == "__main__":
    unittest.main()
