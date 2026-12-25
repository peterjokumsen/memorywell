from __future__ import annotations

import io
import json
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from memwell_ci import cli, command_runner, sonar_plan

BASE = "a" * 40
HEAD = "b" * 40
OTHER = "c" * 40


def candidate_plan_payload(
    *,
    plan_status: str = "planned",
    scope_mode: str = "affected",
    validation_mode: str = "affected",
    validation_status: str = "planned",
    conservative: bool = False,
    has_dotnet: bool = False,
    affected_known: bool = True,
    base: str = BASE,
    cumulative_base: str = BASE,
    head: str = HEAD,
) -> dict:
    return {
        "schemaVersion": 1,
        "planStatus": plan_status,
        "scope": {
            "mode": scope_mode,
            "reason": "pr-cumulative",
            "base": base,
            "head": head,
            "incrementalBase": base,
            "cumulativeBase": cumulative_base,
            "validationMode": validation_mode,
            "validationReason": "pr-cumulative",
        },
        "affectedProjects": ["web-dashboard"],
        "affectedProjectCount": 1,
        "affectedProjectsKnown": affected_known,
        "validation": {
            "status": validation_status,
            "reason": "planned",
            "conservative": conservative,
            "hasTasks": True,
            "taskCount": 3,
            "projects": ["web-dashboard"],
            "platforms": ["platform:angular"],
            "targets": ["build", "test:coverage"],
            "hasDotnetTasks": has_dotnet,
            "hasBicepTasks": False,
            "needsPythonCoverage": False,
            "needsPythonLint": False,
            "diagnostic": "",
        },
        "e2e": {
            "web": {"applicable": True, "status": "applicable", "reason": "planned", "conservative": False, "taskCount": 1},
            "bff": {"applicable": False, "status": "not-applicable-no-tasks", "reason": "no-tasks", "conservative": False, "taskCount": 0},
        },
        "event": {"name": "pull_request", "ref": "refs/pull/395/merge"},
        "policy": {"mainCiE2eExcluded": False},
    }


def candidate_plan_payload_v2(
    *,
    plan_status: str = "planned",
    incremental_base: str = BASE,
    cumulative_base: str = BASE,
    head: str = HEAD,
    incremental_known: bool = True,
    cumulative_known: bool = True,
    incremental_has_dotnet: bool = False,
    cumulative_has_dotnet: bool = False,
    cumulative_status: str = "planned",
    cumulative_conservative: bool = False,
) -> dict:
    def validation(tasks: list[str], has_dotnet: bool, status: str, conservative: bool) -> dict:
        return {
            "status": status,
            "reason": "planned" if status == "planned" else "no-tasks",
            "conservative": conservative,
            "hasTasks": status == "planned",
            "taskCount": 2 if status == "planned" else 0,
            "projects": ["web-dashboard"],
            "platforms": [],
            "targets": tasks,
            "hasDotnetTasks": has_dotnet,
            "hasBicepTasks": False,
            "needsPythonCoverage": False,
            "needsPythonLint": False,
            "diagnostic": "",
        }
    return {
        "schemaVersion": 2,
        "planStatus": plan_status,
        "policy": {"mainCiE2eExcluded": False},
        "event": {"name": "pull_request", "ref": "refs/pull/395/merge"},
        "scope": {
            "head": head,
            "incremental": {
                "mode": "affected",
                "base": incremental_base,
                "head": head,
                "reason": "pr-incremental",
                "status": "planned",
            },
            "cumulative": {
                "mode": "affected",
                "base": cumulative_base,
                "head": head,
                "reason": "pr-cumulative",
                "status": cumulative_status,
            },
        },
        "incremental": {
            "affectedProjects": ["web-dashboard"],
            "affectedProjectCount": 1,
            "affectedProjectsKnown": incremental_known,
            "targets": ["lint", "build", "format:check"],
            "validation": validation(
                ["lint", "build", "format:check"], incremental_has_dotnet, "planned", False
            ),
            "e2e": {
                "web": {
                    "applicable": True,
                    "status": "applicable",
                    "reason": "planned",
                    "conservative": False,
                    "taskCount": 1,
                },
                "bff": {
                    "applicable": False,
                    "status": "not-applicable-no-tasks",
                    "reason": "no-tasks",
                    "conservative": False,
                    "taskCount": 0,
                },
            },
        },
        "cumulative": {
            "affectedProjects": ["web-dashboard"],
            "affectedProjectCount": 1,
            "affectedProjectsKnown": cumulative_known,
            "targets": ["test:coverage"],
            "validation": validation(
                ["test:coverage"],
                cumulative_has_dotnet,
                cumulative_status,
                cumulative_conservative,
            ),
            "hasDotnetTasks": cumulative_has_dotnet,
        },
        "comparison": {
            "available": True,
            "overlapProjectCount": 1,
            "cumulativeOnlyProjectCount": 0,
            "incrementalOnlyProjectCount": 0,
            "cumulativeOnlyProjects": [],
            "incrementalOnlyProjects": [],
        },
    }


class FakeGit:
    def __init__(
        self,
        paths: list[str] | None = None,
        *,
        result: command_runner.CommandResult | None = None,
    ) -> None:
        self.paths = paths or []
        self.result = result
        self.calls: list[list[str]] = []

    def __call__(self, command, env, timeout, cwd):
        self.calls.append(list(command))
        if self.result is not None:
            return self.result
        return command_runner.CommandResult(0, "\n".join(self.paths) + ("\n" if self.paths else ""))


def write_plan(root: Path, payload: object) -> Path:
    path = root / "ci-plan.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def run_plan(
    root: Path,
    payload: object,
    *,
    event_name: str = "pull_request",
    git: FakeGit | None = None,
) -> tuple[dict, FakeGit]:
    plan_path = write_plan(root, payload)
    runner = git or FakeGit([])
    decision = sonar_plan.build_sonar_plan(
        plan_path=plan_path,
        event_name=event_name,
        ref="refs/pull/395/merge",
        root=root,
        timeout=10,
        runner=runner,
    )
    return decision, runner


class SonarPlanClassificationTests(unittest.TestCase):
    def test_verified_no_dotnet_impact_is_eligible_but_retains_full_path(self):
        for changed in [
            "apps/web-dashboard/src/main.ts",
            "libs/ts-lib-api-client/src/bff-client.ts",
            "tools/memwell-cli/cmd/memwell/main.go",
            "tools/ci-cli/memwell_ci/reports.py",
            "infra/modules/storage.bicep",
            "docs/NX_WORKSPACE.md",
        ]:
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as tmp:
                decision, git = run_plan(
                    Path(tmp), candidate_plan_payload(), git=FakeGit([changed, "libs/web-lib-auth/src/auth.service.ts"])
                )
                self.assertEqual(decision["mode"], sonar_plan.MODE_FULL)
                self.assertEqual(decision["classification"], sonar_plan.CLASSIFICATION_NO_DOTNET_IMPACT)
                self.assertEqual(decision["reason"], sonar_plan.REASON_NO_DOTNET_ELIGIBLE)
                self.assertEqual(decision["fallbackReason"], sonar_plan.REASON_BUILD_FREE_UNPROVEN)
                self.assertTrue(decision["buildRequired"])
                self.assertTrue(decision["buildFreeEligible"])
                self.assertEqual(decision["scannerTool"], "dotnet-sonarscanner")
                self.assertEqual(decision["buildCommand"], sonar_plan.BUILD_COMMAND)
                self.assertEqual(len(git.calls), 1)
                self.assertEqual(git.calls[0][:5], ["git", "diff", "--name-only", "--no-renames", BASE])
                proof = decision["proof"]
                self.assertEqual(proof["candidatePlan"]["cumulativeBase"], BASE)
                self.assertEqual(proof["candidatePlan"]["head"], HEAD)
                self.assertEqual(proof["event"]["name"], "pull_request")
                self.assertEqual(proof["event"]["ref"], "refs/pull/395/merge")
                self.assertEqual(proof["changedFiles"]["status"], "available")
                self.assertEqual(proof["changedFiles"]["count"], 2)
                self.assertEqual(proof["changedFiles"]["matchedInputs"], [])
                self.assertFalse(proof["vendorConstraints"]["generalCliSupportsDotnet"])
                self.assertTrue(proof["vendorConstraints"]["dotnetScannerRequiresBuild"])
                self.assertFalse(proof["vendorConstraints"]["buildFreeEquivalentProven"])
                self.assertTrue(proof["vendorConstraints"]["supportedIncrementalCacheDefault"])

    def test_dotnet_tasks_select_full_path_without_git_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            decision, git = run_plan(
                Path(tmp), candidate_plan_payload(has_dotnet=True)
            )
            self.assertEqual(decision["classification"], sonar_plan.CLASSIFICATION_DOTNET_IMPACT)
            self.assertEqual(decision["reason"], sonar_plan.REASON_DOTNET_TASKS)
            self.assertEqual(decision["fallbackReason"], sonar_plan.REASON_DOTNET_TASKS)
            self.assertTrue(decision["buildRequired"])
            self.assertFalse(decision["buildFreeEligible"])
            self.assertEqual(git.calls, [])

    def test_shared_dotnet_and_scanner_inputs_are_conservative(self):
        cases = {
            "backends/core/Persistence/Deleted.cs": "dotnet-tree",
            "Directory.Build.props": "dotnet-config",
            "MemoryWell.slnx": "dotnet-config",
            "packages.lock.json": "dotnet-config",
            ".github/toolchains/dotnet-version": "ci-or-toolchain-config",
            ".github/workflows/ci.yml": "ci-or-toolchain-config",
            "sonar-project.properties": "scanner-config",
            "libs/ts-lib-api-types/src/generated.ts": "",
        }
        for changed, expected_category in cases.items():
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as tmp:
                decision, _ = run_plan(
                    Path(tmp), candidate_plan_payload(), git=FakeGit([changed])
                )
                if expected_category:
                    self.assertEqual(
                        decision["classification"],
                        sonar_plan.CLASSIFICATION_DOTNET_IMPACT,
                        changed,
                    )
                    self.assertEqual(decision["reason"], sonar_plan.REASON_SHARED_INPUT)
                    self.assertFalse(decision["buildFreeEligible"])
                    self.assertIn(changed, decision["proof"]["changedFiles"]["matchedInputs"])
                    self.assertIn(expected_category, decision["proof"]["changedFiles"]["categories"])
                else:
                    self.assertEqual(
                        decision["classification"],
                        sonar_plan.CLASSIFICATION_NO_DOTNET_IMPACT,
                        changed,
                    )
                    self.assertTrue(decision["buildFreeEligible"])

    def test_v2_plan_consumes_cumulative_scope_not_incremental(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = candidate_plan_payload_v2(
                incremental_base=OTHER,
                cumulative_base=BASE,
                incremental_has_dotnet=False,
                cumulative_has_dotnet=True,
            )
            decision, git = run_plan(Path(tmp), payload, git=FakeGit(["apps/web-dashboard/src/main.ts"]))
            self.assertEqual(decision["classification"], sonar_plan.CLASSIFICATION_DOTNET_IMPACT)
            self.assertEqual(decision["reason"], sonar_plan.REASON_DOTNET_TASKS)
            self.assertEqual(decision["proof"]["candidatePlan"]["cumulativeBase"], BASE)
            self.assertEqual(decision["proof"]["candidatePlan"]["incrementalBase"], OTHER)
            self.assertEqual(git.calls, [])

    def test_v2_plan_cumulative_git_diff_and_malformed_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            decision, git = run_plan(
                root,
                candidate_plan_payload_v2(),
                git=FakeGit(["apps/web-dashboard/src/main.ts"]),
            )
            self.assertEqual(
                decision["classification"],
                sonar_plan.CLASSIFICATION_NO_DOTNET_IMPACT,
            )
            self.assertEqual(git.calls[0][:5], ["git", "diff", "--name-only", "--no-renames", BASE])
            malformed = candidate_plan_payload_v2()
            del malformed["cumulative"]["validation"]
            bad, _ = run_plan(root, malformed)
            self.assertEqual(bad["classification"], sonar_plan.CLASSIFICATION_UNKNOWN)
            self.assertEqual(bad["reason"], sonar_plan.REASON_PLAN_INVALID)

    def test_stacked_cumulative_ancestor_dotnet_change_prevents_eligibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = candidate_plan_payload(
                has_dotnet=True, cumulative_base=OTHER, base=OTHER
            )
            decision, git = run_plan(Path(tmp), payload, git=FakeGit(["backends/core/Service.cs"]))
            self.assertEqual(decision["classification"], sonar_plan.CLASSIFICATION_DOTNET_IMPACT)
            self.assertEqual(decision["proof"]["candidatePlan"]["cumulativeBase"], OTHER)
            self.assertEqual(git.calls, [])

    def test_main_full_merge_group_and_full_plan_select_full_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            for event_name in ("push", "workflow_dispatch", "merge_group", "schedule"):
                decision, _ = run_plan(Path(tmp), candidate_plan_payload(), event_name=event_name)
                self.assertEqual(decision["classification"], sonar_plan.CLASSIFICATION_FULL_SCOPE)
                self.assertEqual(decision["reason"], sonar_plan.REASON_NON_PR_EVENT)
                self.assertFalse(decision["buildFreeEligible"])
            full_plan, _ = run_plan(Path(tmp), candidate_plan_payload(plan_status="full"))
            self.assertEqual(full_plan["reason"], sonar_plan.REASON_PLAN_FULL)
            full_scope, _ = run_plan(Path(tmp), candidate_plan_payload(scope_mode="full", validation_mode="full"))
            self.assertEqual(full_scope["classification"], sonar_plan.CLASSIFICATION_FULL_SCOPE)
            self.assertEqual(full_scope["reason"], sonar_plan.REASON_FULL_SCOPE)

    def test_conservative_unknown_and_malformed_plans_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [
                (candidate_plan_payload(plan_status="conservative"), sonar_plan.REASON_PLAN_CONSERVATIVE),
                (candidate_plan_payload(conservative=True), sonar_plan.REASON_PLAN_CONSERVATIVE),
                (candidate_plan_payload(affected_known=False), sonar_plan.REASON_AFFECTED_UNKNOWN),
                (candidate_plan_payload(validation_status="unknown"), sonar_plan.REASON_VALIDATION_UNKNOWN),
                ({"schemaVersion": 1}, sonar_plan.REASON_PLAN_INVALID),
            ]
            for payload, expected in cases:
                decision, _ = run_plan(root, payload)
                self.assertEqual(decision["classification"], sonar_plan.CLASSIFICATION_UNKNOWN)
                self.assertEqual(decision["reason"], expected)
                self.assertTrue(decision["buildRequired"])
                self.assertFalse(decision["buildFreeEligible"])

            missing = sonar_plan.build_sonar_plan(
                plan_path=root / "missing.json",
                event_name="pull_request",
                root=root,
                timeout=10,
                runner=FakeGit([]),
            )
            self.assertEqual(missing["classification"], sonar_plan.CLASSIFICATION_UNKNOWN)
            self.assertEqual(missing["reason"], sonar_plan.REASON_PLAN_UNAVAILABLE)
            self.assertEqual(missing["mode"], sonar_plan.MODE_UNKNOWN)
            self.assertTrue(missing["buildRequired"])

            malformed = root / "malformed.json"
            malformed.write_text("{not json", encoding="utf-8")
            bad = sonar_plan.build_sonar_plan(
                plan_path=malformed,
                event_name="pull_request",
                root=root,
                timeout=10,
                runner=FakeGit([]),
            )
            self.assertEqual(bad["reason"], sonar_plan.REASON_PLAN_INVALID)

    def test_git_range_and_diff_failures_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [
                (candidate_plan_payload(base="not-a-sha", cumulative_base="not-a-sha"), FakeGit([]), sonar_plan.REASON_GIT_RANGE),
                (candidate_plan_payload(base=HEAD, cumulative_base=HEAD), FakeGit([]), sonar_plan.REASON_GIT_RANGE),
                (
                    candidate_plan_payload(),
                    FakeGit(result=command_runner.CommandResult(1, "", "fatal: bad revision")),
                    sonar_plan.REASON_GIT_DIFF,
                ),
                (
                    candidate_plan_payload(),
                    FakeGit(result=command_runner.CommandResult(124, "", "", timed_out=True)),
                    sonar_plan.REASON_GIT_DIFF,
                ),
            ]
            for payload, git, expected in cases:
                decision, _ = run_plan(root, payload, git=git)
                self.assertEqual(decision["classification"], sonar_plan.CLASSIFICATION_UNKNOWN)
                self.assertEqual(decision["reason"], expected)
                self.assertEqual(decision["proof"]["changedFiles"]["status"], "unavailable")
                self.assertTrue(decision["buildRequired"])

    def test_proof_outputs_are_bounded_and_machine_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            many = [f"backends/core/File{i:02}.cs" for i in range(30)]
            decision, _ = run_plan(root, candidate_plan_payload(), git=FakeGit(many))
            changed = decision["proof"]["changedFiles"]
            self.assertEqual(len(changed["matchedInputs"]), sonar_plan.MAX_PROOF_PATHS)
            self.assertTrue(changed["matchedInputsTruncated"])
            lines = dict(
                line.split("=", 1)
                for line in sonar_plan.output_lines(decision, output_file="ci-reports/sonar-plan.json")
            )
            self.assertEqual(lines["scanner_mode"], sonar_plan.MODE_FULL)
            self.assertEqual(lines["classification"], sonar_plan.CLASSIFICATION_DOTNET_IMPACT)
            self.assertEqual(lines["build_required"], "true")
            self.assertEqual(lines["plan_file"], "ci-reports/sonar-plan.json")
            proof = json.loads(lines["proof"])
            self.assertEqual(proof["changedFiles"]["count"], 30)
            output = root / "sonar-plan.json"
            sonar_plan.write_decision(output, decision)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), decision)

    def test_cli_emits_job_outputs_and_artifact_for_full_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = write_plan(root, candidate_plan_payload())
            artifact = root / "sonar-plan.json"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = cli.main(
                    [
                        "sonar-plan",
                        "--plan-file",
                        str(plan_path),
                        "--event-name",
                        "push",
                        "--output",
                        str(artifact),
                    ]
                )
            self.assertEqual(code, 0)
            values = dict(
                line.split("=", 1) for line in buffer.getvalue().splitlines() if "=" in line
            )
            self.assertEqual(values["classification"], sonar_plan.CLASSIFICATION_FULL_SCOPE)
            self.assertEqual(values["build_required"], "true")
            self.assertTrue(artifact.is_file())

    def test_cli_keeps_github_output_machine_readable_for_no_dotnet_impact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            decision, _ = run_plan(
                root,
                candidate_plan_payload(),
                git=FakeGit(["apps/web-dashboard/src/main.ts"]),
            )
            self.assertEqual(
                decision["classification"], sonar_plan.CLASSIFICATION_NO_DOTNET_IMPACT
            )
            self.assertTrue(decision["buildFreeEligible"])
            artifact = root / "sonar-plan.json"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with mock.patch.object(sonar_plan, "build_sonar_plan", return_value=decision):
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    code = cli.main(
                        [
                            "sonar-plan",
                            "--plan-file",
                            str(root / "ci-plan.json"),
                            "--event-name",
                            "pull_request",
                            "--output",
                            str(artifact),
                        ]
                    )
            self.assertEqual(code, 0)
            lines = stdout.getvalue().splitlines()
            self.assertTrue(lines)
            self.assertTrue(all("=" in line and not line.startswith("::") for line in lines))
            values = dict(line.split("=", 1) for line in lines)
            self.assertEqual(values["build_free_eligible"], "true")
            self.assertEqual(values["plan_file"], str(artifact))
            self.assertIn("::notice::", stderr.getvalue())
            self.assertTrue(artifact.is_file())


class SonarScannerEvidenceTests(unittest.TestCase):
    def evidence_env(self, **overrides: str) -> dict[str, str]:
        decision, _ = self._sample_decision()
        lines = dict(line.split("=", 1) for line in sonar_plan.output_lines(decision))
        env = {
            "SONAR_SCANNER_MODE": lines["scanner_mode"],
            "SONAR_SCANNER_CLASSIFICATION": lines["classification"],
            "SONAR_SCANNER_REASON": lines["reason"],
            "SONAR_SCANNER_FALLBACK_REASON": lines["fallback_reason"],
            "SONAR_SCANNER_BUILD_REQUIRED": lines["build_required"],
            "SONAR_SCANNER_BUILD_FREE_ELIGIBLE": lines["build_free_eligible"],
            "SONAR_SCANNER_PROOF": lines["proof"],
        }
        env.update(overrides)
        return env

    def _sample_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            return run_plan(
                Path(tmp),
                candidate_plan_payload(),
                git=FakeGit(["apps/web-dashboard/src/main.ts"]),
            )

    def test_scanner_evidence_exposes_proof_and_fail_closed_defaults(self):
        eligible = sonar_plan.scanner_evidence(self.evidence_env())
        self.assertEqual(eligible["mode"], sonar_plan.MODE_FULL)
        self.assertEqual(eligible["classification"], sonar_plan.CLASSIFICATION_NO_DOTNET_IMPACT)
        self.assertTrue(eligible["buildRequired"])
        self.assertTrue(eligible["buildFreeEligible"])
        self.assertEqual(eligible["fallbackReason"], sonar_plan.REASON_BUILD_FREE_UNPROVEN)
        self.assertEqual(
            eligible["proof"]["changedFiles"]["matchedInputs"], []
        )

        missing = sonar_plan.scanner_evidence({})
        self.assertEqual(missing["mode"], sonar_plan.MODE_UNKNOWN)
        self.assertEqual(missing["classification"], sonar_plan.CLASSIFICATION_UNKNOWN)
        self.assertEqual(missing["reason"], "scanner-plan-unavailable")
        self.assertTrue(missing["buildRequired"])
        self.assertFalse(missing["buildFreeEligible"])
        self.assertEqual(
            missing["proof"]["changedFiles"]["status"], "unavailable"
        )

        forced = sonar_plan.scanner_evidence(
            self.evidence_env(
                SONAR_SCANNER_BUILD_REQUIRED="false",
                SONAR_SCANNER_BUILD_FREE_ELIGIBLE="true",
                SONAR_SCANNER_CLASSIFICATION=sonar_plan.CLASSIFICATION_DOTNET_IMPACT,
            )
        )
        self.assertTrue(forced["buildRequired"])
        self.assertFalse(forced["buildFreeEligible"])

        malformed = sonar_plan.scanner_evidence(
            self.evidence_env(SONAR_SCANNER_PROOF="{not json")
        )
        self.assertEqual(
            malformed["proof"]["changedFiles"]["status"], "unavailable"
        )
        self.assertFalse(malformed["proof"]["vendorConstraints"]["buildFreeEquivalentProven"])


if __name__ == "__main__":
    unittest.main()
