from __future__ import annotations

import json
import unittest
from pathlib import Path

from memwell_ci import sonar_local

ROOT = Path(__file__).resolve().parents[3]
SONAR_DOC = ROOT / "docs" / "SONAR.md"
REPORTING_DOC = ROOT / "docs" / "CI_REPORTING.md"
AGENTS = ROOT / "AGENTS.md"
IMPLEMENT = ROOT / ".agents" / "workflows" / "implement.md"
NX_DOC = ROOT / "docs" / "NX_WORKSPACE.md"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sonar-local" / "released"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


class SonarLocalDocumentationTests(unittest.TestCase):
    def test_sonar_doc_documents_release_pins_wrapper_and_contract(self):
        text = _text(SONAR_DOC)
        normalized = _normalized(text)
        required_terms = (
            "./tools/shims/sonar-local",
            "ci sonar-local",
            "ci-reporting v0.7.0",
            "sonar-local v0.7.0",
            "no `ci-reporting` checkout or go compiler",
            "sha-256",
            "sha256sums",
            "no v2 or legacy dual parser",
            "sonar-scan/v1.0.1",
            "sonar-local.json",
            "python-backends",
            "ci-cli",
            "typescript",
            "go",
            "backends-workers",
            "not restored",
            "--skip-nx-cache",
            "full-repository",
            "affected-only",
            "not-evaluated",
            "preflight-ready",
            "analysis-passed",
            "gate-failed",
            "findings",
            "blocked",
            "unavailable",
            "invalid",
            "unsafe-target",
            "stale-candidate",
            "provenance-mismatch",
            "incomplete-coverage",
            "SONAR_TOKEN",
            "never a cli argument",
            "--submit",
            "explicit cloud",
            "plan-isolation-unavailable",
            "automatic",
            "IDE Connected Mode",
            "SonarSource.sonarqube",
            "never commit tokens",
            "exact-head",
            "Required",
            "SonarCloud Code Analysis",
            "ci-report-sonar",
            "ci-reports/",
            "commit hooks",
            "wrapper bootstrap/filesystem failures",
            "bounded credential-safe stderr diagnostic",
            "exit `3`",
            "do not emit canonical json",
            "stale and must never count as success",
            "tls 1.2 minimum",
            "non-https initial urls and redirect hops",
            "rejected before following",
        )
        for term in required_terms:
            self.assertIn(_normalized(term), normalized, term)
        self.assertNotIn("coverage/**/lcov.info", text)
        self.assertNotIn("consumers enforcing the upstream enum", text)
        self.assertNotIn("--max-attribution-attempts", text)
        self.assertNotIn("--coverage-timeout", text)

    def test_sonar_doc_pins_match_wrapper_and_released_provenance(self):
        text = _text(SONAR_DOC)
        self.assertIn(sonar_local.RELEASE_TAG, text)
        self.assertIn(sonar_local.BINARY_VERSION_OUTPUT, text)
        for asset in sonar_local.RELEASE_ASSETS.values():
            self.assertIn(asset.archive_name, text)
            self.assertIn(asset.archive_sha256, text)
            self.assertIn(asset.binary_sha256, text)
        contract = json.loads(
            (FIXTURES / "contracts" / "sonar-local" / "v1" / "PROVENANCE.json").read_text(
                encoding="utf-8"
            )
        )
        evaluator = json.loads(
            (
                FIXTURES
                / "agent-skills"
                / "sonar-scan"
                / "v1.0.1"
                / "PROVENANCE.json"
            ).read_text(encoding="utf-8")
        )
        for value in (
            contract["tagCommit"],
            contract["sha256sumsSha256"],
            contract["schemaSha256"],
            evaluator["release"],
            evaluator["tagCommit"],
            evaluator["sha256"],
        ):
            self.assertIn(value, text)

    def test_agents_workflow_and_nx_guidance_use_pinned_wrapper(self):
        agents = _normalized(_text(AGENTS))
        for term in (
            "./tools/shims/sonar-local",
            "docs/SONAR.md#local-developer-preflight-sonar-local",
            "ci-reporting",
            "sonar-local v0.7.0",
            "checksums",
            "read-only offline preflight",
            "sonar-local-result",
            "not-evaluated",
            "sonar-scan/v1.0.1",
            "wrapper bootstrap failures",
            "write no result json and exit `3`",
            "never reuse a stale result file",
            "before publishing",
            "blocked",
            "unavailable",
            "gate-failed",
            "findings",
            "advisory",
            "SONAR_TOKEN",
            "never a cli argument",
            "clean committed candidate",
            "Connected Mode",
            "Required",
            "SonarCloud Code Analysis",
            "exact-head",
            "secretless OIDC",
            "coverage thresholds",
            "ci-report-sonar",
            "commit hooks",
        ):
            self.assertIn(_normalized(term), agents, term)
        implement = _normalized(_text(IMPLEMENT))
        for term in (
            "./tools/shims/sonar-local",
            "--version",
            "read-only shared preflight",
            "blocked",
            "unavailable",
            "gate-failed",
            "findings",
            "advisory",
            "not-evaluated",
            "--submit",
            "explicit cloud-upload consent",
            "exact-head",
            "Required",
            "SonarCloud Code Analysis",
        ):
            self.assertIn(_normalized(term), implement, term)
        nx_doc = _normalized(_text(NX_DOC))
        self.assertIn("pinned shared `sonar-local` cli", nx_doc)
        self.assertIn("tools/shims/sonar-local", nx_doc)
        extensions = json.loads(_text(ROOT / ".vscode" / "extensions.json"))
        self.assertIn("SonarSource.sonarqube", extensions["recommendations"])

    def test_reporting_integration_keeps_local_results_separate(self):
        reporting = _text(REPORTING_DOC)
        for term in (
            "## Local advisory preflight contract",
            "./tools/shims/sonar-local",
            "ci-reporting v0.7.0",
            "sonar-local-result",
            "never becomes a CI producer report",
            "ci-report-sonar",
            "secretless OIDC",
            "exact-head `Required`",
            "sonar-scan/v1.0.1",
            "A wrapper bootstrap failure exits `3` with\nno result JSON",
            "stale result files are never evidence",
        ):
            self.assertIn(term, reporting)
        self.assertIn("docs/SONAR.md", reporting)

    def test_current_target_inventory_is_documented_without_retired_workers(self):
        text = _text(SONAR_DOC)
        for project in (
            "ci-dashboard",
            "web-admin",
            "web-admin-invite-claim",
            "web-capture",
            "web-dashboard",
            "web-integrations",
            "web-perf",
            "web-review",
            "web-shell",
            "web-timeline",
            "ts-lib-api-client",
            "ts-lib-domain",
            "web-lib-auth",
            "web-lib-ui",
            "api-plugin",
            "nx-bicep",
            "web-plugin",
        ):
            self.assertIn(project, text, project)
        for retired in (
            "coverage/backends/workers",
            "coverage/backends-workers",
        ):
            self.assertNotIn(retired, _text(ROOT / "sonar-project.properties"))
            self.assertNotIn(retired, _text(ROOT / "sonar-local.json"))

    def test_ci_gates_secretless_auth_and_reporting_are_preserved(self):
        ci = _text(ROOT / ".github" / "workflows" / "ci.yml")
        sonar = _text(ROOT / ".github" / "workflows" / "sonar.yml")
        for expected in (
            "name: Required",
            "id-token: write",
            "SonarSource/sonarqube-auth-action@",
            "./tools/shims/ci_verify-sonar-gate",
            "./tools/shims/ci sonar-tool install",
            "./tools/shims/ci verify-coverage",
            "./tools/shims/ci report collect sonar",
        ):
            self.assertIn(expected, ci)
        for expected in (
            "id-token: write",
            "SonarSource/sonarqube-auth-action@",
            "./tools/shims/ci_verify-sonar-gate",
            "./tools/shims/ci sonar-tool install",
            "./tools/shims/ci sonar-coverage verify",
            "NX_NO_CLOUD: 'true'",
            "./tools/shims/ci report collect sonar",
        ):
            self.assertIn(expected, sonar)
        from memwell_ci.validation import DEFAULT_REQUIRED_CHECKS

        self.assertEqual(
            DEFAULT_REQUIRED_CHECKS, ("Required", "SonarCloud Code Analysis")
        )
        for text in (ci, sonar):
            self.assertNotIn("pull_request_target", text)
            self.assertNotIn("./tools/shims/sonar-local", text)
        self.assertIn("tools/shims/sonar-local", ci)


if __name__ == "__main__":
    unittest.main()
