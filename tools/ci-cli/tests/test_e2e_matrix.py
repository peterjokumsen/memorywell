from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memwell_ci import candidate_plan, e2e_matrix, preflight
from tests.test_candidate_plan import (
    CUMULATIVE,
    HEAD,
    INCREMENTAL,
    FakePlanNx,
    build_plan,
    output_map,
)

SHA = "a" * 40
RUN_ID = "123456"
RUN_ATTEMPT = "2"


def outcome(
    projects: list[str],
    *,
    platform: str = "angular",
    conservative: bool = False,
    reason: str = "planned",
) -> preflight.PlanOutcome:
    return preflight.PlanOutcome(
        mode="affected" if not conservative else "affected",
        has_tasks=bool(projects) or conservative,
        conservative=conservative,
        reason=reason,
        task_count=len(projects),
        projects=tuple(projects),
        e2e_projects=tuple(sorted(set(projects))),
        project_platforms=tuple((project, platform) for project in sorted(set(projects))),
    )


class E2eMatrixTests(unittest.TestCase):
    def test_deterministic_manifest_and_matrix_for_selected_projects(self):
        bundle = e2e_matrix.matrix_from_outcome(
            outcome(["web-shell", "web-dashboard"]),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
            run_id=RUN_ID,
            run_attempt=RUN_ATTEMPT,
            capture_screenshots=True,
        )
        self.assertEqual(bundle.manifest["status"], "planned")
        self.assertEqual(
            bundle.manifest["expectedProjects"], ["web-dashboard", "web-shell"]
        )
        self.assertEqual(bundle.manifest["expectedProjectCount"], 2)
        self.assertEqual(bundle.manifest["candidate"], HEAD)
        self.assertEqual(bundle.manifest["mode"], "affected")
        self.assertEqual(bundle.manifest["base"], INCREMENTAL)
        self.assertEqual(bundle.manifest["runId"], RUN_ID)
        self.assertEqual(bundle.manifest["runAttempt"], RUN_ATTEMPT)
        self.assertTrue(bundle.manifest["captureScreenshots"])
        self.assertEqual(
            bundle.manifest["toolchain"],
            ["node", "install-node-deps", "go", "playwright"],
        )
        self.assertEqual(
            [entry["project"] for entry in bundle.matrix["include"]],
            ["web-dashboard", "web-shell"],
        )
        self.assertEqual(
            bundle.matrix["include"][0],
            {
                "id": "web:web-dashboard",
                "suite": "web",
                "platform": "angular",
                "project": "web-dashboard",
                "target": "e2e",
                "artifactKey": "web-dashboard",
                "toolchain": "node,install-node-deps,go,playwright",
            },
        )
        self.assertEqual(
            e2e_matrix.validate_matrix_payload(
                bundle.manifest,
                bundle.matrix,
                expected_suite="web",
                expected_platform="angular",
                expected_candidate=HEAD,
                expected_run_id=RUN_ID,
                expected_run_attempt=RUN_ATTEMPT,
            ),
            [],
        )

    def test_bff_matrix_uses_minimal_dotnet_functions_toolchain(self):
        bundle = e2e_matrix.matrix_from_outcome(
            outcome(["backends-bff"], platform="dotnet"),
            suite="bff",
            platform="dotnet",
            mode="full",
            base="",
            head=HEAD,
            reason="nightly-full-inventory",
            capture_screenshots=False,
        )
        self.assertEqual(bundle.manifest["status"], "planned")
        self.assertEqual(
            bundle.manifest["toolchain"],
            [
                "node",
                "install-node-deps",
                "dotnet",
                "restore-dotnet",
                "go",
                "functions",
            ],
        )
        self.assertEqual(
            bundle.matrix["include"][0]["toolchain"],
            "node,install-node-deps,dotnet,restore-dotnet,go,functions",
        )

    def test_empty_and_conservative_plans_never_schedule_dummy_projects(self):
        empty = e2e_matrix.matrix_from_outcome(
            outcome([], reason="no-tasks"),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
        )
        self.assertEqual(empty.manifest["status"], "empty")
        self.assertEqual(empty.manifest["expectedProjects"], [])
        self.assertEqual(empty.matrix, {"include": []})
        self.assertIn("has_web_e2e=false", e2e_matrix.bundle_output_lines("web", empty))

        conservative = e2e_matrix.matrix_from_outcome(
            outcome([], conservative=True, reason="plan-failed"),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
        )
        self.assertEqual(conservative.manifest["status"], "conservative")
        self.assertEqual(conservative.matrix, {"include": []})
        self.assertIn(
            "has_web_e2e=true",
            e2e_matrix.bundle_output_lines("web", conservative),
        )

    def test_policy_exclusion_is_explicit_not_applicable(self):
        bundle = e2e_matrix.matrix_from_outcome(
            outcome(["web-dashboard"]),
            suite="web",
            platform="angular",
            mode="full",
            base="",
            head=HEAD,
            reason="main-ci-e2e-excluded",
            policy_excluded=True,
        )
        self.assertEqual(bundle.manifest["status"], "not-applicable")
        self.assertEqual(bundle.manifest["reason"], "main-ci-e2e-excluded")
        self.assertEqual(bundle.matrix["include"], [])

    def test_invalid_project_identity_unknown_platform_and_duplicates_fallback(self):
        bad_name = e2e_matrix.matrix_from_outcome(
            outcome(["../web-dashboard"]),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
        )
        self.assertEqual(bad_name.manifest["status"], "conservative")
        self.assertEqual(bad_name.matrix["include"], [])

        wrong_platform = e2e_matrix.matrix_from_outcome(
            outcome(["backends-bff"], platform="dotnet"),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
        )
        self.assertEqual(wrong_platform.manifest["status"], "conservative")
        self.assertEqual(wrong_platform.manifest["reason"], "invalid-project-platform")

        duplicate = e2e_matrix.build_matrix_bundle(
            suite="web",
            platform="angular",
            projects=["web-dashboard", "web-dashboard"],
            status="planned",
            reason="pr-incremental",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
        )
        self.assertEqual(duplicate.manifest["status"], "conservative")
        self.assertEqual(duplicate.matrix["include"], [])

    def test_matrix_output_is_bounded_and_truncation_falls_back(self):
        projects = [f"project-{index:02d}" for index in range(60)]
        bundle = e2e_matrix.build_matrix_bundle(
            suite="web",
            platform="angular",
            projects=projects,
            status="planned",
            reason="pr-incremental",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
        )
        self.assertEqual(bundle.manifest["status"], "conservative")
        self.assertEqual(bundle.manifest["reason"], "matrix-output-bound-exceeded")
        self.assertTrue(bundle.manifest["truncated"])
        self.assertEqual(bundle.matrix["include"], [])

    def test_validation_rejects_duplicate_unknown_mismatch_and_extra_fields(self):
        bundle = e2e_matrix.matrix_from_outcome(
            outcome(["web-dashboard", "web-shell"]),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
            run_id=RUN_ID,
            run_attempt=RUN_ATTEMPT,
        )
        manifest = json.loads(json.dumps(bundle.manifest))
        matrix = json.loads(json.dumps(bundle.matrix))

        mismatch = dict(manifest)
        mismatch["candidate"] = "b" * 40
        self.assertTrue(
            e2e_matrix.validate_matrix_payload(
                mismatch, matrix, expected_candidate=HEAD
            )
        )

        duplicate = json.loads(json.dumps(bundle.matrix))
        duplicate["include"].append(duplicate["include"][0])
        self.assertTrue(
            e2e_matrix.validate_matrix_payload(manifest, duplicate)
        )

        unknown = json.loads(json.dumps(bundle.matrix))
        unknown["include"][0]["project"] = "unknown-project"
        self.assertTrue(e2e_matrix.validate_matrix_payload(manifest, unknown))

        injected = json.loads(json.dumps(bundle.matrix))
        injected["include"][0]["extra"] = "x"
        self.assertTrue(e2e_matrix.validate_matrix_payload(manifest, injected))

        bad_manifest = dict(manifest)
        bad_manifest["status"] = "invalid"
        self.assertTrue(
            e2e_matrix.validate_matrix_payload(bad_manifest, matrix)
        )
        self.assertTrue(e2e_matrix.validate_matrix_payload("{bad", matrix))

        run_mismatch = e2e_matrix.validate_matrix_payload(
            manifest, matrix, expected_run_attempt="9"
        )
        self.assertIn("manifest runAttempt mismatch", run_mismatch)

    def test_validation_accepts_conservative_serial_fallback_manifest(self):
        bundle = e2e_matrix.matrix_from_outcome(
            preflight.PlanOutcome(
                mode="affected",
                has_tasks=True,
                conservative=True,
                reason="plan-failed",
                task_count=0,
            ),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
        )
        self.assertEqual(
            e2e_matrix.validate_matrix_payload(bundle.manifest, bundle.matrix), []
        )

    def test_validate_results_requires_exact_evidence_and_junit(self):
        bundle = e2e_matrix.matrix_from_outcome(
            outcome(["web-dashboard"]),
            suite="web",
            platform="angular",
            mode="affected",
            base=INCREMENTAL,
            head=HEAD,
            reason="pr-incremental",
            run_id=RUN_ID,
            run_attempt=RUN_ATTEMPT,
        )
        manifest = bundle.manifest
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence_dir = root / "ci-reports" / "e2e-evidence"
            evidence_path = evidence_dir / "web" / "web-dashboard.json"
            evidence_path.parent.mkdir(parents=True)
            evidence = e2e_matrix.project_evidence_document(
                suite="web",
                platform="angular",
                project="web-dashboard",
                candidate=HEAD,
                run_id=RUN_ID,
                run_attempt=RUN_ATTEMPT,
                status="success",
            )
            evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
            junit = root / "dist/.playwright/apps/web-dashboard/junit.xml"
            junit.parent.mkdir(parents=True)
            junit.write_text("<testsuites/>", encoding="utf-8")
            result, errors = e2e_matrix.validate_results(
                manifest=manifest,
                evidence_dir=evidence_dir,
                root=root,
                projects_status="success",
            )
            self.assertEqual(errors, [])
            self.assertTrue(result["valid"])
            self.assertEqual(result["captureOutcome"], "success")

            junit.unlink()
            missing, errors = e2e_matrix.validate_results(
                manifest=manifest,
                evidence_dir=evidence_dir,
                root=root,
                projects_status="success",
            )
            self.assertFalse(missing["valid"])
            self.assertIn("missing-junit:web-dashboard", errors)

            evidence_path.unlink()
            missing_evidence, errors = e2e_matrix.validate_results(
                manifest=manifest,
                evidence_dir=evidence_dir,
                root=root,
                projects_status="success",
            )
            self.assertFalse(missing_evidence["valid"])
            self.assertIn("missing-project-evidence:web-dashboard", errors)

    def test_config_validation_and_outputs(self):
        self.assertEqual(e2e_matrix._validate_config("", ""), ("serial", "3"))
        self.assertEqual(
            e2e_matrix._validate_config("parallel", "3"), ("parallel", "3")
        )
        with self.assertRaises(ValueError):
            e2e_matrix._validate_config("invalid", "3")
        with self.assertRaises(ValueError):
            e2e_matrix._validate_config("parallel", "0")
        with self.assertRaises(ValueError):
            e2e_matrix._validate_config("parallel", "11")

    def test_candidate_plan_emits_validated_matrix_and_manifest_outputs(self):
        runner = FakePlanNx()
        with mock.patch.dict(
            os.environ,
            {"GITHUB_RUN_ID": RUN_ID, "GITHUB_RUN_ATTEMPT": RUN_ATTEMPT},
        ):
            plan = build_plan(runner)
        outputs = output_map(plan)
        matrix = json.loads(outputs["web_e2e_matrix"])
        manifest = json.loads(outputs["web_e2e_manifest"])
        self.assertEqual(
            e2e_matrix.validate_matrix_payload(
                manifest,
                matrix,
                expected_suite="web",
                expected_platform="angular",
                expected_candidate=HEAD,
                expected_run_id=RUN_ID,
                expected_run_attempt=RUN_ATTEMPT,
            ),
            [],
        )
        self.assertEqual(manifest["expectedProjects"], ["web-dashboard"])
        self.assertEqual(manifest["mode"], "affected")
        self.assertEqual(manifest["base"], INCREMENTAL)
        self.assertTrue(manifest["captureScreenshots"])
        self.assertEqual(outputs["bff_e2e_project_count"], "1")
        self.assertEqual(
            plan["incremental"]["e2e"]["web"]["matrix"]["expectedProjects"],
            ["web-dashboard"],
        )
        self.assertEqual(
            plan["incremental"]["e2e"]["bff"]["matrix"]["expectedProjects"],
            ["backends-bff"],
        )

    def test_nightly_inventory_uses_full_graph_selection(self):
        runner = FakePlanNx(
            incremental_validation_tasks=[],
            cumulative_validation_tasks=[],
            angular_tasks=[
                ("web-dashboard", "e2e"),
                ("web-shell", "build"),
            ],
            dotnet_tasks=[("backends-bff", "e2e")],
        )

        def compatible_runner(command, env, timeout):
            result = runner(command, env, timeout, Path("."))
            return result.returncode, result.stdout + result.stderr

        plan = e2e_matrix.build_nightly_e2e_plan(
            head=HEAD,
            run_id=RUN_ID,
            run_attempt=RUN_ATTEMPT,
            root=Path("/tmp"),
            runner=compatible_runner,
        )
        web = plan["suites"]["web"]
        bff = plan["suites"]["bff"]
        self.assertEqual(web["manifest"]["status"], "planned")
        # web-shell only builds the shell; it does not have an e2e task.
        self.assertEqual(web["manifest"]["expectedProjects"], ["web-dashboard"])
        self.assertEqual(web["manifest"]["mode"], "full")
        self.assertEqual(web["manifest"]["base"], "")
        self.assertEqual(bff["manifest"]["expectedProjects"], ["backends-bff"])
        self.assertTrue(web["manifest"]["captureScreenshots"])


if __name__ == "__main__":
    unittest.main()
