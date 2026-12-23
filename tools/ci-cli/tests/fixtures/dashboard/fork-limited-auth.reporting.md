### Needs attention
**Required gate failed** for: sonar.
- **SonarCloud analysis**: skipped — Fork pull requests do not receive OIDC tokens. ([SonarCloud analysis](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774535))

**Warnings / reporting notes:**
- sonar-fork-unavailable: Fork pull request: SonarCloud analysis skipped because OIDC is unavailable.

**Next diagnostic commands:**
- Workflow logs: `gh run view 51279026798 --log-failed`
- PR checks watcher: `./tools/shims/ci_pr-watch --pr 343`
- PR diagnostics: `./tools/shims/ci_pr-diagnose --pr 343`
- Remediation workflow: `docs/REMEDIATION.md`
