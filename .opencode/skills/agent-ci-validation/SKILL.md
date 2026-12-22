---
name: agent-ci-validation
description: Agent-driven PR validation and CI remediation using blocking gh watch commands and tools/ci-cli diagnostics. Use when a PR has failing/pending CI or Sonar checks, after pushing a fix, or when handing over a PR validation session.
---

# Agent CI Validation

The implementing agent remains responsible for its PR until required CI checks
and the explicit SonarCloud quality gate pass on the latest candidate commit.
Do not add AI API keys, GitHub Apps, secrets or remediation workflows.

1. Check the attempt budget before fixing:
   `PYTHONPATH=tools/ci-cli python3 -m memwell_ci attempts status --pr <n>`
   If exhausted (3/3), stop and hand over with evidence.
2. Record each remediation attempt with `attempts record --pr <n> --head-sha
   <full-sha> --outcome failed --note "<short reason>"`. A fourth record exits
   7; never bypass the limit.
3. Run blocking validation:
   `PYTHONPATH=tools/ci-cli python3 -m memwell_ci pr-watch --pr <n> --json`
   (add `--require-check` for named required checks and `--required-only` for
   branch-protection required checks).
   This waits for checks to register on the latest head, runs
   `gh pr checks --watch --fail-fast`, detects stale head/base/closed PRs, and
   automatically collects sanitized failure logs on failure.
4. Read the returned diagnostics (failed check links, error lines, bounded log
   excerpts). For deeper logs use `pr-diagnose --pr <n>` or
   `gh run view <run-id> --job <job-id> --log-failed`.
5. Fix root causes only on allowed files; run relevant local checks; push and
   revalidate the new head. Never weaken gates, add suppressions/exclusions or
   reduce coverage/tests.
6. If blocked or handing over, write PR/issue handover notes with current
   head/base SHAs, stack position, attempt count, last failed run/check links
   and next action. See `docs/REMEDIATION.md` for the full runbook,
   limitations, exit codes and manual fallback.
