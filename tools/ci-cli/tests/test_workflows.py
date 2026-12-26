from __future__ import annotations

import ast
import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
NX_ACTION = ROOT / ".github" / "actions" / "nx-affected" / "action.yml"


def action_refs(text: str) -> list[str]:
    return re.findall(r"^\s*uses:\s*([^\s#]+)", text, flags=re.MULTILINE)


def _parse_multiline_value(
    lines: list[str], start: int, parent_indent: int, folded: bool
) -> tuple[str, int]:
    parts: list[str] = []
    index = start
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if stripped and indent <= parent_indent:
            break
        if stripped:
            parts.append(stripped)
        index += 1
    return (" " if folded else "\n").join(parts), index


def _parse_concurrency_block(lines: list[str], start: int, indent: int) -> dict[str, str]:
    values: dict[str, str] = {}
    index = start
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        line_indent = len(line) - len(line.lstrip())
        if line_indent <= indent:
            break
        key, separator, raw_value = stripped.partition(":")
        if not separator:
            index += 1
            continue
        key = key.strip()
        raw_value = raw_value.strip()
        if key == "group" and raw_value in {">", ">-", "|", "|-"}:
            values[key], index = _parse_multiline_value(
                lines, index + 1, line_indent, raw_value.startswith(">")
            )
            continue
        values[key] = raw_value
        index += 1
    return values


def concurrency_blocks(text: str) -> list[dict[str, str]]:
    lines = text.splitlines()
    blocks: list[dict[str, str]] = []
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)concurrency:\s*$", line)
        if not match:
            continue
        block = _parse_concurrency_block(lines, index + 1, len(match.group(1)))
        block["line"] = str(index + 1)
        blocks.append(block)
    return blocks


class _GithubContext:
    def __init__(self, values: dict[str, object]) -> None:
        self._values = values

    def attribute(self, name: str) -> object:
        value = self._values.get(name, "")
        return _GithubContext(value) if isinstance(value, dict) else value


def _eval_bool_op(node: ast.BoolOp, github: _GithubContext) -> object:
    if isinstance(node.op, ast.And):
        result: object = True
        for value in node.values:
            result = _eval_ast(value, github)
            if not result:
                return result
        return result
    if isinstance(node.op, ast.Or):
        result = False
        for value in node.values:
            result = _eval_ast(value, github)
            if result:
                return result
        return result
    raise ValueError(f"Unsupported boolean operator: {type(node.op).__name__}")


def _eval_compare(node: ast.Compare, github: _GithubContext) -> bool:
    left = _eval_ast(node.left, github)
    for operator, comparator in zip(node.ops, node.comparators):
        right = _eval_ast(comparator, github)
        if isinstance(operator, ast.Eq):
            passed = left == right
        elif isinstance(operator, ast.NotEq):
            passed = left != right
        else:
            raise ValueError(f"Unsupported comparison: {type(operator).__name__}")
        if not passed:
            return False
        left = right
    return True


def _eval_call(node: ast.Call, github: _GithubContext) -> object:
    if (
        not isinstance(node.func, ast.Name)
        or node.func.id != "format"
        or node.keywords
    ):
        raise ValueError("Only format(...) calls are supported in concurrency expressions")
    args = [_eval_ast(arg, github) for arg in node.args]
    if not args or not isinstance(args[0], str):
        raise ValueError("format(...) requires a string template")
    return args[0].format(*args[1:])


def _eval_ast(node: ast.AST, github: _GithubContext) -> object:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, github)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == "github":
            return github
        raise ValueError(f"Unsupported expression name: {node.id}")
    if isinstance(node, ast.Attribute):
        base = _eval_ast(node.value, github)
        if not isinstance(base, _GithubContext):
            raise ValueError(f"Invalid attribute access on {type(base).__name__}")
        return base.attribute(node.attr)
    if isinstance(node, ast.BoolOp):
        return _eval_bool_op(node, github)
    if isinstance(node, ast.Compare):
        return _eval_compare(node, github)
    if isinstance(node, ast.Call):
        return _eval_call(node, github)
    raise ValueError(f"Unsupported expression node: {type(node).__name__}")


def evaluate_github_expression(expression: str, context: dict[str, object]) -> object:
    translated = expression.replace("&&", " and ").replace("||", " or ")
    tree = ast.parse(translated, mode="eval")
    return _eval_ast(tree, _GithubContext(context))


def evaluate_template(template: str, context: dict[str, object]) -> object:
    full_expression = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", template, re.DOTALL)
    if full_expression:
        return evaluate_github_expression(full_expression.group(1), context)

    def replace(match: re.Match[str]) -> str:
        value = evaluate_github_expression(match.group(1), context)
        if isinstance(value, bool):
            return "true" if value else "false"
        return "" if value is None else str(value)

    return re.sub(r"\$\{\{\s*(.*?)\s*\}\}", replace, template, flags=re.DOTALL)



class WorkflowContractTests(unittest.TestCase):
    def test_no_event_driven_remediation_workflow_or_secrets(self):
        self.assertFalse((WORKFLOWS / "ai-remediation.yml").exists())
        self.assertFalse((ROOT / ".github" / "scripts").exists())
        self.assertFalse((ROOT / "tools" / "ci-cli" / "memwell_ci" / "remediation.py").exists())
        self.assertEqual(
            sorted(path.name for path in WORKFLOWS.glob("*.yml")),
            [
                "ci.yml",
                "e2e.yml",
                "nightly-e2e.yml",
                "publish-pr-screenshot-report.yml",
                "release.yml",
                "sonar.yml",
                "staging-lifecycle.yml",
                "teardown.yml",
            ],
        )
        for path in WORKFLOWS.glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("AI_REMEDIATION_", text, path.name)
            self.assertNotIn("ai-remediation", text, path.name)
            self.assertNotIn("pull_request_target", text, path.name)
        ci_text = CI.read_text(encoding="utf-8")
        for ref in action_refs(ci_text):
            if ref.startswith("./"):
                continue
            self.assertRegex(ref, r"@[0-9a-f]{40}$")

    def test_ci_concurrency_policy_isolates_events_and_main_validation(self):
        blocks = concurrency_blocks(CI.read_text(encoding="utf-8"))
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(
            block["group"],
            "ci-${{ github.event_name }}-${{ "
            "(github.event_name == 'pull_request' && "
            "format('pr-{0}', github.event.pull_request.number)) || "
            "(github.event_name == 'workflow_dispatch' && "
            "format('run-{0}', github.run_id)) || github.ref }}",
        )
        self.assertEqual(
            block["cancel-in-progress"],
            "${{ github.event_name != 'workflow_dispatch' }}",
        )
        scenarios = {
            "main_push": (
                {
                    "event_name": "push",
                    "ref": "refs/heads/main",
                    "run_id": "100",
                    "event": {},
                },
                "ci-push-refs/heads/main",
            ),
            "pr_open": (
                {
                    "event_name": "pull_request",
                    "ref": "refs/pull/401/merge",
                    "run_id": "101",
                    "event": {"pull_request": {"number": 401}},
                },
                "ci-pull_request-pr-401",
            ),
            "pr_merged": (
                {
                    "event_name": "pull_request",
                    "ref": "refs/heads/main",
                    "run_id": "102",
                    "event": {"pull_request": {"number": 401, "merged": True}},
                },
                "ci-pull_request-pr-401",
            ),
            "pr_other": (
                {
                    "event_name": "pull_request",
                    "ref": "refs/pull/402/merge",
                    "run_id": "103",
                    "event": {"pull_request": {"number": 402}},
                },
                "ci-pull_request-pr-402",
            ),
            "merge_group": (
                {
                    "event_name": "merge_group",
                    "ref": "refs/heads/gh-readonly-queue/main/pr-401-abc",
                    "run_id": "104",
                    "event": {"merge_group": {"base_ref": "main"}},
                },
                "ci-merge_group-refs/heads/gh-readonly-queue/main/pr-401-abc",
            ),
            "dispatch_a": (
                {
                    "event_name": "workflow_dispatch",
                    "ref": "refs/heads/main",
                    "run_id": "200",
                    "event": {},
                },
                "ci-workflow_dispatch-run-200",
            ),
            "dispatch_b": (
                {
                    "event_name": "workflow_dispatch",
                    "ref": "refs/heads/main",
                    "run_id": "201",
                    "event": {},
                },
                "ci-workflow_dispatch-run-201",
            ),
        }
        groups: dict[str, str] = {}
        for name, (context, expected_group) in scenarios.items():
            group = evaluate_template(block["group"], context)
            self.assertEqual(group, expected_group, name)
            self.assertIsInstance(group, str, name)
            groups[name] = str(group)
            expected_cancel = name not in {"dispatch_a", "dispatch_b"}
            self.assertIs(
                evaluate_template(block["cancel-in-progress"], context),
                expected_cancel,
                name,
            )
        self.assertNotEqual(groups["pr_merged"], groups["main_push"])
        self.assertEqual(groups["pr_open"], groups["pr_merged"])
        self.assertNotEqual(groups["pr_open"], groups["pr_other"])
        self.assertNotEqual(groups["merge_group"], groups["main_push"])
        self.assertNotEqual(groups["dispatch_a"], groups["main_push"])
        self.assertNotEqual(groups["dispatch_a"], groups["dispatch_b"])

    def test_concurrency_groups_are_audited_across_workflows(self):
        shared: dict[str, list[tuple[str, dict[str, str]]]] = {}
        for path in sorted(WORKFLOWS.glob("*.yml")):
            for block in concurrency_blocks(path.read_text(encoding="utf-8")):
                shared.setdefault(block["group"], []).append((path.name, block))
                if path.name == "ci.yml":
                    continue
                if path.name == "sonar.yml":
                    self.assertEqual(
                        block["cancel-in-progress"],
                        "true",
                        f"{path.name}:{block['line']}",
                    )
                    self.assertTrue(
                        block["group"].startswith("sonar-"),
                        f"{path.name}:{block['line']} {block['group']}",
                    )
                    self.assertFalse(
                        block["group"].startswith("ci-"),
                        f"{path.name}:{block['line']} {block['group']}",
                    )
                    continue
                self.assertEqual(
                    block["cancel-in-progress"],
                    "false",
                    f"{path.name}:{block['line']}",
                )
                self.assertFalse(
                    block["group"].startswith("ci-"),
                    f"{path.name}:{block['line']} {block['group']}",
                )
        collisions = {
            group: entries for group, entries in shared.items() if len(entries) > 1
        }
        self.assertEqual(set(collisions), {"screenshot-report-pages"})
        pages_entries = collisions["screenshot-report-pages"]
        self.assertEqual(
            sorted(name for name, _ in pages_entries),
            ["nightly-e2e.yml", "publish-pr-screenshot-report.yml"],
        )
        for name, block in pages_entries:
            self.assertEqual(block["cancel-in-progress"], "false", name)

    def test_all_ci_jobs_run_native_on_pinned_ubuntu(self):
        self.assertFalse((ROOT / ".github" / "actions" / "setup-workspace").exists())
        self.assertFalse((ROOT / ".github" / "actions" / "build-workspace-image").exists())
        self.assertFalse((ROOT / ".github" / "docker").exists())
        for name in [
            "ci.yml",
            "e2e.yml",
            "nightly-e2e.yml",
            "publish-pr-screenshot-report.yml",
            "release.yml",
            "sonar.yml",
            "teardown.yml",
        ]:
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertNotIn("container:", text, name)
            self.assertNotIn("WORKSPACE_IMAGE", text, name)
            self.assertNotIn("runs-on: ubuntu-latest", text, name)
            self.assertNotIn("setup-workspace", text, name)
            self.assertEqual(text.count("runs-on:"), text.count("runs-on: ubuntu-24.04"), name)
        ci_text = CI.read_text(encoding="utf-8")
        self.assertEqual(ci_text.count("runs-on: ubuntu-24.04"), 6)

    def test_ci_and_action_use_ci_cli(self):
        for path in [
            CI,
            NX_ACTION,
            WORKFLOWS / "release.yml",
        ]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(".github/scripts", text)
        ci_text = CI.read_text(encoding="utf-8")
        resolve_action = (
            ROOT / ".github" / "actions" / "resolve-ci-scope" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("./tools/shims/ci_resolve-scope", resolve_action)
        self.assertIn("uses: ./.github/actions/resolve-ci-scope", ci_text)
        self.assertIn("./tools/shims/ci_verify-sonar-gate", ci_text)
        self.assertEqual(
            (ROOT / ".github" / "toolchains" / "coverage-version").read_text().strip(),
            "7.18.0",
        )
        action_text = (
            ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("coverage==${version}", action_text)
        self.assertIn("./tools/shims/ci_resolve-scope", NX_ACTION.read_text(encoding="utf-8"))
        self.assertIn("./tools/shims/ci_release", (WORKFLOWS / "release.yml").read_text(encoding="utf-8"))
        for removed in ["image-scope", "ci_image-scope", "workspace-image"]:
            self.assertNotIn(removed, ci_text)

    def test_required_gate_and_unified_nx_validation_contract(self):
        ci_text = CI.read_text(encoding="utf-8")
        action_text = NX_ACTION.read_text(encoding="utf-8")
        self.assertNotIn("continue-on-error", ci_text)
        self.assertNotIn("tag:platform", ci_text)
        self.assertIn("test:coverage", ci_text)
        self.assertIn("./tools/shims/ci nx-validate", ci_text)
        self.assertIn("--targets lint,build,format:check", ci_text)
        self.assertIn("--targets test:coverage", ci_text)
        self.assertIn("id: nx-validation-incremental", ci_text)
        self.assertIn("id: nx-validation-cumulative", ci_text)
        for removed in [
            "bicep-build-cache",
            "id: bicep-build",
            "id: bicep-format",
            "Build every bicep file",
            "Check bicep formatting",
            "BICEP_BUILD_OUTCOME",
            "BICEP_FORMAT_OUTCOME",
        ]:
            self.assertNotIn(removed, ci_text)
        self.assertIn("./tools/shims/ci nx-stop-workers", ci_text)
        self.assertIn("args=(pnpm exec nx)", action_text)
        self.assertIn("affected -t", action_text)
        self.assertIn("run-many -t", action_text)
        self.assertIn("verify-coverage", ci_text)

    def test_required_gate_contract_and_shared_scope_wiring(self):
        ci_text = CI.read_text(encoding="utf-8")
        action_text = NX_ACTION.read_text(encoding="utf-8")
        self.assertIn("merge_group:", ci_text)
        self.assertIn("required:", ci_text)
        required_block = ci_text.split("\n  required:\n", 1)[1]
        self.assertIn("name: Required", required_block)
        self.assertIn("runs-on: ubuntu-24.04", required_block)
        self.assertNotIn("container:", required_block)
        self.assertNotIn("WORKSPACE_IMAGE", required_block)
        self.assertIn("fetch-depth: 1", required_block)
        self.assertIn("./tools/shims/ci required-gate", required_block)
        self.assertIn("uses: actions/checkout@", required_block)
        for dependency in ["preflight", "validate", "web-e2e", "bff-e2e", "sonar"]:
            self.assertIn(dependency, required_block.split("steps:", 1)[0])
        required_header = required_block.split("steps:", 1)[0]
        self.assertIn("if: ${{ !cancelled() }}", required_header)
        self.assertNotIn("if: always()", required_header)
        self.assertIn("skipped required checks count as passing", required_header)
        for expected in [
            "NX_CLOUD_READ_TOKEN",
            "NX_NO_CLOUD",
            "'nx-cloud-main'",
            "'nx-cloud-read'",
            "environment:",
        ]:
            self.assertIn(expected, ci_text)
        self.assertNotIn(
            "\n        args+=(--skip-nx-cache)\n        echo \"Running",
            action_text,
        )
        self.assertIn("FRESH_VALIDATION", action_text)
        self.assertEqual(ci_text.count("name: Resolve CI scope once"), 1)
        self.assertEqual(ci_text.count("uses: ./.github/actions/resolve-ci-scope"), 1)
        self.assertIn("name: coverage", ci_text)
        coverage_block = ci_text.split("- name: Upload coverage artifacts", 1)[1].split(
            "- name:", 1
        )[0]
        self.assertIn("include-hidden-files: true", coverage_block)
        self.assertIn(".no-coverage", ci_text)

    def test_cancellation_skips_reporting_but_retains_worker_cleanup(self):
        ci_text = CI.read_text(encoding="utf-8")
        self.assertEqual(ci_text.count("if: always()"), 1)
        cleanup_block = ci_text.split("- name: Ensure Nx Cloud workers are stopped", 1)[1].split(
            "\n      - name:", 1
        )[0]
        self.assertIn("if: always()", cleanup_block)
        self.assertIn("ci nx-stop-workers", cleanup_block)
        self.assertGreater(ci_text.count("if: ${{ !cancelled() }}"), 20)
        for name in [
            "Summarize Python backend coverage",
            "Upload coverage artifacts",
            "Collect structured validation report",
            "Summarize Nx task timings and cache outcomes",
            "Upload structured validation report",
            "Upload web Playwright report artifacts",
            "Publish web E2E test results",
            "Collect structured web E2E report",
            "Collect structured BFF E2E report",
            "Collect structured SonarCloud report",
            "Download structured CI reports",
            "Collect structured required gate report",
            "Aggregate structured CI reports",
            "Render consolidated CI dashboard",
            "Upload aggregated workflow report",
        ]:
            block = ci_text.split(f"- name: {name}", 1)[1].split("\n      - name:", 1)[0]
            self.assertIn("if: ${{ !cancelled()", block, name)
            self.assertNotIn("if: always()", block, name)

    def test_all_workflow_actions_are_pinned(self):
        for path in WORKFLOWS.glob("*.yml"):
            for ref in action_refs(path.read_text(encoding="utf-8")):
                if ref.startswith("./") or ref == "docker://":
                    continue
                self.assertRegex(ref, r"@[0-9a-f]{40}$", f"{path.name}: {ref}")
        for path in (ROOT / ".github" / "actions").glob("*/action.yml"):
            for ref in action_refs(path.read_text(encoding="utf-8")):
                if ref.startswith("./"):
                    continue
                self.assertRegex(ref, r"@[0-9a-f]{40}$", f"{path.parent.name}: {ref}")

    def test_screenshot_workflows_emit_baseline_and_provenance_metadata(self):
        ci_text = CI.read_text(encoding="utf-8")
        nightly_text = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        publish_action = (
            ROOT / ".github" / "actions" / "publish-screenshot-report" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("WEB_E2E_SCREENSHOTS:", ci_text)
        for text in [ci_text, nightly_text]:
            self.assertIn("write-screenshot-provenance", text)
            self.assertIn("screenshot-baseline", text)
        self.assertIn("report-metadata.json", publish_action)
        baseline_action = (
            ROOT / ".github" / "actions" / "download-screenshot-baseline" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("screenshot-report baseline", baseline_action)
        self.assertIn("--output-json", baseline_action)
        provenance_action = (
            ROOT / ".github" / "actions" / "write-screenshot-provenance" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("comparison_status", provenance_action)
        self.assertIn("baselineSelection", provenance_action)

    def test_only_required_dashboard_writes_job_summary(self):
        ci_text = CI.read_text(encoding="utf-8")
        nx_action = NX_ACTION.read_text(encoding="utf-8")
        self.assertEqual(ci_text.count("GITHUB_STEP_SUMMARY"), 1)
        self.assertEqual(ci_text.count('--summary-file "$GITHUB_STEP_SUMMARY"'), 1)
        self.assertNotIn("GITHUB_STEP_SUMMARY", nx_action)
        self.assertNotIn("### CI validation scope", ci_text)
        self.assertNotIn("### Web E2E tests", ci_text)
        self.assertNotIn("### BFF E2E tests", ci_text)
        self.assertNotIn("Summarize web visual changes", ci_text)
        self.assertNotIn("Summarize web E2E results", ci_text)
        self.assertNotIn("Summarize BFF E2E results", ci_text)
        self.assertNotIn(">> \"$GITHUB_STEP_SUMMARY\" || true", ci_text)
        self.assertIn("LOG_FORMAT=local ./tools/shims/check logging", ci_text)
        self.assertIn("--json \"$CI_REPORT_DIR/coverage-python-backend.json\"", ci_text)
        self.assertIn("--json \"$CI_REPORT_DIR/coverage-web.json\"", ci_text)
        self.assertIn("--json \"$CI_REPORT_DIR/coverage-ci-cli.json\"", ci_text)
        self.assertIn("> \"$CI_REPORT_DIR/coverage-python-backend.md\"", ci_text)
        self.assertIn("> \"$CI_REPORT_DIR/coverage-web.md\"", ci_text)
        self.assertIn("> \"$CI_REPORT_DIR/coverage-ci-cli.md\"", ci_text)
        upload_validate = ci_text.split("- name: Upload structured validation report", 1)[1].split(
            "- name:", 1
        )[0]
        for path in (
            "ci-reports/validate.json",
            "ci-reports/coverage-python-backend.md",
            "ci-reports/coverage-web.md",
            "ci-reports/coverage-ci-cli.md",
        ):
            self.assertIn(path, upload_validate)

    def test_test_reporter_annotation_and_native_check_policy(self):
        nightly_text = (WORKFLOWS / "nightly-e2e.yml").read_text(
            encoding="utf-8"
        )
        test_workflows = CI.read_text(encoding="utf-8")
        for expected in [
            "if: ${{ !cancelled() }}",
            "if: ${{ !cancelled() && github.event_name == 'pull_request'",
            "if: ${{ !cancelled() && (github.event_name != 'pull_request'",
        ]:
            self.assertIn(expected, test_workflows)
        expected_inputs = [
            "use-actions-summary: 'false'",
            "only-summary: 'true'",
            "list-files: 'failed'",
            "max-annotations: '10'",
            "fail-on-error: 'true'",
            "fail-on-empty: 'false'",
        ]
        for path, text, count in [
            (CI, CI.read_text(encoding="utf-8"), 2),
            (WORKFLOWS / "nightly-e2e.yml", nightly_text, 2),
        ]:
            blocks = text.split("uses: dorny/test-reporter@")[1:]
            self.assertEqual(len(blocks), count, path.name)
            for block in blocks:
                reporter_block = block.split("\n      - name:", 1)[0]
                for line in expected_inputs:
                    self.assertIn(line, reporter_block, path.name)
        self.assertNotIn("fail-on-error: 'false'", CI.read_text(encoding="utf-8"))

    def test_structured_reports_are_wired_without_changing_required_semantics(self):
        ci_text = CI.read_text(encoding="utf-8")
        nx_action = NX_ACTION.read_text(encoding="utf-8")
        self.assertIn("./tools/shims/ci report collect validate", ci_text)
        self.assertIn("./tools/shims/ci report summarize", ci_text)
        self.assertIn("--max-slowest 10", ci_text)
        self.assertLess(
            ci_text.index("Collect structured validation report"),
            ci_text.index("Summarize Nx task timings and cache outcomes"),
        )
        self.assertLess(
            ci_text.index("Summarize Nx task timings and cache outcomes"),
            ci_text.index("Upload structured validation report"),
        )
        self.assertIn("./tools/shims/ci report collect web-e2e", ci_text)
        self.assertIn("./tools/shims/ci report collect bff-e2e", ci_text)
        self.assertIn("./tools/shims/ci report collect sonar", ci_text)
        self.assertIn("./tools/shims/ci report collect required", ci_text)
        self.assertIn("./tools/shims/ci report aggregate", ci_text)
        self.assertIn("--fetch-run-timings", ci_text)
        self.assertIn("./tools/shims/ci report render", ci_text)
        self.assertIn('--summary-file "$GITHUB_STEP_SUMMARY"', ci_text)
        self.assertIn("ci-reports/ci-report.md", ci_text)
        self.assertNotIn("### Required CI gate", ci_text)
        self.assertLess(
            ci_text.index("Aggregate structured CI reports"),
            ci_text.index("Render consolidated CI dashboard"),
        )
        self.assertLess(
            ci_text.index("Render consolidated CI dashboard"),
            ci_text.index("Upload aggregated workflow report"),
        )
        self.assertIn("--report-dir \"$CI_REPORT_DIR\"", ci_text)
        self.assertIn("--json \"$CI_REPORT_DIR/coverage-python-backend.json\"", ci_text)
        self.assertIn("--json \"$CI_REPORT_DIR/coverage-web.json\"", ci_text)
        self.assertIn("--json \"$CI_REPORT_DIR/coverage-ci-cli.json\"", ci_text)
        self.assertIn("--report .sonarqube/sonar-verify.json", ci_text)
        for artifact in [
            "ci-report-validate",
            "ci-report-web-e2e",
            "ci-report-bff-e2e",
            "ci-report-sonar",
            "ci-report-workflow",
        ]:
            self.assertIn(f"name: {artifact}", ci_text)
        for output in [
            "scope_mode",
            "scope_reason",
            "scope_base",
            "scope_head",
            "scope_incremental_base",
            "scope_cumulative_base",
        ]:
            self.assertIn(output, nx_action)
        self.assertIn("permissions:\n      contents: read\n      actions: read", ci_text)
        self.assertIn("ci-reports/ci-report.json", ci_text)

    def test_nx_cloud_workers_pilot_is_bounded_and_opt_in(self):
        ci_text = CI.read_text(encoding="utf-8")
        config_text = (ROOT / ".nx" / "pipelines" / "ci.yaml").read_text(encoding="utf-8")
        self.assertIn("distribute-workers:", ci_text)
        self.assertIn("worker-template:", ci_text)
        self.assertIn("no-cloud:", ci_text)
        self.assertIn("vars.NX_DISTRIBUTE_WORKERS == 'true'", ci_text)
        self.assertIn("default: pilot", ci_text)
        self.assertIn("--distribute \"${NX_DISTRIBUTE_WORKERS:-false}\"", ci_text)
        self.assertIn("--fresh \"${FRESH_VALIDATION:-false}\"", ci_text)
        self.assertIn("--no-cloud \"${NX_NO_CLOUD:-false}\"", ci_text)
        self.assertIn("--worker-template \"${NX_WORKER_TEMPLATE:-pilot}\"", ci_text)
        self.assertIn("inputs['enable-nx-cloud'] == true || vars.NX_CLOUD_ENABLED == 'true'", ci_text)
        self.assertIn("inputs['no-cloud'] != true", ci_text)
        self.assertEqual(ci_text.count("inputs['distribute-workers'] == true || vars.NX_DISTRIBUTE_WORKERS == 'true'"), 5)
        # Workers are only launched by the validation orchestrator.
        validate_block = ci_text.split("\n  validate:\n", 1)[1].split("\n  web-e2e:\n", 1)[0]
        web_block = ci_text.split("\n  web-e2e:\n", 1)[1].split("\n  bff-e2e:\n", 1)[0]
        bff_block = ci_text.split("\n  bff-e2e:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        sonar_block = ci_text.split("\n  sonar:\n", 1)[1].split("\n  required:\n", 1)[0]
        self.assertIn("nx-validate", validate_block)
        self.assertIn("nx-stop-workers", validate_block)
        for block in (web_block, bff_block, sonar_block):
            self.assertNotIn("nx-validate", block)
            self.assertNotIn("start-workers", block)
            self.assertNotIn("nx-stop-workers", block)
        for expected in [
            "ubuntu24.04-node24.22-v3",
            "docker_linux_amd64/medium",
            "pilot:",
            "small: 1 memorywell-polyglot",
            "medium: 2 memorywell-polyglot",
            "large: 3 memorywell-polyglot",
            "benchmark-1:",
            "benchmark-4:",
            "stop-after:",
            "fail-after: 0",
            "install-node-modules",
            ".github/toolchains/node-version",
            ".github/toolchains/pnpm-version",
            ".github/toolchains/python-version",
            ".github/toolchains/go-version",
            ".github/toolchains/bicep-version",
            ".github/toolchains/uv-version",
            ".github/toolchains/coverage-version",
            ".github/toolchains/ruff-version",
            ".github/toolchains/complexipy-version",
            "tools/ci-cli/requirements-dev.txt",
            "--require-hashes",
            ".github/toolchains/bicep-linux-x64.sha256",
            "PNPM_VERSION",
            "PYTHON_VERSION",
            "GO_VERSION",
            "BICEP_VERSION",
        ]:
            self.assertIn(expected, config_text)
        for forbidden in ["self-healing:", "fix-tasks", "auto-apply", "fix-ci"]:
            self.assertNotIn(forbidden, config_text)
            self.assertNotIn(forbidden, ci_text)
        # Explicit default no-cloud mode applies to every Nx job, including E2E builds;
        # opting in requires NX_CLOUD_ENABLED or the dispatch input and never bypasses forks.
        self.assertIn(
            "NX_CLOUD_ENABLED: ${{ ((inputs['enable-nx-cloud'] == true || vars.NX_CLOUD_ENABLED == 'true')",
            ci_text,
        )
        self.assertIn(
            "NX_NO_CLOUD: ${{ ((inputs['enable-nx-cloud'] == true || vars.NX_CLOUD_ENABLED == 'true')",
            ci_text,
        )
        self.assertIn("inputs['no-cloud'] != true", ci_text)
        self.assertNotIn("WORKSPACE_IMAGE", ci_text)

    def test_default_no_cloud_opt_in_and_github_actions_cache_policy(self):
        ci_text = CI.read_text(encoding="utf-8")
        nightly_text = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        release_text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        publish_text = (WORKFLOWS / "publish-pr-screenshot-report.yml").read_text(
            encoding="utf-8"
        )
        for name, text in [
            ("ci.yml", ci_text),
            ("nightly-e2e.yml", nightly_text),
            ("release.yml", release_text),
            ("publish-pr-screenshot-report.yml", publish_text),
        ]:
            self.assertIn("NX_CACHE_DIRECTORY: .nx/cache", text, name)
            self.assertIn("NX_WORKSPACE_DATA_DIRECTORY: .nx/workspace-data", text, name)
            self.assertIn("NX_DB_NAME: ci-nx-cache", text, name)
            self.assertIn("NX_NO_CLOUD:", text, name)
            self.assertIn("uses: ./.github/actions/nx-cache-restore", text, name)
        for text in (ci_text, nightly_text, release_text):
            self.assertIn("enable-nx-cloud:", text)
            self.assertIn("type: boolean", text)
            self.assertIn("NX_CLOUD_ENABLED:", text)
            self.assertIn("vars.NX_CLOUD_ENABLED == 'true'", text)
            self.assertIn("secrets.NX_CLOUD_ACCESS_TOKEN", text)
            self.assertIn("secrets.NX_CLOUD_READ_TOKEN", text)
            self.assertIn("|| '' }}", text)
        for text in (nightly_text, release_text, publish_text):
            self.assertNotIn("uses: ./.github/actions/nx-cache-save", text)
        self.assertIn("NX_NO_CLOUD: 'true'", publish_text)
        self.assertIn("NX_CLOUD_ENABLED: 'false'", publish_text)
        self.assertEqual(ci_text.count("uses: ./.github/actions/nx-cache-restore"), 3)
        self.assertEqual(nightly_text.count("uses: ./.github/actions/nx-cache-restore"), 3)
        self.assertEqual(release_text.count("uses: ./.github/actions/nx-cache-restore"), 3)
        self.assertEqual(publish_text.count("uses: ./.github/actions/nx-cache-restore"), 1)
        self.assertEqual(ci_text.count("uses: ./.github/actions/nx-cache-save"), 1)
        validate = ci_text.split("\n  validate:\n", 1)[1].split("\n  web-e2e:\n", 1)[0]
        self.assertLess(
            validate.index("uses: ./.github/actions/nx-cache-restore"),
            validate.index("./tools/shims/ci nx-validate"),
        )
        self.assertLess(
            validate.index("./tools/shims/ci nx-validate"),
            validate.index("uses: ./.github/actions/nx-cache-save"),
        )
        self.assertIn(
            "save: ${{ github.ref == 'refs/heads/main' && (github.event_name == 'push' || github.event_name == 'workflow_dispatch')",
            validate,
        )
        self.assertIn(
            "inputs['fresh-validation'] == true || vars.FRESH_NX_VALIDATION == 'true'",
            validate,
        )
        self.assertEqual(
            ci_text.count(
                "fresh: ${{ inputs['fresh-validation'] == true || vars.FRESH_NX_VALIDATION == 'true' }}"
            ),
            4,
        )

    def test_cache_actions_trust_boundaries_and_parallel_policy(self):
        restore_action = (
            ROOT / ".github" / "actions" / "nx-cache-restore" / "action.yml"
        ).read_text(encoding="utf-8")
        save_action = (
            ROOT / ".github" / "actions" / "nx-cache-save" / "action.yml"
        ).read_text(encoding="utf-8")
        for action in (restore_action, save_action):
            self.assertIn(
                "path: |\n          .nx/cache\n          .nx/workspace-data/*.db*\n",
                action,
            )
            self.assertNotIn("path: .nx/workspace-data\n", action)
            self.assertNotIn("daemon.log", action)
            self.assertNotIn("project-graph.json", action)
            self.assertIn("actions/cache/", action)
            self.assertIn("@caa296126883cff596d87d8935842f9db880ef25", action)
            self.assertIn("nx-cache-${{ runner.os }}-", action)
            self.assertNotIn("NX_CLOUD_ACCESS_TOKEN", action)
            self.assertNotIn("NX_CLOUD_READ_TOKEN", action)
            self.assertNotIn("node_modules", action)
        self.assertIn("inputs.fresh != 'true'", restore_action)
        self.assertIn("restore-keys:", restore_action)
        self.assertIn("inputs.save == 'true'", save_action)
        self.assertIn("success()", save_action)
        setup_action = (
            ROOT / ".github" / "actions" / "nx-cloud-setup" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("NX_CLOUD_ENABLED", setup_action)
        self.assertIn("default no-cloud mode", setup_action)
        affected_action = (
            ROOT / ".github" / "actions" / "nx-affected" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("classify_cloud_error", affected_action)
        self.assertIn("NX_CLOUD_ENABLED", affected_action)
        self.assertIn("NX_NO_CLOUD=true", affected_action)
        self.assertIn("retrying once locally", affected_action)
        self.assertIn('exit "$code"', affected_action)
        self.assertIn('parallel="${NX_PARALLEL:-4}"', affected_action)
        ci_text = CI.read_text(encoding="utf-8")
        nightly_text = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        release_text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        for text in (ci_text, nightly_text, release_text):
            self.assertIn("nx-parallel:", text)
            self.assertIn(
                "NX_PARALLEL: ${{ inputs['nx-parallel'] || vars.NX_PARALLEL || '4' }}",
                text,
            )
        self.assertIn('--parallel "${NX_PARALLEL:-4}"', ci_text)
        publish_text = (
            WORKFLOWS / "publish-pr-screenshot-report.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("NX_PARALLEL: ${{ vars.NX_PARALLEL || '4' }}", publish_text)

    def test_nx_cloud_setup_precedes_first_nx_command(self):
        setup_path = ROOT / ".github" / "actions" / "nx-cloud-setup" / "action.yml"
        self.assertTrue(setup_path.is_file())
        setup_text = setup_path.read_text(encoding="utf-8")
        for expected in [
            "nx-cloud start-ci-run --no-distribution",
            "NX_NO_CLOUD",
            "NX_DISTRIBUTE_WORKERS",
            "NX_CLOUD_ACCESS_TOKEN",
            "exit 0",
        ]:
            self.assertIn(expected, setup_text)

        ci_text = CI.read_text(encoding="utf-8")
        setup_ref = "uses: ./.github/actions/nx-cloud-setup"
        self.assertEqual(ci_text.count(setup_ref), 3)
        for job, block in [
            ("validate", ci_text.split("\n  validate:\n", 1)[1].split("\n  web-e2e:\n", 1)[0]),
            ("web-e2e", ci_text.split("\n  web-e2e:\n", 1)[1].split("\n  bff-e2e:\n", 1)[0]),
            ("bff-e2e", ci_text.split("\n  bff-e2e:\n", 1)[1].split("\n  sonar:\n", 1)[0]),
        ]:
            setup_at = block.index(setup_ref)
            nx_positions = [
                block.index(marker)
                for marker in (
                    "pnpm exec nx ",
                    "./tools/shims/ci nx-validate",
                    "uses: ./.github/actions/nx-affected",
                )
                if marker in block
            ]
            self.assertTrue(nx_positions, job)
            self.assertLess(setup_at, min(nx_positions), job)

        release_text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        self.assertEqual(release_text.count(setup_ref), 3)
        preview = release_text.split("\n  preview:\n", 1)[1].split("\n  release:\n", 1)[0]
        release = release_text.split("\n  release:\n", 1)[1].split("\n  cleanup:\n", 1)[0]
        publish = release_text.split("\n  publish:\n", 1)[1]
        self.assertLess(
            preview.index(setup_ref),
            preview.index("./tools/shims/ci_release --dry-run"),
        )
        self.assertIn("environment: nx-cloud-read", preview)
        self.assertIn("secrets.NX_CLOUD_READ_TOKEN", preview)
        self.assertLess(
            release.index(setup_ref), release.index("pnpm exec nx build memwell-cli")
        )
        self.assertIn("'nx-cloud-main'", release)
        self.assertIn("secrets.NX_CLOUD_ACCESS_TOKEN", release)
        self.assertLess(
            publish.index(setup_ref), publish.index("pnpm exec nx build memwell-cli")
        )
        self.assertIn("environment: nx-cloud-main", publish)
        self.assertIn("secrets.NX_CLOUD_ACCESS_TOKEN", publish)

    def test_nx_cloud_setup_precedes_nightly_and_report_commands(self):
        setup_ref = "uses: ./.github/actions/nx-cloud-setup"
        nightly_text = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        self.assertEqual(nightly_text.count(setup_ref), 3)
        nightly_web = nightly_text.split("\n  web-screenshots:\n", 1)[1].split(
            "\n  bff-e2e:\n", 1
        )[0]
        nightly_bff = nightly_text.split("\n  bff-e2e:\n", 1)[1].split(
            "\n  screenshot-report:\n", 1
        )[0]
        nightly_report = nightly_text.split("\n  screenshot-report:\n", 1)[1]
        self.assertLess(
            nightly_web.index(setup_ref),
            nightly_web.index("pnpm exec nx build memwell-cli"),
        )
        self.assertIn("'nx-cloud-main'", nightly_web)
        self.assertLess(
            nightly_bff.index(setup_ref),
            nightly_bff.index("pnpm exec nx run-many -t e2e"),
        )
        self.assertIn("'nx-cloud-main'", nightly_bff)
        self.assertLess(
            nightly_report.index(setup_ref),
            nightly_report.index("uses: ./.github/actions/publish-screenshot-report"),
        )
        publish_pr_text = (WORKFLOWS / "publish-pr-screenshot-report.yml").read_text(
            encoding="utf-8"
        )
        self.assertEqual(publish_pr_text.count(setup_ref), 1)
        self.assertLess(
            publish_pr_text.index(setup_ref),
            publish_pr_text.index("uses: ./.github/actions/publish-screenshot-report"),
        )
        ci_text = CI.read_text(encoding="utf-8")
        release_text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        self.assertIn("secrets.NX_CLOUD_READ_TOKEN", ci_text)
        self.assertIn("NX_NO_CLOUD: ${{", release_text)
        self.assertIn("NX_NO_CLOUD: ${{", nightly_text)

    def test_release_runs_weekly_and_on_manual_dispatch(self):
        release_text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        self.assertIn("  schedule:\n    - cron: '0 6 * * 1'\n", release_text)
        release = release_text.split("\n  release:\n", 1)[1].split("\n    runs-on:", 1)[0]
        self.assertIn("github.event_name == 'schedule'", release)
        self.assertIn(
            "github.event_name == 'workflow_dispatch' && !inputs['dry-run']", release
        )
        self.assertNotIn("github.event_name == 'push'", release)
        publish = release_text.split("\n  publish:\n", 1)[1]
        self.assertIn(
            "startsWith(github.event.head_commit.message, 'chore(release): automated version bumps and changelogs')",
            publish,
        )
        docs = (ROOT / "docs" / "RELEASE.md").read_text(encoding="utf-8")
        self.assertIn("weekly schedule (Monday 06:00 UTC)", docs)
        self.assertIn("non-dry-run manual dispatch runs the release PR batch update", docs)
        self.assertIn(".github/actions/nx-cloud-setup", docs)
        stacked_docs = (ROOT / "docs" / "STACKED_PRS.md").read_text(encoding="utf-8")
        self.assertIn(".github/actions/nx-cloud-setup", stacked_docs)

    def test_native_toolchain_setup_is_pinned_and_selected_per_consumer(self):
        action_path = ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        action_text = action_path.read_text(encoding="utf-8")
        for pinned in [
            "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce",
            "pnpm/action-setup@73e46992e05b19abd31f2f3c20e0e7370d762115",
            "actions/setup-go@d8cbb8045d7f43706b9177cceb36c1f91a6644d5",
            "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",
            "actions/setup-java@0f481fcb613427c0f801b606911222b5b6f3083a",
        ]:
            self.assertIn(pinned, action_text)
        for expected in [
            "pnpm install --frozen-lockfile",
            "go mod download",
            "sha256sum",
            "install --only-shell chromium",
            "install-deps --dry-run chromium-headless-shell",
            "install-deps chromium-headless-shell",
        ]:
            self.assertIn(expected, action_text)
        self.assertNotIn("--with-deps", action_text)
        self.assertNotIn("GITHUB_STEP_SUMMARY", action_text)
        for unsafe_pipeline in ["| grep -Fq", "| grep -Eq", "| grep -q"]:
            self.assertNotIn(unsafe_pipeline, action_text)
        self.assertNotIn('"$venv/bin" >> "$GITHUB_PATH"', action_text)
        self.assertIn('ln -sf "$venv/bin/pre-commit" "$HOME/.local/bin/pre-commit"', action_text)
        for flag in ["node", "go", "python", "java", "bicep", "functions"]:
            self.assertIn(
                f"steps.detect.outputs.{flag}_compatible != 'true'", action_text
            )
        self.assertIn('cached_sha="$(sha256sum "$dest"', action_text)
        self.assertIn("Cached Bicep CLI checksum mismatch", action_text)
        bicep_step = action_text.split("- name: Ensure verified Bicep CLI", 1)[1].split(
            "- name: Ensure Azure Functions Core Tools", 1
        )[0]
        else_branch = bicep_step.split("        else\n", 1)[1]
        self.assertLess(
            else_branch.index('cached_sha="$(sha256sum "$dest"'),
            else_branch.index('bicep_version="$("$bicep_bin" --version)"'),
        )
        self.assertIn("coverage-site-${{ runner.os }}", action_text)
        self.assertIn("path: ${{ steps.python.outputs.user_site }}", action_text)
        self.assertIn('node_version="${node_version#v}"', action_text)
        self.assertIn("sort -V", action_text)
        self.assertNotIn("| sort -V | head", action_text)

    def test_toolchain_versions_and_ci_consumer_inputs(self):
        action_text = (
            ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        ).read_text(encoding="utf-8")
        ci_text = CI.read_text(encoding="utf-8")
        bff_block = ci_text.split("\n  bff-e2e:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        self.assertIn("functions: 'true'", bff_block)
        playwright_config = (
            ROOT / "backends" / "bff" / "playwright.config.mts"
        ).read_text(encoding="utf-8")
        self.assertIn("uv run --project .. --frozen --all-packages --group dev --no-build func start --port 7071", playwright_config)
        self.assertIn("FUNCTIONS_WORKER_RUNTIME: 'python'", playwright_config)
        self.assertIn("sonar-scanner --version", ci_text)
        self.assertNotIn("azure-cli", action_text)
        self.assertNotIn("setup-workspace", action_text)

        toolchain = ROOT / ".github" / "toolchains"
        expected_versions = {
            "node-version": "24",
            "go-version": "1.27.4",
            "python-version": "3.11",
            "bicep-version": "0.48.1",
            "functions-version": "4.16.1",
            "java-version": "21",
            "sonarscanner-version": "8.5.0.16571",
            "ruff-version": "0.12.3",
            "complexipy-version": "9.0.0",
        }
        for filename, version in expected_versions.items():
            self.assertEqual((toolchain / filename).read_text().strip(), version, filename)
        for digest_file in ("bicep-linux-x64.sha256", "sonarscanner-sha256"):
            self.assertRegex(
                (toolchain / digest_file).read_text().strip(),
                r"^[0-9a-f]{64}$",
            )
        package = (ROOT / "package.json").read_text(encoding="utf-8")
        pnpm_version = (toolchain / "pnpm-version").read_text().strip()
        self.assertIn(f"pnpm@{pnpm_version}+", package)

        setup_ref = "uses: ./.github/actions/setup-native-toolchain"
        self.assertEqual(ci_text.count(setup_ref), 5)
        validate = ci_text.split("\n  validate:\n", 1)[1].split("\n  web-e2e:\n", 1)[0]
        web = ci_text.split("\n  web-e2e:\n", 1)[1].split("\n  bff-e2e:\n", 1)[0]
        bff = ci_text.split("\n  bff-e2e:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        sonar = ci_text.split("\n  sonar:\n", 1)[1].split("\n  required:\n", 1)[0]
        for expected in [
            "node: 'true'",
            "install-node-deps: 'true'",
            "go: 'true'",
            "python: 'true'",
            "python-backend: ${{ needs.preflight.outputs.needs_python_backend != 'false' }}",
            "install-pre-commit: 'true'",
            "bicep: ${{ needs.preflight.outputs.has_bicep_tasks != 'false' }}",
            "install-coverage: ${{ needs.preflight.outputs.needs_python_coverage != 'false' }}",
            "install-python-lint: ${{ needs.preflight.outputs.needs_python_lint != 'false' || needs.preflight.outputs.needs_python_coverage != 'false' }}",
        ]:
            self.assertIn(expected, validate)
        for expected in ["node: 'true'", "install-node-deps: 'true'", "go: 'true'", "playwright: 'true'"]:
            self.assertIn(expected, web)
        self.assertNotIn("bicep:", web)
        for expected in [
            "node: 'true'",
            "install-node-deps: 'true'",
            "go: 'true'",
            "python: 'true'",
            "python-backend: 'true'",
            "functions: 'true'",
        ]:
            self.assertIn(expected, bff)
        self.assertNotIn("playwright:", bff)
        for expected in ["go: 'true'", "python: 'true'", "java: 'true'"]:
            self.assertIn(expected, sonar)
        self.assertNotIn("download-go-modules", sonar)
        self.assertNotIn("node:", sonar)
        self.assertNotIn("bicep:", sonar)

    def test_cache_keys_and_scope_preflight_wiring(self):
        action_text = (
            ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        ).read_text(encoding="utf-8")
        for expected in [
            "pnpm-store-${{ runner.os }}-${{ runner.arch }}-${{ steps.node.outputs.node_version }}-${{ steps.node.outputs.pnpm_version }}",
            "go-${{ runner.os }}-${{ runner.arch }}-${{ steps.go.outputs.go_version }}-",
            "uv-${{ runner.os }}-${{ runner.arch }}-${{ steps.versions.outputs.uv }}-",
            "pip-${{ runner.os }}-${{ runner.arch }}-python-${{ steps.python.outputs.python_version }}",
            "pre-commit-env-${{ runner.os }}-${{ runner.arch }}-python-${{ steps.python.outputs.python_version }}",
            "pre-commit-venv-${{ runner.os }}-${{ runner.arch }}-python-${{ steps.python.outputs.python_version }}",
            "coverage-site-${{ runner.os }}-${{ runner.arch }}-python-${{ steps.python.outputs.python_version }}",
            "python-lint-venv-${{ runner.os }}-${{ runner.arch }}-python-${{ steps.python.outputs.python_version }}",
            "bicep-${{ runner.os }}-${{ runner.arch }}-${{ steps.versions.outputs.bicep }}",
            "functions-core-tools-${{ runner.os }}-${{ runner.arch }}-${{ steps.versions.outputs.functions }}",
            "playwright-${{ runner.os }}-${{ runner.arch }}-${{ steps.playwright.outputs.version }}",
        ]:
            self.assertIn(expected, action_text)
        for unsafe in ["path: ~/.nuget/packages/obj", "path: dist", "path: coverage", "path: ~/.ssh"]:
            self.assertNotIn(unsafe, action_text)
        for expected in [
            "install-python-lint:",
            "--require-hashes",
            "--no-deps",
            "tools/ci-cli/requirements-dev.txt",
            ".github/toolchains/ruff-version",
            ".github/toolchains/complexipy-version",
        ]:
            self.assertIn(expected, action_text)
        ci_text = CI.read_text(encoding="utf-8")
        self.assertEqual(ci_text.count("./tools/shims/ci test-affected"), 1)
        self.assertEqual(ci_text.count("./tools/shims/ci candidate-plan"), 1)
        self.assertNotIn("./tools/shims/ci plan ", ci_text)
        self.assertIn("name: Run affected dependency contracts", ci_text)
        self.assertIn("name: Plan actual candidate Nx tasks and E2E applicability", ci_text)
        self.assertIn("needs_python_backend != 'false'", ci_text)
        self.assertIn("needs_python_coverage != 'false'", ci_text)
        self.assertIn("needs_python_lint != 'false'", ci_text)
        self.assertNotIn("Record explicit unaffected web E2E no-op", ci_text)
        self.assertNotIn("Record explicit unaffected BFF E2E no-op", ci_text)
        self.assertNotIn("E2E_NOT_APPLICABLE_REASON:", ci_text)
        self.assertIn(
            "scope-mode: ${{ needs.preflight.outputs.incremental_mode }}", ci_text
        )
        self.assertIn(
            "scope-base: ${{ needs.preflight.outputs.incremental_base }}", ci_text
        )
        self.assertIn(
            "scope-head: ${{ needs.preflight.outputs.head }}", ci_text
        )
        nx_action = NX_ACTION.read_text(encoding="utf-8")
        self.assertIn("INPUT_SCOPE_MODE", nx_action)
        self.assertIn("./tools/shims/ci_resolve-scope", nx_action)
        self.assertIn("has_bicep_tasks != 'false'", ci_text)
        self.assertIn("--targets lint,build,format:check", ci_text)
        self.assertIn("--targets test:coverage", ci_text)
        self.assertIn("INCREMENTAL_BASE", ci_text)
        self.assertIn("CUMULATIVE_BASE", ci_text)
        self.assertNotIn("bicep-build-cache", ci_text)
        self.assertNotIn("Build every bicep file", ci_text)

    def test_remaining_workflows_use_native_pinned_toolchains(self):
        release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        nightly = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        sonar_workflow = (WORKFLOWS / "sonar.yml").read_text(encoding="utf-8")
        pr_report = (WORKFLOWS / "publish-pr-screenshot-report.yml").read_text(encoding="utf-8")
        teardown = (WORKFLOWS / "teardown.yml").read_text(encoding="utf-8")
        setup_ref = "uses: ./.github/actions/setup-native-toolchain"
        self.assertEqual(release.count(setup_ref), 3)
        for expected in ["node: 'true'", "install-node-deps: 'true'", "go: 'true'", "python: 'true'"]:
            self.assertIn(expected, release)
        cleanup = release.split("\n  cleanup:\n", 1)[1].split("\n  publish:\n", 1)[0]
        self.assertNotIn(setup_ref, cleanup)
        self.assertIn("uses: actions/create-github-app-token@", cleanup)
        self.assertEqual(nightly.count(setup_ref), 5)
        self.assertEqual(sonar_workflow.count(setup_ref), 2)
        self.assertIn("playwright: 'true'", nightly)
        self.assertIn("download-go-modules: 'true'", sonar_workflow)
        self.assertIn("install-coverage: 'true'", sonar_workflow)
        self.assertIn("install-python-lint: 'true'", sonar_workflow)
        self.assertIn("python-backend: 'true'", sonar_workflow)
        self.assertIn("java: 'true'", sonar_workflow)
        self.assertIn("functions: 'true'", nightly)
        self.assertIn("python-backend: 'true'", nightly)
        self.assertEqual(pr_report.count(setup_ref), 1)
        self.assertEqual(teardown.count(setup_ref), 1)
        self.assertIn("go: 'true'", teardown)
        self.assertIn("name: Verify preinstalled Azure CLI", teardown)


    def test_removed_image_workflows_and_function_toolchain_wiring(self):
        all_workflows = "\n".join(
            path.read_text(encoding="utf-8") for path in WORKFLOWS.glob("*.yml")
        )
        self.assertEqual(all_workflows.count("functions: 'true'"), 3)
        self.assertIn("functions: 'true'", (WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
        action = (
            ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("functions:", action)
        self.assertIn("azure-functions-core-tools@${EXPECTED_FUNCTIONS}", action)
        for workflow in ["ci-image-validate.yml", "workspace-image.yml"]:
            self.assertFalse((WORKFLOWS / workflow).exists())
        self.assertFalse((ROOT / "tools" / "shims" / "ci_image-scope").exists())
        scope_py = (ROOT / "tools" / "ci-cli" / "memwell_ci" / "scope.py").read_text(encoding="utf-8")
        self.assertNotIn("image_scope", scope_py)
        reports_py = (ROOT / "tools" / "ci-cli" / "memwell_ci" / "reports.py").read_text(encoding="utf-8")
        self.assertIn("CURRENT_PRODUCERS", reports_py)
        self.assertNotIn('("ci-image", "CI_IMAGE_RESULT")', reports_py)

    def test_preflight_gate_is_mandatory_read_only_and_first(self):
        ci_text = CI.read_text(encoding="utf-8")
        self.assertTrue(ci_text.startswith("name: ci\n"))
        jobs = ci_text.split("\njobs:\n", 1)[1]
        self.assertTrue(jobs.startswith("  preflight:\n"))
        preflight = ci_text.split("\n  preflight:\n", 1)[1].split(
            "\n  validate:\n", 1
        )[0]
        self.assertIn("name: Validate Nx affected dependencies", preflight)
        self.assertIn("runs-on: ubuntu-24.04", preflight)
        self.assertIn("    outputs:\n", preflight)
        outputs = [
            "plan_schema_version",
            "event_name",
            "event_ref",
            "plan_status",
            "plan_file",
            "e2e_policy",
            "head",
            "incremental_base",
            "incremental_mode",
            "incremental_reason",
            "incremental_status",
            "incremental_affected_projects",
            "incremental_affected_projects_known",
            "incremental_affected_projects_truncated",
            "incremental_affected_project_count",
            "incremental_validation_plan_status",
            "incremental_validation_plan_reason",
            "incremental_validation_conservative",
            "incremental_validation_has_tasks",
            "incremental_validation_task_count",
            "incremental_validation_targets",
            "incremental_has_python_tasks",
            "incremental_has_bicep_tasks",
            "incremental_needs_python_backend",
            "incremental_needs_python_coverage",
            "incremental_needs_python_lint",
            "cumulative_base",
            "cumulative_mode",
            "cumulative_reason",
            "cumulative_status",
            "cumulative_affected_projects",
            "cumulative_affected_projects_known",
            "cumulative_affected_projects_truncated",
            "cumulative_affected_project_count",
            "cumulative_validation_plan_status",
            "cumulative_validation_plan_reason",
            "cumulative_validation_conservative",
            "cumulative_validation_has_tasks",
            "cumulative_validation_task_count",
            "cumulative_validation_targets",
            "cumulative_has_python_tasks",
            "cumulative_has_bicep_tasks",
            "cumulative_needs_python_backend",
            "cumulative_needs_python_coverage",
            "cumulative_needs_python_lint",
            "has_python_tasks",
            "has_bicep_tasks",
            "needs_python_backend",
            "needs_python_coverage",
            "needs_python_lint",
            "has_web_e2e",
            "web_e2e_status",
            "web_e2e_reason",
            "web_e2e_task_count",
            "has_bff_e2e",
            "bff_e2e_status",
            "bff_e2e_reason",
            "bff_e2e_task_count",
        ]
        for output in outputs:
            self.assertIn(
                f"      {output}: ${{{{ steps.plan.outputs.{output} }}}}",
                preflight,
                output,
            )
        self.assertIn("timeout-minutes:", preflight)
        self.assertNotIn("environment:", preflight)
        self.assertNotIn("secrets.", preflight)
        self.assertNotIn("NX_CLOUD_ACCESS_TOKEN", preflight)
        self.assertIn("NX_NO_CLOUD: 'true'", preflight)
        self.assertIn("permissions:\n      contents: read\n      actions: read", preflight)
        for forbidden in ["checks: write", "pages: write", "id-token: write"]:
            self.assertNotIn(forbidden, preflight.split("steps:", 1)[0])
        self.assertIn("name: Run affected dependency contracts", preflight)
        self.assertIn("id: contracts", preflight)
        self.assertIn("./tools/shims/ci test-affected", preflight)
        self.assertIn("uses: ./.github/actions/resolve-ci-scope", preflight)
        for identity in ["id: scope", "id: plan"]:
            self.assertIn(identity, preflight)
        self.assertIn("./tools/shims/ci candidate-plan", preflight)
        for flag in [
            "--scope-mode",
            "--scope-reason",
            "--scope-head",
            "--scope-incremental-base",
            "--scope-cumulative-base",
            "--incremental-reason",
            "--cumulative-reason",
            "--plan-file",
        ]:
            self.assertIn(flag, preflight)
        self.assertNotIn("--scope-base", preflight)
        self.assertNotIn("--validation-mode", preflight)
        self.assertIn("--plan-file \"$CI_REPORT_DIR/ci-plan.json\"", preflight)
        for name in ["name: ci-plan", "name: ci-report-preflight", "ci report collect preflight"]:
            self.assertIn(name, preflight)
        self.assertLess(preflight.index("id: contracts"), preflight.index("id: scope"))
        self.assertLess(preflight.index("id: scope"), preflight.index("id: plan"))
        setup_block = preflight.split("- name: Set up native preflight toolchain", 1)[1].split(
            "- name: Run affected dependency contracts", 1
        )[0]
        for expected in ["node: 'true'", "install-node-deps: 'true'", "go: 'true'", "python: 'true'"]:
            self.assertIn(expected, setup_block)
        for forbidden in [
            "bicep:",
            "functions:",
            "playwright:",
            "java:",
            "install-coverage: 'true'",
            "install-pre-commit: 'true'",
        ]:
            self.assertNotIn(forbidden, setup_block)

    def test_preflight_outputs_drive_downstream_job_needs_and_contracts(self):
        ci_text = CI.read_text(encoding="utf-8")
        validate = ci_text.split("\n  validate:\n", 1)[1].split("\n  web-e2e:\n", 1)[0]
        web = ci_text.split("\n  web-e2e:\n", 1)[1].split("\n  bff-e2e:\n", 1)[0]
        bff = ci_text.split("\n  bff-e2e:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        sonar = ci_text.split("\n  sonar:\n", 1)[1].split("\n  required:\n", 1)[0]
        required = ci_text.split("\n  required:\n", 1)[1]
        self.assertIn("needs: preflight", validate)
        self.assertIn("needs: [preflight]", web)
        self.assertIn("needs: [preflight]", bff)
        self.assertIn("needs: [preflight, validate]", sonar)
        self.assertIn("needs: [preflight, validate, web-e2e, web-e2e-parallel, bff-e2e, bff-e2e-parallel, sonar]", required)
        self.assertIn("needs.preflight.result == 'success'", web)
        self.assertIn("needs.preflight.outputs.has_web_e2e != 'false'", web)
        self.assertIn("needs.preflight.result == 'success'", bff)
        self.assertIn("needs.preflight.outputs.has_bff_e2e != 'false'", bff)
        for block in (validate, web, bff, sonar, required):
            self.assertNotIn("resolve-ci-scope", block)
            self.assertNotIn("./tools/shims/ci plan ", block)
            self.assertNotIn("steps.scope.outputs", block)
            self.assertNotIn("steps.plan.outputs", block)
        self.assertIn("PREFLIGHT_RESULT: ${{ needs.preflight.result }}", required)
        for key in [
            "PREFLIGHT_PLAN_STATUS",
            "PREFLIGHT_HEAD",
            "PREFLIGHT_INCREMENTAL_MODE",
            "PREFLIGHT_INCREMENTAL_STATUS",
            "PREFLIGHT_INCREMENTAL_AFFECTED_PROJECTS_KNOWN",
            "PREFLIGHT_INCREMENTAL_VALIDATION_CONSERVATIVE",
            "PREFLIGHT_CUMULATIVE_MODE",
            "PREFLIGHT_CUMULATIVE_STATUS",
            "PREFLIGHT_CUMULATIVE_AFFECTED_PROJECTS_KNOWN",
            "PREFLIGHT_HAS_WEB_E2E",
            "PREFLIGHT_WEB_E2E_STATUS",
            "PREFLIGHT_WEB_E2E_REASON",
            "PREFLIGHT_HAS_BFF_E2E",
            "PREFLIGHT_BFF_E2E_STATUS",
            "PREFLIGHT_BFF_E2E_REASON",
            "PREFLIGHT_E2E_POLICY",
            "PREFLIGHT_EVENT_NAME",
            "PREFLIGHT_EVENT_REF",
        ]:
            self.assertEqual(required.count(f"{key}:"), 2, key)
        self.assertIn("if: ${{ !cancelled() }}", required.split("steps:", 1)[0])

    def test_dual_scope_routing_in_ci_workflow(self):
        ci_text = CI.read_text(encoding="utf-8")
        validate = ci_text.split("\n  validate:\n", 1)[1].split(
            "\n  web-e2e:\n", 1
        )[0]
        self.assertIn("name: Decide unified Nx validation scope", validate)
        self.assertIn("id: nx-scope", validate)
        self.assertIn("name: Run unified Nx validation", validate)
        self.assertIn("id: nx-validation-unified", validate)
        self.assertIn("if: steps.nx-scope.outputs.unified == 'true'", validate)
        unified = validate.split("id: nx-validation-unified", 1)[1].split(
            "id: nx-validation-incremental", 1
        )[0]
        self.assertIn("--targets lint,build,format:check,test:coverage", unified)
        self.assertIn('--report-dir "$CI_REPORT_DIR"', unified)
        self.assertIn("UNIFIED_MODE", unified)
        self.assertIn("UNIFIED_BASE", unified)
        self.assertIn("name: Run incremental Nx validation", validate)
        self.assertIn("name: Run cumulative Nx coverage validation", validate)
        self.assertIn("id: nx-validation-incremental", validate)
        self.assertIn("id: nx-validation-cumulative", validate)
        incremental = validate.split("id: nx-validation-incremental", 1)[1].split(
            "id: nx-validation-cumulative", 1
        )[0]
        cumulative = validate.split("id: nx-validation-cumulative", 1)[1].split(
            "- name: Verify mandatory coverage outputs", 1
        )[0]
        self.assertIn("if: steps.nx-scope.outputs.unified != 'true'", incremental)
        self.assertIn("if: steps.nx-scope.outputs.unified != 'true'", cumulative)
        self.assertIn("INCREMENTAL_MODE", incremental)
        self.assertIn("INCREMENTAL_BASE", incremental)
        self.assertIn("--targets lint,build,format:check", incremental)
        self.assertIn("--report-dir \"$CI_REPORT_DIR/incremental\"", incremental)
        self.assertIn("CUMULATIVE_MODE", cumulative)
        self.assertIn("CUMULATIVE_BASE", cumulative)
        self.assertIn("--targets test:coverage", cumulative)
        self.assertIn("--report-dir \"$CI_REPORT_DIR/cumulative\"", cumulative)
        self.assertIn(
            "steps.nx-scope.outputs.unified == 'true' && steps.nx-validation-unified.outcome",
            validate,
        )
        self.assertIn(
            "steps.nx-scope.outputs.unified != 'true' && steps.nx-validation-incremental.outcome",
            validate,
        )
        self.assertIn(
            "steps.nx-scope.outputs.unified != 'true' && steps.nx-validation-cumulative.outcome",
            validate,
        )
        verify = validate.split("id: verify-coverage", 1)[1].split(
            "- name: Summarize Python backend coverage", 1
        )[0]
        self.assertIn("CUMULATIVE_MODE", verify)
        self.assertIn("CUMULATIVE_BASE", verify)
        self.assertIn("HEAD", verify)
        self.assertNotIn("INCREMENTAL_BASE", verify)
        format_nx = validate.split("id: format-nx", 1)[1].split(
            "id: format-go", 1
        )[0]
        self.assertIn("INCREMENTAL_MODE", format_nx)
        self.assertIn("INCREMENTAL_BASE", format_nx)

    def test_dual_scope_e2e_and_sonar_use_preflight_outputs(self):
        ci_text = CI.read_text(encoding="utf-8")
        web = ci_text.split("\n  web-e2e:\n", 1)[1].split("\n  bff-e2e:\n", 1)[0]
        bff = ci_text.split("\n  bff-e2e:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        for block in (web, bff):
            self.assertIn("needs.preflight.outputs.incremental_mode", block)
            self.assertIn("needs.preflight.outputs.incremental_base", block)
            self.assertIn("needs.preflight.outputs.head", block)
            self.assertNotIn("needs.preflight.outputs.scope_mode", block)
            self.assertNotIn("needs.preflight.outputs.validation_mode", block)
        sonar = ci_text.split("\n  sonar:\n", 1)[1].split("\n  required:\n", 1)[0]
        self.assertIn("CUMULATIVE_MODE", sonar)
        self.assertIn("CUMULATIVE_BASE", sonar)
        self.assertIn("HEAD", sonar)

    def test_main_push_scope_evidence_and_setup_consolidation_contract(self):
        ci_text = CI.read_text(encoding="utf-8")
        resolve_action = (
            ROOT / ".github" / "actions" / "resolve-ci-scope" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("token:", resolve_action)
        self.assertIn("EVENT_REF: ${{ github.ref }}", resolve_action)
        self.assertIn("REPOSITORY: ${{ github.repository }}", resolve_action)
        self.assertIn('EVENT_NAME" == "push" && "$EVENT_REF" == "refs/heads/main"', resolve_action)
        self.assertIn("--repo \"$REPOSITORY\"", resolve_action)
        self.assertIn("--token \"$TOKEN\"", resolve_action)
        self.assertIn("--workflow-file ci.yml", resolve_action)
        preflight = ci_text.split("\n  preflight:\n", 1)[1].split(
            "\n  validate:\n", 1
        )[0]
        self.assertIn("token: ${{ github.token }}", preflight)
        self.assertIn("actions: read", preflight.split("steps:", 1)[0])
        web = ci_text.split("\n  web-e2e:\n", 1)[1].split("\n  bff-e2e:\n", 1)[0]
        bff = ci_text.split("\n  bff-e2e:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        self.assertEqual(web.count("uses: ./.github/actions/setup-native-toolchain"), 1)
        self.assertIn("playwright: 'true'", web.split("Restore Nx local cache", 1)[0])
        self.assertNotIn("Set up Playwright Chromium runtime for applicable E2E", web)
        self.assertEqual(bff.count("uses: ./.github/actions/setup-native-toolchain"), 1)
        bff_setup = bff.split("Restore Nx local cache", 1)[0]
        self.assertIn("python: 'true'", bff_setup)
        self.assertIn("python-backend: 'true'", bff_setup)
        validate = ci_text.split("\n  validate:\n", 1)[1].split(
            "\n  web-e2e:\n", 1
        )[0]
        cleanup = validate.split("- name: Ensure Nx Cloud workers are stopped", 1)[1]
        self.assertIn('"$CI_REPORT_DIR"', cleanup)
        self.assertIn('"$CI_REPORT_DIR/incremental"', cleanup)
        self.assertIn('"$CI_REPORT_DIR/cumulative"', cleanup)
        self.assertIn("name: Validate test-only Nx test targets", validate)
        self.assertIn("id: test-only-validation", validate)
        self.assertIn("./tools/shims/ci test-only-validate", validate)
        self.assertIn('--mode "$CUMULATIVE_MODE"', validate)
        self.assertIn('--base "$CUMULATIVE_BASE"', validate)
        self.assertIn("TEST_ONLY_OUTCOME: ${{ steps.test-only-validation.outcome }}", validate)

    def test_pr_sonar_uses_pinned_generic_scanner_cli(self):
        ci_text = CI.read_text(encoding="utf-8")
        preflight = ci_text.split("\n  preflight:\n", 1)[1].split(
            "\n  validate:\n", 1
        )[0]
        sonar = ci_text.split("\n  sonar:\n", 1)[1].split(
            "\n  required:\n", 1
        )[0]
        for removed in [
            "Plan conservative SonarCloud scanner mode",
            "id: sonar-plan",
            "./tools/shims/ci sonar-plan",
            "ci-sonar-plan",
            "sonar-plan.json",
            "sonar_scanner_mode",
            "sonar_classification",
            "sonar_reason",
            "sonar_fallback_reason",
            "sonar_build_required",
            "sonar_build_free_eligible",
            "sonar_proof",
        ]:
            self.assertNotIn(removed, preflight)
            self.assertNotIn(removed, ci_text)
        self.assertIn("SONAR_SCANNER_TOOL: sonarscanner-cli", sonar)
        self.assertIn("SONAR_SCANNER_MODE: full-sonarscanner-cli", sonar)
        self.assertIn("SONAR_SCANNER_CLASSIFICATION: full-scope", sonar)
        self.assertIn(
            "SONAR_SCANNER_REASON: pinned-sonarscanner-cli-full-scope", sonar
        )
        self.assertIn(
            "SONAR_SCANNER_METADATA_PATH: .sonarqube/report-task.txt", sonar
        )
        self.assertIn(
            "SONAR_SCANNER_VERSION: ${{ steps.sonar-install.outputs.version }}", sonar
        )
        self.assertIn(
            "SONAR_SCANNER_INSTALL_OUTCOME: ${{ steps.sonar-install.outcome }}", sonar
        )
        self.assertIn("SONAR_SCAN_OUTCOME: ${{ steps.sonar-scan.outcome }}", sonar)
        self.assertIn("SONAR_VERIFY_OUTCOME: ${{ steps.sonar-verify.outcome }}", sonar)
        self.assertNotIn("SONAR_SCANNER_FALLBACK_REASON", sonar)
        self.assertNotIn("SONAR_SCANNER_BUILD_REQUIRED", sonar)
        self.assertNotIn("SONAR_SCANNER_BUILD_FREE_ELIGIBLE", sonar)
        self.assertNotIn("needs.preflight.outputs.sonar_", sonar)
        self.assertIn("id: sonar-scan", sonar)
        self.assertIn('sonar-scanner "${SCAN_ARGS[@]}"', sonar)
        self.assertIn('test -s "$METADATA_FILE"', sonar)
        self.assertIn('"-Dsonar.scanner.metadataFilePath=${METADATA_FILE}"', sonar)
        self.assertIn('"-Dsonar.qualitygate.wait=true"', sonar)
        self.assertIn('"-Dsonar.qualitygate.timeout=300"', sonar)
        self.assertIn('"-Dsonar.pullrequest.base=${SONAR_PR_BASE}"', sonar)
        self.assertIn('"-Dsonar.scm.revision=${HEAD_SHA}"', sonar)
        self.assertIn("./tools/shims/ci_verify-sonar-gate", sonar)
        self.assertIn("--metadata .sonarqube/report-task.txt", sonar)
        self.assertIn("actions/setup-java", (
            ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        ).read_text(encoding="utf-8"))
        self.assertIn("java: 'true'", sonar)
        self.assertIn(
            "if: ${{ !cancelled() && needs.preflight.result == 'success' && needs.validate.result == 'success' && (github.event_name == 'merge_group' || (github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository)) }}",
            sonar,
        )
        for forbidden in ["--skip-nx-cache", "nx build MemoryWell"]:
            self.assertNotIn(forbidden, sonar)
        for retained in ["sonarcloud.io", "sonar.qualitygate.wait=true", "sonar.qualitygate.timeout=300"]:
            self.assertIn(retained, sonar)

    def test_sonar_phase_timing_is_bounded_and_preserves_analysis_gate(self):
        ci_text = CI.read_text(encoding="utf-8")
        sonar = ci_text.split("\n  sonar:\n", 1)[1].split(
            "\n  required:\n", 1
        )[0]
        setup_action = (
            ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertNotIn("TIMING_START_FILE", setup_action)
        self.assertIn("name: Record Sonar preparation start", sonar)
        self.assertIn("SONAR_TIMING_START_FILE: .sonarqube-timing-start", sonar)
        self.assertIn('date +%s%3N > "$SONAR_TIMING_START_FILE"', sonar)
        for env_name in [
            "SONAR_PREPARE_MS",
            "SONAR_SCANNER_INSTALL_MS",
            "SONAR_SCAN_MS",
            "SONAR_VERIFY_MS",
            "SONAR_TOTAL_MS",
        ]:
            self.assertIn(f'echo "{env_name}=', sonar)
        self.assertNotIn("SONAR_TIMING_START_FILE=", CI.read_text(encoding="utf-8").split(
            "\n  preflight:\n", 1
        )[1])
        collect_block = sonar.split("- name: Collect structured SonarCloud report", 1)[1]
        self.assertLess(
            collect_block.index('echo "SONAR_TOTAL_MS='),
            collect_block.index("./tools/shims/ci report collect sonar"),
        )
        self.assertIn(
            'SONAR_TOTAL_MS="${total_ms}" ./tools/shims/ci report collect sonar',
            collect_block,
        )
        for required_command in [
            'sonar-scanner "${SCAN_ARGS[@]}"',
            "sonar-scanner --version",
            "./tools/shims/ci_verify-sonar-gate",
            "sonar.qualitygate.wait=true",
            'test -s "$METADATA_FILE"',
        ]:
            self.assertIn(required_command, sonar)
        for forbidden in [
            "RunAnalyzers=false",
            "SkipFrontendBuild=true",
            "continue-on-error: true",
            "--no-incremental",
            "DeleteReport",
        ]:
            self.assertNotIn(forbidden, sonar)
        self.assertIn("phase_end_ms", sonar)
        self.assertIn('>> "$GITHUB_ENV"', sonar)

    def test_sonar_preinstalled_node_and_module_setup(self):
        ci_text = CI.read_text(encoding="utf-8")
        sonar = ci_text.split("\n  sonar:\n", 1)[1].split(
            "\n  required:\n", 1
        )[0]
        for expected in [
            'node_bin="$(command -v node || true)"',
            'node_version="$("${node_bin:-false}" --version 2>/dev/null || true)"',
            "node_major == 24 || (node_major == 22 && node_minor >= 12)",
            '"-Dsonar.nodejs.executable=${node_bin}"',
            "Using preinstalled Node.js",
        ]:
            self.assertIn(expected, sonar)
        self.assertNotIn("download-go-modules", sonar)
        self.assertIn("go: 'true'", sonar)
        self.assertIn("java: 'true'", sonar)
        self.assertIn("sonar.qualitygate.wait=true", sonar)
        self.assertIn('sonar-scanner "${SCAN_ARGS[@]}"', sonar)
        self.assertIn("./tools/shims/ci_verify-sonar-gate", sonar)

    def test_nightly_full_e2e_rename_and_baseline_migration(self):
        self.assertFalse((WORKFLOWS / "nightly-web-screenshots.yml").exists())
        nightly = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        self.assertTrue(nightly.startswith("name: nightly-e2e\n"))
        self.assertIn("  push:\n    branches: [main]\n", nightly)
        self.assertIn("group: nightly-e2e", nightly)
        self.assertIn("cancel-in-progress: false", nightly)
        self.assertIn("cron: '0 3 * * *'", nightly)
        self.assertIn("workflow_dispatch:", nightly)
        self.assertIn("\n  gate:\n", nightly)
        self.assertIn("\n  web-screenshots:\n", nightly)
        self.assertIn("\n  bff-e2e:\n", nightly)
        self.assertIn("\n  screenshot-report:\n", nightly)
        bff = nightly.split("\n  bff-e2e:\n", 1)[1].split(
            "\n  screenshot-report:\n", 1
        )[0]
        self.assertIn("needs: gate", bff.split("steps:", 1)[0])
        self.assertIn("pnpm exec nx run-many -t e2e --projects=tag:platform:python", bff)
        for artifact in ["playwright-report-bff", "playwright-test-output-bff"]:
            self.assertIn(f"name: {artifact}", bff)
        self.assertIn("name: BFF E2E tests", bff)
        self.assertIn("### BFF E2E tests", bff)
        report = nightly.split("\n  screenshot-report:\n", 1)[1]
        self.assertIn(
            "needs: [gate, e2e-plan, web-screenshots, web-screenshots-parallel]",
            report,
        )
        self.assertIn("uses: ./.github/actions/publish-screenshot-report", report)
        self.assertIn(
            "find dist/.playwright/screenshots -type f -name '*.png' -print -quit",
            report,
        )
        self.assertIn("group: screenshot-report-pages", report)
        self.assertIn("name: github-pages", report)
        action = (
            ROOT / ".github" / "actions" / "download-screenshot-baseline" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("default: nightly-e2e.yml,nightly-web-screenshots.yml,ci.yml", action)
        cli_go = (ROOT / "tools" / "memwell-cli" / "internal" / "cli" / "cli.go").read_text(
            encoding="utf-8"
        )
        self.assertIn("nightly-e2e.yml,nightly-web-screenshots.yml,ci.yml", cli_go)

    def test_nightly_gate_main_push_policy_and_preserved_full_runs(self):
        nightly = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        self.assertIn(
            "\non:\n  push:\n    branches: [main]\n  schedule:\n    - cron: '0 3 * * *'\n  workflow_dispatch:\n",
            nightly,
        )
        self.assertNotIn("paths:", nightly.split("\njobs:\n", 1)[0])
        gate = nightly.split("\n  gate:\n", 1)[1].split("\n  web-screenshots:\n", 1)[0]
        gate_header = gate.split("steps:", 1)[0]
        self.assertIn("name: Check screenshot-report affected", gate)
        self.assertIn("timeout-minutes: 10", gate)
        self.assertIn("permissions:\n      contents: read", gate)
        for forbidden in ["pages: write", "id-token: write", "issues: write", "pull-requests: write"]:
            self.assertNotIn(forbidden, gate_header)
        self.assertNotIn("environment:", gate_header)
        self.assertIn("NX_NO_CLOUD: 'true'", gate_header)
        self.assertIn("NX_CLOUD_ENABLED: 'false'", gate_header)
        self.assertIn("eligible: ${{ steps.gate.outputs.eligible }}", gate_header)
        self.assertIn("reason: ${{ steps.gate.outputs.reason }}", gate_header)
        fetch_expression = "${{ github.event_name == 'push' && '0' || '1' }}"
        self.assertIn(f"fetch-depth: {fetch_expression}", gate)
        self.assertEqual(evaluate_template(fetch_expression, {"event_name": "push"}), "0")
        self.assertEqual(evaluate_template(fetch_expression, {"event_name": "schedule"}), "1")
        self.assertEqual(
            evaluate_template(fetch_expression, {"event_name": "workflow_dispatch"}), "1"
        )
        self.assertNotIn("uses: ./.github/actions/nx-cloud-setup", gate)
        setup_block = gate.split("- name: Set up native gate toolchain", 1)[1].split(
            "\n      - name:", 1
        )[0]
        self.assertIn("if: ${{ github.event_name == 'push' }}", setup_block)
        self.assertIn("node: 'true'", setup_block)
        self.assertIn("install-node-deps: 'true'", setup_block)
        for forbidden_input in ["go: 'true'", "python: 'true'", "functions: 'true'", "playwright: 'true'"]:
            self.assertNotIn(forbidden_input, setup_block)
        self.assertIn("./tools/shims/ci nightly-gate", gate)
        self.assertIn('--event-name "$EVENT_NAME"', gate)
        self.assertIn('--ref "$EVENT_REF"', gate)
        self.assertIn('--base-sha "$BEFORE_SHA"', gate)
        self.assertIn('--head-sha "$AFTER_SHA"', gate)
        self.assertIn('--github-output "$GITHUB_OUTPUT"', gate)
        self.assertIn('--summary-file "$GITHUB_STEP_SUMMARY"', gate)

    def test_nightly_gate_blocks_heavy_jobs_on_eligibility(self):
        nightly = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        heavy_jobs = {}
        for name, end in [
            ("web-screenshots", "bff-e2e"),
            ("bff-e2e", "screenshot-report"),
        ]:
            heavy_jobs[name] = nightly.split(f"\n  {name}:\n", 1)[1].split(
                f"\n  {end}:\n", 1
            )[0].split("steps:", 1)[0]
        for name, header in heavy_jobs.items():
            with self.subTest(job=name):
                self.assertIn("needs: gate", header)
                self.assertIn("needs.gate.result == 'success'", header)
                self.assertIn("needs.gate.outputs.eligible == 'true'", header)
        report_header = nightly.split("\n  screenshot-report:\n", 1)[1].split("steps:", 1)[0]
        self.assertIn(
            "needs: [gate, e2e-plan, web-screenshots, web-screenshots-parallel]",
            report_header,
        )
        self.assertIn("!cancelled()", report_header)
        self.assertIn("needs.gate.result == 'success'", report_header)
        self.assertIn("needs.gate.outputs.eligible == 'true'", report_header)

    def test_nightly_gate_contract_preserves_baseline_publication_and_concurrency(self):
        nightly = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        blocks = concurrency_blocks(nightly)
        nightly_group = next(block for block in blocks if block["group"] == "nightly-e2e")
        self.assertEqual(nightly_group["cancel-in-progress"], "false")
        report = nightly.split("\n  screenshot-report:\n", 1)[1]
        self.assertIn("group: screenshot-report-pages", report)
        self.assertIn("cancel-in-progress: false", report)
        self.assertIn("name: github-pages", report)
        self.assertIn("Download screenshot baseline", nightly)
        self.assertIn("uses: ./.github/actions/download-screenshot-baseline", nightly)
        self.assertIn("Compare web screenshots with baseline", nightly)
        self.assertIn("uses: ./.github/actions/write-screenshot-provenance", nightly)
        self.assertIn("scope: full", nightly)
        self.assertIn("Check for captured screenshots", report)
        self.assertIn("if: steps.screenshots.outputs.present == 'true'", report)
        self.assertEqual(nightly.count("uses: ./.github/actions/publish-screenshot-report"), 1)
        self.assertNotIn("publish-pr-screenshot-report", nightly)
        baseline_action = (
            ROOT / ".github" / "actions" / "download-screenshot-baseline" / "action.yml"
        ).read_text(encoding="utf-8")
        default_line = next(
            line for line in baseline_action.splitlines() if "nightly-e2e.yml" in line
        )
        self.assertIn("nightly-e2e.yml,nightly-web-screenshots.yml,ci.yml", default_line)
        self.assertIn("screenshot-baseline.outputs", nightly)
        self.assertNotIn("nx-cache-save", nightly)
        self.assertNotIn("actions/deploy-pages", nightly)

    def test_pr_screenshot_publisher_precheck_and_trust_boundaries(self):
        text = (WORKFLOWS / "publish-pr-screenshot-report.yml").read_text(encoding="utf-8")
        self.assertIn("workflows: [ci]", text)
        self.assertIn("branches-ignore: [main]", text)
        self.assertNotIn("pull_request_target", text)
        precheck = text.split("\n  precheck:\n", 1)[1].split("\n  publish:\n", 1)[0]
        publish = text.split("\n  publish:\n", 1)[1]
        self.assertNotIn("environment:", precheck)
        self.assertNotIn("concurrency:", precheck)
        self.assertIn("continue-on-error: true", precheck)
        for permission in ["pull-requests: read", "actions: read", "contents: read"]:
            self.assertIn(permission, precheck)
        for forbidden in ["pages: write", "id-token: write", "issues: write", "pull-requests: write"]:
            self.assertNotIn(forbidden, precheck.split("steps:", 1)[0])
        self.assertIn("pr-screenshot-precheck", precheck)
        self.assertIn("--github-output \"$GITHUB_OUTPUT\"", precheck)
        self.assertIn(
            "if: ${{ needs.precheck.result == 'success' && needs.precheck.outputs.eligible == 'true' }}",
            publish,
        )
        self.assertIn("name: github-pages", publish)
        self.assertIn("group: screenshot-report-pages", publish)
        self.assertIn("cancel-in-progress: false", publish)
        self.assertIn("pages: write", publish)
        self.assertIn("id-token: write", publish)
        self.assertNotIn("Resolve pull request", publish)
        self.assertEqual(publish.count("pr-screenshot-recheck"), 2)
        for expected in [
            "pr-number: ${{ needs.precheck.outputs.pr_number }}",
            "gallery-url: ${{ needs.precheck.outputs.gallery_url }}",
            "run-url: ${{ github.event.workflow_run.html_url }}",
            "name: web-screenshots",
            "name: web-screenshot-diff",
            "needs.precheck.outputs.diff_artifact == 'valid'",
            "continue-on-error: true",
            "actions/checkout@",
        ]:
            self.assertIn(expected, publish)

    def test_pr_dashboard_publisher_supports_report_without_screenshots(self):
        workflow = (WORKFLOWS / "publish-pr-screenshot-report.yml").read_text(
            encoding="utf-8"
        )
        action = (
            ROOT / ".github" / "actions" / "publish-screenshot-report" / "action.yml"
        ).read_text(encoding="utf-8")
        for expected in [
            "outputs:\n      eligible: ${{ steps.eligibility.outputs.eligible }}",
            "report_available: ${{ steps.eligibility.outputs.report_available }}",
            "screenshots: ${{ steps.eligibility.outputs.screenshots }}",
            "name: ci-report-workflow",
            "needs.precheck.outputs.report_available == 'true'",
            "needs.precheck.outputs.screenshots == 'valid'",
            "needs.precheck.outputs.diff_artifact == 'valid'",
            "dashboard-report: ${{ needs.precheck.outputs.report_available == 'true'",
            "screenshots: ${{ needs.precheck.outputs.screenshots }}",
            "pr-title: ${{ needs.precheck.outputs.pr_title }}",
            "run-conclusion: ${{ github.event.workflow_run.conclusion }}",
            "--run-id",
            "--run-attempt",
            "python: 'true'",
        ]:
            self.assertIn(expected, workflow)
        for expected in [
            "ci report public-projection",
            "pnpm exec nx build ci-dashboard",
            "--app-dir dist/apps/ci-dashboard/browser",
            "Generate dashboard-only report assets",
            "dist/ci-dashboard/report/dashboard.json",
            "Screenshots not included for this report",
            "Screenshots: not captured or not applicable for this change.",
            "memorywell-screenshot-report",
            "CI gate:",
            "candidate",
            "affectedProjectCount",
        ]:
            self.assertIn(expected, action)
        self.assertNotIn("Skipping screenshot report publication", workflow)
        self.assertNotIn("No captured screenshots were downloaded; skipping toolchain setup", workflow)

    def test_pr_screenshot_publisher_runs_in_trusted_order(self):
        text = (WORKFLOWS / "publish-pr-screenshot-report.yml").read_text(encoding="utf-8")
        publish = text.split("\n  publish:\n", 1)[1]
        ordered_markers = [
            ("checkout", publish.index("Check out trusted default branch")),
            ("recheck", publish.index("Recheck pull request candidate is current")),
            ("download", publish.index("Download web screenshot artifacts from CI run")),
            ("check", publish.index("Check for captured screenshots")),
            ("toolchain", publish.index("Set up native screenshot report toolchain")),
            ("cloud", publish.index("Set up Nx Cloud")),
            ("final-recheck", publish.index("Recheck pull request candidate before deploy and comment")),
            ("action", publish.index("uses: ./.github/actions/publish-screenshot-report")),
        ]
        for (left_name, left), (right_name, right) in zip(ordered_markers, ordered_markers[1:]):
            self.assertLess(left, right, f"{left_name} must precede {right_name}")
        self.assertIn("repository: peterjokumsen/memorywell", publish)
        self.assertNotIn("ref: ${{ github.event.repository.default_branch }}", text)
        self.assertIn("persist-credentials: false", publish)

    def test_standalone_main_sonar_workflow_contract(self):
        sonar = (WORKFLOWS / "sonar.yml").read_text(encoding="utf-8")
        self.assertTrue(sonar.startswith("name: sonar\n"))
        self.assertIn("  push:\n    branches: [main]\n", sonar)
        self.assertIn("  workflow_dispatch:\n", sonar)
        self.assertIn("group: sonar-${{ github.ref }}", sonar)
        self.assertIn("cancel-in-progress: true", sonar)
        self.assertEqual(sonar.count("timeout-minutes:"), 2)
        self.assertEqual(
            sonar.count("uses: ./.github/actions/verify-main-sonar-candidate"), 3
        )
        self.assertIn("expected-sha: ${{ github.sha }}", sonar)
        self.assertIn("event-name: ${{ github.event_name }}", sonar)
        self.assertIn("event-ref: ${{ github.ref }}", sonar)
        coverage = sonar.split("\n  coverage:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        scan = sonar.split("\n  sonar:\n", 1)[1]
        self.assertIn("name: Full workspace test coverage", coverage)
        self.assertIn("permissions:\n      contents: read", coverage)
        self.assertIn("--mode full", coverage)
        self.assertIn("--targets test:coverage", coverage)
        self.assertNotIn("affected", coverage)
        self.assertIn("./tools/shims/ci verify-coverage --scope-mode full", coverage)
        self.assertIn("./tools/shims/ci sonar-coverage write", coverage)
        self.assertIn("coverage/sonar-provenance.json", coverage)
        self.assertIn("name: coverage", coverage)
        self.assertIn("name: coverage", scan)
        self.assertIn("name: Main SonarCloud analysis", scan)
        self.assertIn("needs: coverage", scan)
        self.assertIn("id-token: write", scan)
        self.assertIn("./tools/shims/ci sonar-coverage verify", scan)
        self.assertIn(
            '--expected-candidate-sha "$CANDIDATE_SHA"', scan
        )
        self.assertIn('--expected-run-id "$GITHUB_RUN_ID"', scan)
        self.assertIn('--expected-run-attempt "$GITHUB_RUN_ATTEMPT"', scan)
        self.assertIn("ref: ${{ github.sha }}", sonar)
        self.assertNotIn("github.event.pull_request.head.sha", sonar)


    def test_standalone_main_sonar_scanner_cli_steps(self):
        sonar = (WORKFLOWS / "sonar.yml").read_text(encoding="utf-8")
        coverage = sonar.split("\n  coverage:\n", 1)[1].split("\n  sonar:\n", 1)[0]
        scan = sonar.split("\n  sonar:\n", 1)[1]
        for source_step in [
            "Record Sonar preparation start",
            "Cache SonarQube packages",
            "Cache pinned SonarScanner CLI",
            "Install pinned SonarScanner CLI",
            "Authenticate to SonarCloud (secretless)",
            "Run SonarCloud analysis",
            "Verify SonarCloud quality gate",
            "Collect structured SonarCloud report",
        ]:
            self.assertIn(f"- name: {source_step}", scan)
        for required_command in [
            'sonar-scanner "${SCAN_ARGS[@]}"',
            "sha256sum",
            "actions/setup-java",
            "./tools/shims/ci_verify-sonar-gate",
            "sonar.qualitygate.wait=true",
            '"-Dsonar.scanner.metadataFilePath=${METADATA_FILE}"',
        ]:
            if required_command == "actions/setup-java":
                action_text = (
                    ROOT / ".github" / "actions" / "setup-native-toolchain" / "action.yml"
                ).read_text(encoding="utf-8")
                self.assertIn(required_command, action_text)
            else:
                self.assertIn(required_command, scan)
        for forbidden in [
            "RunAnalyzers=false",
            "SkipFrontendBuild=true",
            "continue-on-error: true",
            "--no-incremental",
        ]:
            self.assertNotIn(forbidden, scan.lower())
        self.assertIn("GITHUB_STEP_SUMMARY", coverage)
        self.assertIn("GITHUB_STEP_SUMMARY", scan)
        self.assertNotIn("pull_request_target", sonar)
        self.assertNotIn("NX_CLOUD_ACCESS_TOKEN", sonar)
        # Recheck the current main candidate immediately before scanning.
        self.assertLess(
            scan.index("Recheck current main candidate before scanning"),
            scan.index("id: sonar-scan"),
        )

    def test_ci_sonar_job_is_pr_merge_group_only_without_preflight_planning(self):
        ci_text = CI.read_text(encoding="utf-8")
        preflight = ci_text.split("\n  preflight:\n", 1)[1].split(
            "\n  validate:\n", 1
        )[0]
        self.assertNotIn("sonar-plan", preflight)
        self.assertNotIn("ci-sonar-plan", ci_text)
        sonar = ci_text.split("\n  sonar:\n", 1)[1].split("\n  required:\n", 1)[0]
        self.assertNotIn("github.event_name == 'push'", sonar)
        self.assertIn("github.event_name == 'merge_group'", sonar)
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", sonar)
        self.assertIn("needs: [preflight, validate]", sonar)

    def test_reusable_e2e_workflow_foundation_contract(self):
        text = (WORKFLOWS / "e2e.yml").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("name: e2e\n"))
        header = text.split("\njobs:\n", 1)[0]
        self.assertIn("\non:\n  workflow_call:\n", header)
        for forbidden_event in [
            "\n  push:",
            "\n  pull_request:",
            "\n  schedule:",
            "\n  workflow_dispatch:",
        ]:
            self.assertNotIn(forbidden_event, header)
        self.assertNotIn("pull_request_target", text)
        self.assertIn("permissions:\n  contents: read", header)
        for required_input in [
            "suite:",
            "platform:",
            "matrix:",
            "manifest:",
            "execution-mode:",
            "max-parallel:",
            "candidate-sha:",
            "capture-screenshots:",
            "nx-cloud-enabled:",
            "nx-no-cloud:",
            "fresh-validation:",
        ]:
            self.assertIn(required_input, header)
        self.assertIn("default: '3'", header)
        self.assertIn("NX_CLOUD_ACCESS_TOKEN:", header)
        self.assertIn("NX_CLOUD_READ_TOKEN:", header)
        self.assertIn("./tools/shims/ci e2e-config", text)
        self.assertIn("./tools/shims/ci e2e-matrix validate", text)
        self.assertIn("./tools/shims/ci e2e-matrix project-evidence", text)
        self.assertIn("fromJSON(inputs.matrix)", text)
        self.assertIn("fromJSON(inputs.max-parallel)", text)
        self.assertIn("fail-fast: false", text)
        self.assertEqual(text.count("runs-on: ubuntu-24.04"), 4)
        self.assertIn("id: execute-serial-full", text)
        self.assertIn("id: execute-serial-affected", text)
        self.assertIn("--parallel=1", text)
        self.assertIn('pnpm exec nx run "${PROJECT}:${TARGET}"', text)
        self.assertIn("nx run-many -t e2e --projects=\"tag:platform:${E2E_PLATFORM}\"", text)
        self.assertIn("name: e2e-project-${{ inputs.suite }}-${{ matrix.project }}", text)
        self.assertIn("dist/.playwright/screenshots", text)
        self.assertIn("actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f", text)
        self.assertNotIn("actions/checkout@v", text)
        self.assertNotIn("Workflow run", text)
        self.assertNotIn("container:", text)
        self.assertNotIn("secrets: inherit", text)
        # Each matrix job is isolated and never receives a shell-interpolated
        # project name; the value is passed through an env var and validated.
        self.assertIn("PROJECT: ${{ matrix.project }}", text)
        self.assertNotIn('nx run "${{ matrix.project', text)
        self.assertNotIn("if: always()\n        uses: actions/upload-artifact", text)

    def test_parallel_e2e_ci_caller_integration_contract(self):
        ci_text = CI.read_text(encoding="utf-8")
        self.assertIn("e2e-execution-mode:", ci_text)
        self.assertIn("Validate E2E execution configuration", ci_text)
        self.assertIn("./tools/shims/ci e2e-config", ci_text)
        for output in [
            "web_e2e_matrix",
            "web_e2e_manifest",
            "bff_e2e_matrix",
            "bff_e2e_manifest",
            "e2e_execution_mode",
            "e2e_max_parallel",
        ]:
            self.assertIn(f"      {output}: ${{{{ steps", ci_text, output)
        preflight = ci_text.split("\n  preflight:\n", 1)[1].split(
            "\n  validate:\n", 1
        )[0]
        self.assertLess(preflight.index("id: e2e-config"), preflight.index("id: plan"))
        self.assertIn("e2e_execution_mode == 'serial'", ci_text)
        self.assertIn("e2e_execution_mode == 'parallel'", ci_text)
        self.assertEqual(ci_text.count("uses: ./.github/workflows/e2e.yml"), 2)
        web_parallel = ci_text.split("\n  web-e2e-parallel:\n", 1)[1].split(
            "\n  bff-e2e-parallel:\n", 1
        )[0]
        bff_parallel = ci_text.split("\n  bff-e2e-parallel:\n", 1)[1].split(
            "\n  sonar:\n", 1
        )[0]
        for block, suite in ((web_parallel, "web"), (bff_parallel, "bff")):
            self.assertIn(f"suite: {suite}", block)
            self.assertIn("uses: ./.github/workflows/e2e.yml", block)
            self.assertIn("checks: write", block)
            self.assertIn("matrix: ${{ needs.preflight.outputs.", block)
            self.assertIn("manifest: ${{ needs.preflight.outputs.", block)
            self.assertIn("structured-report: true", block)
            self.assertIn("NX_CLOUD_ACCESS_TOKEN: ${{ secrets.NX_CLOUD_ACCESS_TOKEN }}", block)
            self.assertNotIn("environment:", block)
            self.assertNotIn("steps:", block)
        self.assertIn(
            "capture-screenshots: ${{ github.event_name == 'pull_request' }}",
            web_parallel,
        )
        self.assertIn(
            "visual-comparison: ${{ github.event_name == 'pull_request' }}",
            web_parallel,
        )
        self.assertIn("capture-screenshots: false", bff_parallel)
        required = ci_text.split("\n  required:\n", 1)[1]
        self.assertIn(
            "needs: [preflight, validate, web-e2e, web-e2e-parallel, bff-e2e, bff-e2e-parallel, sonar]",
            required,
        )
        combined_web = (
            "WEB_E2E_RESULT: ${{ needs['web-e2e-parallel'].result != 'skipped' "
            "&& needs['web-e2e-parallel'].result || needs['web-e2e'].result }}"
        )
        combined_bff = (
            "BFF_E2E_RESULT: ${{ needs['bff-e2e-parallel'].result != 'skipped' "
            "&& needs['bff-e2e-parallel'].result || needs['bff-e2e'].result }}"
        )
        self.assertEqual(required.count(combined_web), 2)
        self.assertEqual(required.count(combined_bff), 2)

    def test_parallel_e2e_nightly_integration_contract(self):
        nightly = (WORKFLOWS / "nightly-e2e.yml").read_text(encoding="utf-8")
        self.assertIn("e2e-execution-mode:", nightly)
        self.assertIn("skip-report-publication:", nightly)
        self.assertIn("Validate E2E execution configuration", nightly)
        self.assertIn("./tools/shims/ci e2e-config", nightly)
        self.assertEqual(nightly.count("uses: ./.github/workflows/e2e.yml"), 2)
        nightly_gate = nightly.split("\n  gate:\n", 1)[1].split(
            "\n  web-screenshots:\n", 1
        )[0]
        self.assertIn("e2e_execution_mode", nightly_gate)
        self.assertIn("e2e_max_parallel", nightly_gate)
        for job in ["web-screenshots", "bff-e2e"]:
            block = nightly.split(f"\n  {job}:\n", 1)[1].split(
                "\n  screenshot-report:\n", 1
            )[0]
            self.assertIn(
                "e2e_execution_mode == 'serial'", block.split("steps:", 1)[0], job
            )
        plan = nightly.split("\n  e2e-plan:\n", 1)[1].split(
            "\n  web-screenshots-parallel:\n", 1
        )[0]
        self.assertIn("./tools/shims/ci e2e-plan", plan)
        self.assertIn("name: nightly-e2e-plan", plan)
        for output in [
            "has_web_e2e",
            "web_e2e_matrix",
            "web_e2e_manifest",
            "has_bff_e2e",
            "bff_e2e_matrix",
            "bff_e2e_manifest",
        ]:
            self.assertIn(output, plan)
        report = nightly.split("\n  screenshot-report:\n", 1)[1]
        self.assertIn(
            "needs: [gate, e2e-plan, web-screenshots, web-screenshots-parallel]",
            report.split("steps:", 1)[0],
        )
        self.assertIn(
            "inputs['skip-report-publication'] != true", report.split("steps:", 1)[0]
        )
        for expected in [
            "pnpm exec nx run-many -t e2e --projects=tag:platform:angular --parallel=1",
            "pnpm exec nx run-many -t e2e --projects=tag:platform:python --parallel=1",
        ]:
            self.assertIn(expected, nightly)

    def test_parallel_e2e_fan_in_and_finalize_action_contract(self):
        reusable = (WORKFLOWS / "e2e.yml").read_text(encoding="utf-8")
        finalize_action = (
            ROOT / ".github" / "actions" / "e2e-finalize" / "action.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("\n  finalize:\n", reusable)
        self.assertIn("needs: [prepare, execute-project]", reusable)
        for expected in [
            "e2e-project-${{ inputs.suite }}-*",
            "merge-multiple: true",
            "ci e2e-matrix validate-results",
            '--projects-result "$PROJECTS_RESULT"',
            "id: validate-results",
            "continue-on-error: true",
            "Fail on incomplete or failed E2E project results",
            "steps.validate-results.outputs.capture_outcome",
            "steps.execute-project",
            "uses: ./.github/actions/e2e-finalize",
        ]:
            self.assertIn(expected, reusable)
        for expected in [
            "name: playwright-report-${{ inputs.suite }}",
            "name: playwright-test-output-${{ inputs.suite }}",
            "name: web-screenshots",
            "name: web-screenshot-diff",
            "name: ci-report-web-e2e",
            "name: ci-report-bff-e2e",
            "ci report collect web-e2e",
            "ci report collect bff-e2e",
            "uses: ./.github/actions/download-screenshot-baseline",
            "uses: ./.github/actions/write-screenshot-provenance",
            "uses: dorny/test-reporter@cfe4f467e06cc05e761e95598cef167f4cdde525",
            "Download screenshot baseline",
            "visual-diff compare",
            "visual-diff summary",
            "CAPTURE_OUTCOME: ${{ inputs.capture-outcome }}",
            "E2E_OUTCOME: ${{ inputs.capture-outcome }}",
            "actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f",
        ]:
            self.assertIn(expected, finalize_action)
        self.assertNotIn("GITHUB_ENV", finalize_action)
        self.assertNotIn("pull_request_target", finalize_action)
        self.assertNotIn("secrets.", finalize_action)
        self.assertIn(
            "VISUAL_APPLICABLE: ${{ inputs.visual-comparison }}", finalize_action
        )
        self.assertNotIn("git push", finalize_action)
        self.assertEqual(finalize_action.count("      run: |"), 5)
        self.assertEqual(finalize_action.count("      shell: bash"), 5)
        self.assertIn("E2E_PLATFORM: ${{ inputs.platform }}", reusable)
        self.assertNotRegex(reusable, r"(?m)^\s+PLATFORM:")
        self.assertNotIn("$PLATFORM", reusable)
        self.assertIn("--root .", reusable)
        self.assertIn("dist/.playwright/backends/*/junit.xml", reusable)
        self.assertNotIn("backends/${{ matrix.project }}", reusable)

    def test_ci_cli_shims_exist_and_forward_help(self):
        shims = [
            "ci",
            "ci_resolve-scope",
            "ci_verify-sonar-gate",
            "ci_release",
            "ci_pr-watch",
            "ci_pr-diagnose",
            "ci_attempts",
        ]
        for name in shims:
            path = ROOT / "tools" / "shims" / name
            self.assertTrue(path.is_file(), name)
            self.assertTrue(os.access(path, os.X_OK), name)
            completed = subprocess.run(
                [str(path), "--help"],
                cwd="/tmp",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, f"{name}: {completed.stderr}")


if __name__ == "__main__":
    unittest.main()
