### Needs attention
**Required gate failed** for: ci-image.
- **CI image validation**: **failure** — Candidate workspace image smoke test failed. ([CI image validation](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774939))
- **Smoke-test candidate workspace image** (ci-image): **failure** — no reason recorded
- **CI image validation** (required): **failure** — Candidate workspace image smoke test failed.
- **Required aggregate gate** (required): **failure** — Required dependencies did not succeed: ci-image
- **image-validation-not-passed**: CI image validation did not pass (mode: build, status: failure).
- **required-job-not-succeeded**: Required job 'ci-image' did not succeed (result: failure).
- **gate-failed**: Required gate failed because these jobs did not succeed: ci-image.

**Next diagnostic commands:**
- Workflow logs: `gh run view 51279026798 --log-failed`
- PR checks watcher: `./tools/shims/ci_pr-watch --pr 343`
- PR diagnostics: `./tools/shims/ci_pr-diagnose --pr 343`
- Remediation workflow: `docs/REMEDIATION.md`
