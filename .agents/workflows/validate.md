# Validate

Resolve the actual local validation scope and report exact commands and
outcomes. This command is read-only unless the user explicitly requests
formatting or fixes.

## Arguments

- Optional scope: a branch, base/head range, PR/issue reference, changed path,
  or Nx project/pattern. With no scope, inspect the current working tree and
  current branch against its immediate upstream/base (or the stacked parent
  branch when applicable).
- If a scope is ambiguous, report the ambiguity and ask before running broad
  checks. If git ancestry/base resolution is unavailable, fall back
  conservatively to full-workspace validation and state the reason.

## Steps

1. Read `.agents/workflows/README.md`, `AGENTS.md`, `docs/NX_WORKSPACE.md`, and
   `docs/TESTING.md`; use the Nx workspace guidance for project/target
   discovery rather than guessing targets.
2. Resolve the exact scope with read-only git/Nx commands. Prefer Nx graph
   resolution (`nx show projects --affected` / `nx affected` with explicit
   `--base` and `--head`) over hand-maintained path lists. For stacked work,
   identify both the immediate parent range and cumulative `main` range when
   coverage/sonar relevance depends on them.
3. Select applicable local checks from the repository docs and the affected
   projects' real targets: for example `lint`, `build`, `format:check`,
   `test`, and `test:coverage`, plus `docs:dup` and any required language/tool
   bootstrap (`dotnet tool restore`, `ci-cli:setup-tools`) when applicable.
   Never assume every project has every target.
4. Run the checks in a predictable, bounded order. Set
   `NX_NO_CLOUD=true` by default. If Cloud is configured and unavailable,
   fall back locally with `NX_NO_CLOUD=true`; do not skip tasks. Use fresh
   diagnostics (`--skip-nx-cache`) only when needed to investigate cache
   behavior, not as the normal path.
5. Avoid mutating commands by default: do not run `format`, `--fix`, or
   auto-fixing `pre-commit` hooks unless the user explicitly requested
   formatting/fixes. If asked to apply fixes, run them and report changed
   files; otherwise report formatting violations and the exact non-mutating
   command to reproduce them.
6. If a PR is known and GitHub access is available, optionally record current
   remote candidate status with `./tools/shims/ci_pr-watch --pr <n>` (blocking)
   or a one-time `gh pr view`/check summary. Do not infer remote success from
   local checks. Distinguish clearly between local validation and remote merge
   readiness (`Required` + `SonarCloud Code Analysis` on the exact head/base).

## Edge cases

- **No changes/scope empty:** report the resolved base/head and that Nx
  selected no tasks; state which non-Nx checks still apply to the workspace.
- **Missing tool/dependency bootstrap:** report the missing tool and documented
  restore/setup command; do not install global tools or new dependencies.
- **No-cloud or Cloud outage:** continue locally with `NX_NO_CLOUD=true` and
  report that Cloud cache/observation was unavailable.
- **GitHub unavailable/read-only:** run local checks, omit remote status, and
  mark PR/check readiness unverified.
- **Stale/closed PR or changed head/base:** report the mismatch; do not reuse
  older check results.

## Output

Report: resolved scope and method, base/head (and parent/cumulative ranges if
relevant), affected projects/targets, exact commands and outcomes, skipped or
blocked checks with reasons, changed files when fixes were requested, local
vs remote merge-readiness distinction, and next actions.
