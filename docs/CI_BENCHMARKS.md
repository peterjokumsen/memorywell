# CI performance baseline and native migration measurements

This document records the historical container baseline captured in #379 and
the bounded evidence gathered while implementing the three stacked PRs. It
separates measured timings from estimates and does not invent billing or Nx
Cloud credit figures.

## Historical container baseline (2026-12-23 audit in #379)

Read-only audit of five successful runs before the native migration:

| Signal                       | Historical observation                                                                                                                         |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| Image publication            | ~982 MB compressed across five layers (525.33, 241.95, 113.50, 71.31, 29.80 MB); same manifest digest as audited CI consumers                  |
| Container initialization     | 25 samples, 22–38 s, median 31 s; 138–167 s combined runner time per five-container workflow                                                   |
| Latest audited run wall time | ~7m55s (main comparison runs ~6m05s–10m57s); excludes initial queue                                                                            |
| Validate                     | 245 s (32 s container init)                                                                                                                    |
| Web E2E                      | 192 s (27 s init)                                                                                                                              |
| BFF E2E                      | 108 s (34 s init)                                                                                                                              |
| Sonar                        | 152 s (36 s init)                                                                                                                              |
| Required                     | 46 s (38 s init; ~83% container initialization)                                                                                                |
| Cache reuse                  | Validation cache hit varied 5/69, 65/69, 3/64, 5/64, 61/65 across differing scopes; Nx used `--parallel=2`                                     |
| Repeated setup               | pnpm install ~5–7 s per consumer; .NET restore ~5–10 s in validate/BFF E2E/Sonar; no NuGet cache; pre-commit/coverage installed per validation |

Indicative savings from the audit (not same-candidate promises): native
Required 20–35 s; removing image from critical path up to ~1–1.5 min gross
elapsed and up to ~2.3–2.8 min combined runner overhead before replacement
setup; better cache reuse potentially 1–4 min; skipping unnecessary setup
20–60 s on eligible no-op jobs; NuGet cache ~3–8 s/restore. These overlap and
must not be summed.

## Native implementation measurements

### Local Nx parallelism check

Environment: Linux x86_64, 16 logical CPUs, Node 22.23.4/pnpm 12.21.0, Go 1.27.5,
.NET 10.0.404, Python 3.11.13. Each run was pinned to four CPUs
(`taskset -c 0-3`) to approximate a standard 4-vCPU hosted runner, used
`--skip-nx-cache`, and was a single cold local run (not a same-candidate GitHub
runner A/B series). Peak RSS is `/usr/bin/time -v` maximum resident set.

Subset A: `ts-lib-domain,web-lib-ui,backends-core,memwell-cli` with
`lint,build,test:coverage`:

| Parallelism | Wall time | Nx critical path | Peak RSS | Result                |
| ----------- | --------- | ---------------- | -------- | --------------------- |
| 2           | 13.37 s   | 9.8 s            | ~345 MB  | 10/10 tasks succeeded |
| 3           | 13.09 s   | 10.5 s           | ~346 MB  | 10/10 tasks succeeded |
| 4           | 13.34 s   | 10.8 s           | ~345 MB  | 10/10 tasks succeeded |

A second subset (`ts-lib-domain,backends-core,memwell-cli,ci-cli`) included a
local failure of `ci-cli:test:coverage` because the host Python lacked the
coverage module; its wall times were noisy (25.23 s / 11.68 s / 12.52 s for
2/3/4) and are not used to claim speedup. Across the clean subset, 3 workers
matched or slightly beat 2 while 4 added contention without throughput gain.
`validate` and `.github/actions/nx-affected` therefore use `--parallel=3`;
`screenshot` workflows keep their intentional `--parallel=1` capture ordering.

### Setup and scope changes verified locally

- `./tools/shims/ci plan --mode full --targets e2e --platform angular`
  produced 16 planned tasks across the 8 Angular apps in ~2 s with
  `has_dotnet_tasks=false`, demonstrating that web E2E no longer needs .NET
  restore/browser setup when unaffected and uses Nx graph planning rather than
  a separate file matcher.
- `pnpm exec nx show project` confirmed platform-scoped inputs and the removal
  of `sharedGlobals`/image inputs; `test_nx_inputs.py` enforces the boundaries.
- `pnpm exec nx run ci-cli:test`/`test:coverage` and the full Python test suite
  pass; `docs:dup` reports zero clones.

### Remote GitHub-hosted measurements (2026-12-23 stack candidates)

Measured from GitHub Actions run/job/step timestamps on `ubuntu-24.04` for
stack #383 at head SHAs `ca1270…` (#380), `0f867f…` (#381) and `34eed0…`
(#382). The earlier candidates (`47c7c26…` #380, `daf376…` #381) were the
first runs after cache-key changes: their dependency caches (pnpm, Go, NuGet,
pip, pre-commit, coverage, Functions) reported "Cache not found", while the
warm runs restored all requested dependency/tool caches from the exact keys.

Cold/warm validation setup uses the `validate` preflight toolchain step plus
validation toolchain step (#381/#382), matching the 58 s cold baseline; #380
has one combined toolchain step:

| Candidate / run                    | Cache state | Validation setup | Key timing detail                                                  |
| ---------------------------------- | ----------- | ---------------- | ------------------------------------------------------------------ |
| #380 cold `51426118405` (47c7c26…) | cold        | 52 s             | single action; all dependency caches missed                        |
| #381 cold `51426119195` (daf376…)  | cold        | 58 s             | 28 s preflight + 30 s validation; dependency caches missed         |
| #380 warm `51428593616` (ca1270…)  | warm        | 42 s             | single action; caches restored; Required 9 s                       |
| #381 warm `51428587878` (0f867f…)  | warm        | 60 s             | 29 s preflight + 31 s validation; concurrent stack cache downloads |
| #382 warm `51428588572` (34eed0…)  | warm        | 39 s             | 20 s preflight + 19 s validation; Required 7 s                     |

The 58 s cold baseline fell to 39 s on the top-stack warm #382 run (~33%
reduction); #380 warm was 42 s. The requested 25–35 s warm validation setup
target was not fully met on these runs: 39 s is 4 s above the 35 s upper
bound, and the #381 warm run was slower (60 s) because it downloaded action
caches concurrently with #380/#382. Remaining measured warm setup components
include the first .NET host invocation in tool detection (5.0–5.8 s), NuGet
cache download/extraction and restore (6.5–7.4 s), pnpm setup (~3.5 s),
frozen pnpm install (4.3 s) and Go setup (~1.4 s). No values are extrapolated
from the local parallelism runs.

Total CI workflow wall time (from run start to final job completion) and job
durations for the same green candidates:

| Candidate / run              | Workflow wall time | Validate | Web E2E | BFF E2E | Sonar | Required |
| ---------------------------- | ------------------ | -------- | ------- | ------- | ----- | -------- |
| #380 `51428593616` (ca1270…) | 430 s (7m10s)      | 189 s    | 112 s   | 104 s   | 172 s | 9 s      |
| #381 `51428587878` (0f867f…) | 541 s (9m01s)      | 331 s    | 454 s   | 90 s    | 149 s | 12 s     |
| #382 `51428588572` (34eed0…) | 545 s (9m05s)      | 315 s    | 476 s   | 108 s   | 163 s | 7 s      |

All three wall times fall within the historical container range
(6m05s–10m57s); #380's 7m10s is 45 s faster than the latest audited ~7m55s
run, and Required dropped from 46 s (38 s container init) to 7–12 s. #381/#382
spent much longer in Web E2E (454–476 s) because their affected app scope was
wider after the Nx input/scope changes, not because setup or Required
regressed; the runs are not a same-scope A/B comparison. Release previews on
the same heads succeeded in 74 s (#380), 82 s (#381) and 41 s (#382).
Runner-minute billing and Nx Cloud credit figures were not available and are
not estimated; no paid services, increased quota or default worker
distribution were introduced.

## SonarCloud .NET scanner/build baseline (#395)

Issue #395 evaluated whether eligible no-.NET-impact PRs could avoid the
SonarCloud `.NET` restore/build/analyzer steps. Supported-vendor review and
implementation added the conservative cumulative-impact classifier
`ci sonar-plan`, but the full `dotnet-sonarscanner` begin → `dotnet build
MemoryWell.slnx --no-restore` → end path remains unconditional because no
supported, provably equivalent build-free path exists for this single bound
project (see [`SONAR.md`](SONAR.md)). No build-free savings are claimed.

Measured baseline from successful main push run `51524501412` on candidate
`e9ac7a9` (`ubuntu-24.04`, 2026-12-24):

| Sonar job signal                      | Measured value |
| ------------------------------------- | -------------- |
| Total job wall time                   | 173 s          |
| Set up native SonarCloud toolchain    | 28 s           |
| Begin SonarCloud analysis             | 7 s            |
| Build .NET solution                   | 35 s           |
| End SonarCloud analysis               | 79 s           |
| Verify SonarCloud quality gate        | 1 s            |
| Collect/upload structured report      | 2 s            |
| SonarQube package cache + scanner pin | 4 s + 3 s      |

Local planning overhead on a real cumulative range (`e9ac7a9..6fc0b5e`) was
0.31–0.34 s per `ci sonar-plan` invocation (run twice with the repository
pinned local Python 3.11; includes Python startup, read-only `git diff` and the
decision artifact write). The classifier does not invoke Nx, restore, build or
scan; it only consumes the existing #392 plan artifact and cumulative git
range. Reported PR measurements are recorded on issue #395 and the PR; none are
extrapolated to billing or credit claims.

## Mandatory preflight, centralized planning and PR publication (#392)

Local measurements used the repository workspace with Node 22.23.4 / pnpm
12.21.0 and the installed Nx 24.1.1, pinned to four CPUs (`taskset -c 0-3`) to
approximate a standard runner; commands ran sequentially with `NX_NO_CLOUD=true`
and warm local Nx/caches after initial graph initialization. They are local
measurements, not same-candidate GitHub-hosted billing figures:

| Local step                                    | Warm wall time | Notes                                                                        |
| --------------------------------------------- | -------------- | ---------------------------------------------------------------------------- |
| `./tools/shims/ci test-affected`              | 21.96 s        | 12 real Nx contract cases (project + graph checks)                           |
| `./tools/shims/ci candidate-plan` (full mode) | 4.19 s         | one scope/planning orchestration across validation + Angular/.NET E2E graphs |

The mandatory CI `preflight` job composes these steps after checkout and
pinned graph-only toolchain setup, with read-only permissions and no
environment/secrets/Nx Cloud. Its measured GitHub-hosted setup/step wall times
and the end-to-end workflow timing/savings (including complete skipped E2E job
runner allocations on PR/main/no-op cases) are recorded on issue #392 alongside
the live Required/Sonar evidence; no billing or credit figures are fabricated.

Residual workflow-list noise is intentionally bounded rather than hidden:
`workflow_run` cannot inspect artifact presence before creating a run, so
same-repo PR completions without screenshots (and explicitly non-eligible
events such as non-main-targeted stacks, forks excluded at job level or
cancelled runs) can still produce a lightweight precheck/skipped entry, and
concurrent publications serialize on the shared Pages concurrency group.
Main-branch upstream completions are excluded at trigger level via
`branches-ignore: [main]`, ineligible forks/non-main/cancelled runs avoid the
protected Pages environment and heavy setup, and no write tokens, new GitHub
Apps, secrets or `pull_request_target` are introduced to suppress GitHub-created
rows.
