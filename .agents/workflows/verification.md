# Workflow verification and local dry runs

Non-destructive verification for the canonical playbooks and OpenCode
adapters. No live issues, PRs, deployments, or GitHub settings were mutated.
Performed on 2026-12-25 with OpenCode 2.5.1, Python 3.11, and default
no-cloud Nx settings.

## Scenario coverage

| Scenario                 | Evidence                                                                                          | Outcome                                                                                       |
| ------------------------ | ------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| Happy path               | `WorkflowScenarioTests.test_happy_candidate_watch_passes`; OpenCode discovery/argument invocation | Watch passes only with real `Required` + `SonarCloud Code Analysis` success; arguments expand |
| Blocked / missing access | `test_missing_github_access_is_blocked_not_green`; no-`gh` shim dry run                           | Fails closed with exit 2; no green claim                                                      |
| Stale candidate          | `test_stale_candidate_blocks_with_exit_code_4`; resolve playbook                                  | Head change blocks with exit 4 and requires fresh validation                                  |
| Ambiguous target         | Contract assertions across all seven playbooks; shared contract                                   | Playbooks ask/clarify instead of guessing or mutating                                         |
| No-cloud fallback        | `NX_NO_CLOUD=true` Nx scope command and documented local fallback                                 | Resolves `["ci-cli"]` locally; local checks do not imply remote merge readiness               |
| Exhausted attempts       | `test_exhausted_attempt_budget_stops_at_three`; temporary-state shim dry run                      | 3/3 status shows `exhausted: true`, `remaining: 0`; fourth record exits 7                     |
| Housekeeping/next        | Contract assertions for dry-run/apply and `--implement` opt-in                                    | Read-only by default; no implicit issue/tracker mutation                                      |

## Recorded local dry runs

### OpenCode command discovery and arguments

The repository command registry was queried on a running isolated OpenCode
server after initial location sync and returned the seven operations plus the
existing `/monitor-ci` command:

```text
plan
implement
validate
review
resolve
housekeeping
next
monitor-ci
```

In an isolated temporary project (no repository changes), an `echoarg` command
using `$ARGUMENTS`, `$1`, and `$2` was invoked through an OpenCode server
session/command call and via direct `opencode run` against the warm server. It
returned:

```text
EXPANDED_ARGUMENTS=[alpha beta] FIRST=[alpha] SECOND=[beta]
```

Codex CLI is not installed in this environment, so Codex invocation remains
explicitly unverified and uses the plain-language playbook path fallback.

### Missing GitHub access

With a temporary `PATH` containing only `bash`, `python3`, `dirname`, and `pwd`
(no `gh`):

```sh
PATH=/tmp/opencode/nogh-bin ./tools/shims/ci_pr-watch --pr 477
```

Observed exit code 2 and output:

```text
::error::Required command not found: gh
```

### Exhausted remediation budget

Using a temporary state file (not the repository git state):

```sh
STATE=/tmp/opencode/issue477-attempts-dry-run.json
rm -f "$STATE"
for sha in aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccccccccccc; do
  ./tools/shims/ci_attempts record --pr 477 --repo peterjokumsen/memorywell \
    --head-sha "$sha" --outcome failed --note "dry-run remediation" \
    --state-file "$STATE"
done
./tools/shims/ci_attempts status --pr 477 --repo peterjokumsen/memorywell --state-file "$STATE"
./tools/shims/ci_attempts record --pr 477 --repo peterjokumsen/memorywell \
  --head-sha dddddddddddddddddddddddddddddddddddddddd --outcome failed --note fourth \
  --state-file "$STATE"
```

Observed: three recorded attempts, status `exhausted: true`, `used: 3`,
`remaining: 0`; the fourth record printed:

```text
::error::Attempt limit reached: PR #477 already used 3/3 remediation attempts; stop automatic fixes and hand over with evidence
```

and exited 7.

### No-cloud affected scope

```sh
NX_NO_CLOUD=true pnpm exec nx show projects --affected \
  --files=tools/ci-cli/tests/test_agent_workflows.py --json
```

Observed:

```json
["ci-cli"]
```

### Local contract tests

```sh
PYTHONPATH=tools/ci-cli python3 -m unittest tools.ci-cli.tests.test_agent_workflows -v
```

Observed: 9 tests passed, covering canonical playbook/adapters, shared
guardrails, authoritative references, ambiguous-target documentation,
`/monitor-ci` routing, happy/stale/missing-access attempts, and exhausted
attempt budgets.
