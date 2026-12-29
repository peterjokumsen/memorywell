# CI performance baseline and native migration measurements

This document records the historical container baseline captured in #379 and
the bounded evidence gathered while implementing the three stacked PRs. It
separates measured timings from estimates and does not invent billing or Nx
Cloud credit figures.

## Python backend cutover (#487–#493)

Issues #488–#493 ported the repository-owned backends to Python 3.11 and
removed the .NET SDK/NuGet/MSBuild/CSharpier and SonarScanner for .NET paths.
The #395/#420/#436 measurements below are retained as historical baselines for
the former stack (explicitly superseded by ADR 0007 and #493), not current
performance claims. The new generic SonarScanner CLI path, Python backend Nx
cache/build/lint/coverage behavior, and cold/warm hosted comparisons for
frontend/backend/mixed/stacked PRs and full main/nightly need fresh hosted
measurements from authorized post-merge CI runs; no savings are assumed here.
Local verification did not perform live Azure mutations or fabricate timing
samples.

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

### Issue #407 baseline and parallelism benchmarks

Historical baseline: PR #390 run `51550465781` unified validation took 208 s
wall time with 50 successful tasks, 0/50 Nx cache hits, ~50.6 s Nx critical
path and parallelism fixed at 3. Nx Cloud reported the organization disabled
for exceeding the free plan, Ultracache HTTP 401 and remote artifact storage
failure. This run predates merged #392 preflight/planning work, so later runs
are not a same-candidate A/B unless explicitly noted.

Reproducible local harness (`tools/ci-cli/memwell_ci/parallel_benchmark.py`,
not part of affected/default task sets):

```sh
./tools/shims/ci benchmark-parallel \
  --mode full \
  --targets lint,build,format:check,test:coverage \
  --parallels 3,4,6 \
  --temperatures cold,warm \
  --cpus 0-3 \
  --report-root ci-reports/parallel-benchmark \
  --output ci-reports/parallel-benchmark.json
# or focused Nx target (default target definition runs lint):
pnpm exec nx run ci-cli:benchmark-parallel
```

The harness records wall time, Nx duration, task/failed counts, local/remote
cache hits, misses, non-cacheable tasks, hit rate, expected critical path with
basis, task timeline peak concurrency, CPU affinity/CPU count, total memory and
observed maximum child RSS. `cold` uses `--skip-nx-cache` and `warm` reuses the
benchmark cache directory after one excluded warm-up case; missing metadata is
reported `unavailable`, never fabricated. `NX_PARALLEL` is configurable through
repository variable `vars.NX_PARALLEL` and workflow_dispatch input
`nx-parallel` on `ci.yml`, `nightly-e2e.yml` and `release.yml`; `.github/actions/nx-affected`
validates positive integer values before invoking Nx.

Measured results from local pinned runs and live GitHub-hosted dispatch runs
are recorded below once verified (see #407 for run IDs, comparable candidates,
blockers and any unmeasured claims).

### Local pinned benchmark (2026-12-24, pre-live, `lint` full target)

Environment: 16 logical CPUs, 4 CPUs pinned (`0-3` via `sched_setaffinity`),
30,991 MiB total memory, Nx 24.1.1, Node 22.23.4/pnpm 12.21.0, mode `full`,
targets `lint` (29 tasks). Peak child RSS from `RUSAGE_CHILDREN` was
~608–611 MiB across cases; this is an observed maximum child value, not an
isolated per-case measurement. Cold = `--skip-nx-cache`; warm = reused Nx cache
after one excluded warm-up case. Runs were sequential (cold 3, 4, 6 then warm
3, 4, 6), so page-cache/order effects are possible; no claims are isolated to
parallelism alone from this single series.

| Parallel | Temp | Wall (s) | Nx duration (s) | Tasks | Cache           | Hit rate | Nx CLI critical path | Peak concurrency | Exit |
| -------- | ---- | -------- | --------------- | ----- | --------------- | -------- | -------------------- | ---------------- | ---- |
| 3        | cold | 115.570  | 111.164         | 29    | 0 hit / 29 miss | 0.0%     | 44.6s (2 tasks)      | 3                | 0    |
| 4        | cold | 90.454   | 87.293          | 29    | 0 hit / 29 miss | 0.0%     | 82.0s (2 tasks)      | 4                | 0    |
| 6        | cold | 102.282  | 98.993          | 29    | 0 hit / 29 miss | 0.0%     | 96.0s (2 tasks)      | 6                | 0    |
| 3        | warm | 2.794    | 0.026           | 29    | 29 hit / 0 miss | 100.0%   | 0.006s (1 task)      | 28               | 0    |
| 4        | warm | 2.766    | 0.022           | 29    | 29 hit / 0 miss | 100.0%   | 0.003s (1 task)      | 28               | 0    |
| 6        | warm | 2.798    | 0.022           | 29    | 29 hit / 0 miss | 100.0%   | 0.003s (1 task)      | 28               | 0    |

Raw evidence: `/tmp/opencode/bench-lint.json` (local only; not committed).
This subset shows 4 workers fastest among cold runs under the 4-CPU pin, while
warm cache reuse dominated absolute time regardless of parallelism.

### Live GitHub-hosted evidence and default selection (2026-12-24)

Baseline run `51550465781` (PR #390, 208 s wall, 50 tasks, 0/50 cache hits,
~50.6 s critical path) predates merged #392 preflight/planning changes and has
a different candidate/task scope from the current 69-task full validation.
No performance improvement against that baseline is claimed.

One live `workflow_dispatch` cold validation run was completed on the PR3
draft branch at candidate `33b43d7305d07767eb82c05370ae25f1e244b5fe` with
`nx-parallel=4`, `fresh-validation=true`, `no-cloud=true` (run `51569350341`):

| Signal                | Measured value                                                                                                |
| --------------------- | ------------------------------------------------------------------------------------------------------------- |
| Validation invocation | 235.341 s wall, 69 tasks passed (0 failed), peak concurrency 4                                                |
| Task timeline         | span 235.329 s, summed task time 928.729 s, unaccounted wall 0.012 s                                          |
| Cache                 | 0 local/remote hits, 66 misses, 2 non-cacheable, 1 unknown (0.0% hit rate)                                    |
| Nx CLI critical path  | 89.0 s (2 tasks, basis `nx-cli-summary`)                                                                      |
| Validate job wall     | 394 s (10:52:15Z–10:58:49Z); preflight job 84 s                                                               |
| Workflow wall / E2E   | ~10 m 47 s; full web E2E 184 s and BFF E2E 93 s finished in parallel inside validate's wall                   |
| Slowest tasks         | `ci-cli:test:coverage` 88.620 s, `infra:build` 71.185 s, `infra:lint` 68.240 s, `infra:format:check` 31.656 s |

The run's validate job and diagnostic report succeeded; the workflow's
SonarCloud branch analysis failed on regex/complexity findings in the PR1
diagnostics code that were subsequently fixed at `1e301d8` (not a benchmark
gate failure). A separate PR run (`51569339357`) confirmed the restore action
attempted `nx-cache-Linux-51569339357-1` / `nx-cache-Linux-` and logged
`Cache not found for input keys` because main-only cache writes cannot be
seeded by pre-merge PR runs. Live cold/warm comparisons at 3 and 6 were not
executed on live runners because of runner wall-time cost; the local pinned
cold/warm 3/4/6 evidence above is the supporting warm-cache measurement, with
29/29 hits at ~2.8 s. Cross-run live warm hits were later verified post-merge
(see below).

Selected default: **4** (`NX_PARALLEL` / `nx-parallel` input overridable),
based on the local 4-CPU-pinned cold series (90.454 s at 4 vs 115.570 s at 3
and 102.282 s at 6) plus the live p4 full-validation run; because the local
series was sequential and the live 3/6 runs were not executed, this is a
measured-default decision with the noted comparison limits, not a claim of
isolated speedup over run `51550465781`. Final candidate Required/Sonar
evidence and any remaining blockers are tracked on #407.

### Post-merge warm-cache finding and fix (2026-12-24)

Post-merge main push run `51574806650` saved `nx-cache-Linux-51574806650-1`
(146.47 MiB), but follow-up main `workflow_dispatch` run `51576710019`
restored that archive successfully and still reported **0 local/remote hits,
66 misses** (226.459 s Nx wall, 69 tasks; no measured warm benefit vs the
244.719 s cold main invocation). Comparing both `ci-report-validate`
artifacts showed **0 task hash differences** across all 69 tasks.

Root cause: Nx 24 `DbCache` stores task outputs under `.nx/cache` but indexes
them in a SQLite `cache_outputs` DB under the workspace-data directory
(`.nx/workspace-data/<db>-v6.db`). Restoring only `.nx/cache` to a fresh
runner leaves an empty index, so Nx re-runs every task. The same-run local
warm benchmark passed because it reused the same workspace-data DB.

Fix (PR #419, `fix/407-nx-cache-index-db`): pin
`NX_WORKSPACE_DATA_DIRECTORY=.nx/workspace-data`, persist/restore only
`.nx/cache` plus `.nx/workspace-data/*.db*` (cache index DB/journal files),
and add a fresh-runner regression test that proves outputs-only restore
misses while outputs-plus-DB restore returns `local-cache-hit`.

Post-merge verification then found Nx names the default DB from the host
`/etc/machine-id`; each GitHub-hosted runner has a different id, so the next
run opened a new empty DB while logs reported `Unrecognized Cache Artifacts`
and restored files from two different DB filenames. Follow-up
`fix/407-nx-cache-db-name` pins `NX_DB_NAME=ci-nx-cache` on all Nx workflows
and asserts the deterministic `ci-nx-cache-v6.db*` filename in the regression
test.

After that follow-up merged to `d8612d81`, live cross-run warm caching was
verified:

- Cold main push run `51637775349` (and Validate job 469 s, workflow wall
  702 s) saved deterministic archive `nx-cache-Linux-51637775349-1`
  (146.93 MiB) containing `.nx/cache` and
  `.nx/workspace-data/ci-nx-cache-v6.db*`. It restored the older
  pre-deterministic archive, so it still had only 6 same-run `.NET` hits / 60
  misses / 2 non-cacheable (incremental validation 160.111 s).
- Warm main `workflow_dispatch` run `51639662150` restored
  `nx-cache-Linux-51637775349-1` (154,075,961 B) with no `Unrecognized Cache
Artifacts` warning. Incremental validation: **67 local hits / 0 misses /
  2 non-cacheable (100.0% hit rate)**, 0.206 s wall vs 160.111 s cold;
  cumulative: **27 local hits / 0 misses / 2 non-cacheable (100.0%)**;
  aggregate **94 local hits / 0 misses (100.0%)**. Validate job 163 s vs
  469 s cold; workflow wall 418 s vs 702 s cold (~40% reduction). The
  remaining critical path was SonarCloud analysis at 199 s.
- Post-merge fresh-validation CI regression run `51655219369` failed the
  `test_nx_cache.py` indexed restore assertion because an outer
  `--skip-nx-cache` run exported `NX_SKIP_NX_CACHE=true` into the nested Nx
  invocation; PR #435 (`9c5488fd`) isolates injected cache flags in the test
  fixture and asserts matching task hashes, deterministic DB naming and the
  `cache_outputs` index row. Production cache/security/fresh-validation
  behavior was unchanged; main push run `51661026843` passed Required and
  SonarCloud Code Analysis.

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
`validate` and `.github/actions/nx-affected` therefore used `--parallel=3`
during the #379 migration (the current measured default is 4 and configurable
via `NX_PARALLEL`; see the #407 section above);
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
extrapolated to billing or credit claims. #436 subsequently confirmed no
equivalent CLI path could be proven and removed this speculative planning
orchestration/artifact from CI, retaining the full scanner path and explicit
retained-policy report evidence.

## SonarCloud phase profiling baseline (#420)

Read-only baseline profiling used existing GitHub Actions job/step timestamps
and scanner logs on pinned `ubuntu-24.04` runs (warm dependency/tool caches
unless noted). Main/full analysis scans the full workspace (for example 685
source files submitted by SCM Publisher); PR analysis is incremental against
its cumulative diff (for example 6 changed files in PR #419), so PR and main
timings are **not equivalent scan scopes** and are not compared as speedups.

| Candidate / run                  | Scope                   | Setup | Sonar pkg cache | Scanner install | Begin | Build | End   | Verify | Job total |
| -------------------------------- | ----------------------- | ----- | --------------- | --------------- | ----- | ----- | ----- | ------ | --------- |
| main `ad8bf27` run `51628672952` | full main, 685 files    | 34 s  | 5 s             | 3 s             | 10 s  | 40 s  | 95 s  | 2 s    | 202 s     |
| main `dbdca7e` run `51618288085` | full main, 685 files    | 24 s  | 3 s             | 2 s             | 7 s   | 33 s  | 79 s  | 2 s    | 159 s     |
| main run `51599390132`           | full main, 685 files    | 30 s  | 5 s             | 4 s             | 10 s  | 39 s  | 104 s | 2 s    | 207 s     |
| dispatch main run `51576710019`  | full main               | 27 s  | 5 s             | 3 s             | 7 s   | 31 s  | 76 s  | 1 s    | 165 s     |
| PR #419 run `51627284452`        | cumulative PR, 6 files  | 24 s  | 3 s             | 3 s             | 6 s   | 37 s  | 61 s  | 1 s    | 146 s     |
| PR #416 run `51616957764`        | cumulative PR, frontend | 28 s  | 4 s             | 3 s             | 9 s   | 34 s  | 65 s  | 2 s    | 157 s     |
| PR #418 run `51621282661`        | cumulative PR, CI-only  | 20 s  | 4 s             | 3 s             | 5 s   | 36 s  | 48 s  | 1 s    | 129 s     |
| PR #389 run `51588911181`        | cumulative PR, CLI/.NET | 27 s  | 8 s             | 3 s             | 10 s  | 24 s  | 51 s  | 4 s    | 146 s     |

Medians from these samples: full main setup ~28.5 s, begin ~8.5 s, build
~36 s, end ~87 s, verify ~2 s, job ~183.5 s; PR incremental setup ~24 s,
begin ~7.5 s, build ~35 s, end ~56 s, verify ~1.5 s, job ~146 s. All sampled
runs restored the Go, NuGet and `~/.sonar/cache` package caches; the warm NuGet
cache was ~329 MB (restore ~3.7 s) followed by solution restore (~7 s), and the
Sonar package cache was ~406 MB (restore ~2.4–3.3 s).

End phase sensor breakdown (warm full main run `51628672952`, end step 95 s,
scanner-reported `Analysis total time` 92.9 s): JavaScript/TypeScript/CSS
22.4 s, Python 14.3 s, Go 5.2 s, JS security 5.0 s, pythonbugs 4.9 s, Python
security 3.8 s, text/secrets 2.1 s, SCM Publisher 2.0 s, report
generation/compression/upload 2.9 s, SCA upload/sensor-cache publish ~5 s,
engine startup/config/index/sensor-cache load ~15 s and quality-gate wait
~1 s (other small sensors/C# analysis make up the remainder). The earlier main
run `51618288085` showed the same shape (JS/TS 17.6 s, Python 10.3 s, Go
3.8 s, pythonbugs 3.3 s, Python security 3.2 s, JS security 4.1 s, report
upload 3.9 s, gate wait 5.5 s). Cold-cache setup costs are covered by the #379
native baseline (~52 s cold vs ~39 s warm validation setup), not claimed as
same-candidate Sonar savings here.

Tuning decision for the implementation PR: target only supported,
parity-preserving experiments on the measured dominant phases — scanner
runtime/end settings (including bounded heap/parallelism and sensor-cache
behavior), MSBuild compile/analyzer parallelism, scanner/setup cache
correctness, exact gate-wait consolidation (only if bounded timeout, CE
`SUCCESS`, exact `analysisId`, gate `OK`, decoration and error semantics are
demonstrably equivalent), and safe preparation overlap with Nx validation
(only if total runner minutes do not increase). Keep the full supported
`.NET` scanner begin/build/end path, cumulative coverage, all languages and
security sensors, mandatory analyzers, and existing quality gates; retain only
measured wins and document neutral/negative experiments. The #395 build-free
deferral remains unchanged.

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
environment/secrets/Nx Cloud.

### Live GitHub-hosted measurements (2026-12-24 stack validation)

| Scenario / run                                | Preflight job                                                                     | Other jobs                                                                                                  | Workflow wall | Notes                                                                                                                                                                                      |
| --------------------------------------------- | --------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- | ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| PR #398 tip `9e8f263` run `51538761006`       | 81 s total: setup 25 s, contracts 36 s, scope <1 s, plan 6 s, upload/collect ~3 s | Validate 205 s, Sonar 147 s, Required 15 s; E2E web/BFF skipped with 0 steps and no runner duration         | 459 s         | Exact Required + SonarCloud Code Analysis passed; verified no-task E2E skips accepted and synthesized in Required report                                                                   |
| Main push `6fc0b5e` run `51540012144`         | 68 s total: setup 23 s, contracts 34 s, plan 3 s                                  | Validate 407 s, Sonar 134 s, Required 6 s; E2E web/BFF skipped with 0 steps and no runner duration          | 627 s         | Plan artifact proved full validation + `main-ci-e2e-excluded` for `push` `refs/heads/main`; Required failed only on Sonar S7631 for the publisher checkout expression (fixed in follow-up) |
| Disposable failure draft PR run `51540813670` | 26 s (contract step failed)                                                       | Validate, Web E2E, BFF E2E and Sonar skipped with 0 steps/no runner; Required failed 12 s                   | 42 s          | Single root preflight-contract diagnostic; downstream jobs blocked, no missing-artifact wall                                                                                               |
| Superseded PR #398 run `51535819144`          | Cancelled at 13 s                                                                 | All downstream jobs and Required concluded `cancelled` with 0 steps/no runner                               | 17 s          | Native cancellation preserved; Required remains non-passing                                                                                                                                |
| Older workflow PR #397 run `51537476362`      | No preflight job                                                                  | E2E web 56 s and E2E BFF 44 s ran despite no affected E2E tasks; Validate 161 s, Sonar 123 s, Required 14 s | 309 s         | Shows ~100 s of unnecessary E2E job time avoided by whole-job skip; different candidate scope, so total wall is not a same-scope A/B claim                                                 |

The measured preflight gate was 68 s on the warm main run (81 s on the stack PR
run), 8 s above the ~60 s initial target including setup; setup
(23–25 s) and the real 12-case Nx contract run (34–36 s) dominate. No coverage
or contract cases were dropped to meet the target. Exact-candidate Required +
Sonar evidence for all three stack layers and the follow-up fix is linked on
issue #392; no billing or credit figures are fabricated.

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

## Single-graph affected evaluator benchmark (#392 §1a)

The single-process TypeScript/Node evaluator
(`tools/ci-cli/memwell_ci/affected_graph_evaluator.ts`) replaces 22 per-case
Nx CLI invocations with one `createProjectGraphAsync()` and in-memory reuse of
Nx's pinned 24.1.1 affected/task-planning adapter. Measurements below used the
same workspace, fixture, exact incremental/cumulative git range and pinned
Node 22.23.4 / pnpm 12.21.0 / Nx 24.1.1, with `NX_NO_CLOUD=true` and
`NX_DAEMON=false` for both engines (single-process parity; no daemon process).
Warm runs reuse the Nx workspace-data graph cache; cold runs use a fresh
`NX_WORKSPACE_DATA_DIRECTORY`/`NX_CACHE_DIRECTORY` per run. Values are local
measurements, not GitHub-hosted billing figures.

| Engine / suite                              | Temperature | Runs | Median wall | Reported suite | Graph inits | Nx subprocesses |
| ------------------------------------------- | ----------- | ---- | ----------- | -------------- | ----------- | --------------- |
| Affected contracts — single-graph evaluator | warm        | 5    | 1.92 s      | 1.75 s         | 1           | 0               |
| Affected contracts — single-graph evaluator | cold        | 3    | 3.28 s      | 3.09 s         | 1           | 0               |
| Affected contracts — reference CLI          | warm        | 3    | 43.08 s     | 42.91 s        | 0 tracked   | 22              |
| Affected contracts — reference CLI          | cold        | 3    | 67.00 s     | 66.83 s        | 0 tracked   | 22              |

The pinned 12-case suite (one graph init, 0 Nx subprocesses, per-case
selection/task checks only ~0.00–0.04 s after graph initialization) remains
well below the aspirational 10 s warm target. Graph initialization accounts
for ~1.2 s warm and ~2.5 s cold of evaluator wall time. The issue's earlier
observed 26.16 s baseline was on GitHub-hosted tooling; local reference CLI
runs with the default daemon enabled were ~20.4–20.9 s wall, still roughly an
order of magnitude slower than the evaluator. Three warm evaluator runs pinned
to four CPUs (`taskset -c 0-3`) had a 2.46 s median wall (2.29 s reported).

Candidate planning on the same real incremental/cumulative range
(`40a07ad`, incremental base `de1b76a`, cumulative base `cde724c`; 6 batched
queries, incremental/cumulative projects 1/1, validation tasks 1/2):

| Planner                                       | Runs | Median wall | Notes                                                                  |
| --------------------------------------------- | ---- | ----------- | ---------------------------------------------------------------------- |
| Single-graph evaluator (`--engine evaluator`) | 4    | 1.99 s      | 1 graph init, 0 Nx subprocesses, ~1.20 s graph init, 6 batched queries |
| Nx CLI reference (`--engine nx-cli`)          | 4    | 12.72 s     | prior per-query Nx CLI invocations                                     |

Local preflight work under the same four-CPU pin (contracts + dual-scope
candidate plan + sonar plan, excluding GitHub runner setup) measured 4.86 s
total: 2.39 s contracts, 2.30 s candidate plan, 0.16 s sonar plan. In normal
preflight the contract evaluator and candidate-plan evaluator remain separate
processes/steps so synthetic contract evidence, fail-closed contract failure
and candidate outputs stay isolated; each invocation still initializes the
graph once and computes both candidate scopes from that graph. Reusing one
graph across both preflight steps is not implemented (process boundary);
graph state is never cached across candidates/worktrees or cached for the
mandatory contract gate. Parity tests compare evaluator vs reference CLI
projects, tasks, prerequisite/continuous edges, deleted/renamed/root/empty/
identical ranges, real incremental/cumulative plans, deliberate broken
contracts, order isolation and incompatible-API/version fail-closed paths.

## Sonar optimization measurements and rejected experiments (#420)

Same-scope PR measurements on `ubuntu-24.04` with warm dependency/Sonar caches
(Go, NuGet and `~/.sonar/cache` restored from cache), using the structured
`evidence.sonar.phaseTimings` totals from the workflow (preparation start
through gate verification; excludes checkout/collect/upload/post steps) and
GitHub job/step timestamps. PR runs analyze the cumulative PR diff, not the
full main workspace; values are not comparable to full-main runs. Runner
performance varied across samples, so exact wall times are reported rather
than smoothing away variance.

| Candidate / run                      | Scope / cache       | Prepare  | Scanner install | Begin   | Build    | End      | Verify  | Measured total | Sonar job |
| ------------------------------------ | ------------------- | -------- | --------------- | ------- | -------- | -------- | ------- | -------------- | --------- |
| PR #422 `2055d0ad` run `51638249326` | cumulative PR, warm | 22.565 s | 2.313 s         | 4.197 s | 29.364 s | 52.683 s | 0.978 s | 115.653 s      | 124 s     |
| PR #425 `a0ce0150` run `51638247784` | cumulative PR, warm | 24.852 s | 0.433 s         | 6.639 s | 29.080 s | 47.684 s | 1.573 s | 117.541 s      | 127 s     |
| PR #425 `bc6272d9` run `51640291960` | cumulative PR, warm | 20.956 s | 2.415 s         | 6.331 s | 23.274 s | 35.721 s | 0.602 s | 93.284 s       | 102 s     |

- The paired baseline/Node-candidate runs (`2055d0ad` vs `a0ce0150`, launched
  together) showed the scanner `end` phase falling 52.683 s → 47.684 s
  (-5.0 s), with embedded Node runtime deployment eliminated (baseline log
  deployment 17:56:50.006→17:56:52.232, ~2.23 s; candidate used preinstalled
  Node 22.23.5 with no deployment) and JS/TS sensor time 7.12 s → 5.25 s.
  Both retained identical indexed-file counts (720), 18 tsconfig files and
  equal language/coverage sensor behavior.
- The final candidate (`bc6272d9`) removed the rejected candidates below and
  skipped the Sonar-job Go module download (the Go toolchain remained for
  coverage import; Go source sensor still analyzed 24 folders/59 files and
  reported no new warnings/errors). Its measured phases were 93.284 s / 102 s
  job, with required `Required` and `SonarCloud Code Analysis` checks passing;
  the lower build/end times also show runner-performance variance versus the
  earlier baseline samples (baseline job samples ranged 124–140 s).
- Both PR candidates preserved the full `dotnet-sonarscanner` begin/build/end
  path, all analyzers/languages, coverage verification and exact gate
  attribution. Deliberate failure detection was observed on candidate commits:
  PR #422 initially failed the gate on two new Python cognitive-complexity
  findings (`S3776`), and PR #425 failed on a GitHub Actions nesting finding
  (`S1066`); both were fixed and subsequent candidates passed. This confirms
  the gate remains blocking rather than a partial/weakened scan.

### Rejected or neutral experiments

| Experiment                                                                                                 | Observed result                                                                                                                                                                                                                                                                                                                            | Decision                        |
| ---------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------- |
| Cache `~/.dotnet/tools` for the pinned scanner                                                             | Cache restore step added 2.0 s plus 1.0 s install versus 2.0 s uncached install (net ~+1 s); real restore overhead exceeded the 4.6 MB install                                                                                                                                                                                             | Removed                         |
| `DOTNET_CLI_TELEMETRY_OPTOUT=1`, `DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1`, `DOTNET_NOLOGO=1` in Sonar job env | Setup detect ranged 2.9–9.5 s in baseline and 3.2–4.6 s with env; paired prepare 22.565 s baseline vs 24.852 s candidate; no consistent median gain                                                                                                                                                                                        | Removed as unproven             |
| MSBuild parallelism tuning (`dotnet build -m:4` etc.)                                                      | Local clean four-CPU builds: default ~26.5–27.7 s, `-m:4` ~27.0–27.4 s after build-server shutdown; existing default already parallel                                                                                                                                                                                                      | No change                       |
| Skip Azure Functions generated `WorkerExtensions` build in Sonar path                                      | Local clean four-CPU build improved 26.5 s → 20.6 s using private `_FunctionsBuildEnabled=false`, but this is an undocumented internal SDK property and alters packaging outputs; no supported public skip hook exists (upstream Azure Functions Worker SDK issue #3388)                                                                   | Rejected; documented blocker    |
| JVM/Node heap tuning                                                                                       | Scanner logs show Node default heap 4288 MB (4144 MB with preinstalled Node) and peak Java sensor memory ~2.2 GB; no OOM/GC bottleneck observed                                                                                                                                                                                            | No speculative tuning           |
| Consolidate `sonar.qualitygate.wait=true` with `ci_verify-sonar-gate`                                      | Scanner end gate wait measured 0.4–5.5 s and verifier 0.56–0.66 s (CE task wait 0.22–0.45 s); removing scanner wait shifts the same CE/gate wait into polling and can add a poll interval without removing wait time                                                                                                                       | Retained current dual guard     |
| Overlap Sonar preparation with Nx validation                                                               | PR #422 timings: preflight 33–48 s, Validate 147–191 s, Sonar setup+begin+build ~43–50 s + end/verify ~36–53 s. Starting Sonar after preflight and waiting in-job for the coverage artifact would add roughly 95–140 s of runner-consuming wait per run (increasing runner minutes) and cross-runner scanner-state transfer is unsupported | Retained sequencing; no overlap |

Cold-cache Sonar runs were not forced on shared GitHub Actions caches because
that would invalidate shared repository caches and require non-equivalent
candidate/key changes. The existing native cold-cache setup evidence from #379
(~52 s cold vs ~39 s warm validation setup) remains the documented cold
baseline; all same-candidate Sonar runs above are explicitly warm-cache runs.
No paid runner/service, new secret, permission or ruleset changes were added,
and #395's build-free deferral remains unchanged.

## CSharpier formatting migration measurements (#427)

Local environment: Linux x86_64, 16 logical CPUs, 30,990 MiB RAM, Node 22.23.4,
pnpm 12.21.0, .NET SDK 10.0.404, Nx 24.1.1, CSharpier 1.4.3. Legacy
measurements ran on a clean `origin/main` tree with a restored solution using
`dotnet format MemoryWell.slnx --verify-no-changes --no-restore` (and
`--include backends/core/Persistence/MemoryDocument.cs` for the one-file case).
CSharpier direct checks ran `dotnet tool run csharpier -- check backends
Directory.Build.props MemoryWell.slnx` over all 107 owned files. Nx timings used
the seven .NET formatting scopes (`dotnet-workspace` plus the six projects)
with isolated cache/workspace-data directories, `NX_NO_CLOUD=true`,
`NX_DAEMON=false` and `--parallel=4`.

| Formatting check                            | Temperature  | Runs | Measured wall time                       |
| ------------------------------------------- | ------------ | ---- | ---------------------------------------- |
| Legacy `dotnet format` full solution        | warm         | 3    | 19.57 / 20.06 / 20.20 s (median 20.06 s) |
| Legacy `dotnet format` one-file incremental | warm         | 3    | 9.28 / 9.43 / 9.56 s (median 9.43 s)     |
| CSharpier direct check (107 files)          | cold process | 3    | 1.12 / 1.09 / 1.13 s (median 1.12 s)     |
| Nx `format:check` (7 scopes)                | cold         | 1    | 5.88 s (7 tasks, 0 cache hits)           |
| Nx `format:check` (7 scopes)                | warm         | 2    | 1.70 / 1.67 s (7/7 cache hits)           |
| Nx `backends-core:format:check`             | cold         | 1    | 4.09 s                                   |

Local measurements are wall-clock process timings on one machine, including
MSBuild/workspace startup for legacy and Node/pnpm/Nx startup for the new path;
they are not GitHub runner billing figures or promises of cross-machine speedup.
The warm Nx cases are replayed task cache hits with declared inputs, while
`format` is uncacheable.

GitHub Actions comparison (native `ubuntu-24.04`, no container):

- Baseline successful main push run
  [`51654881567`](https://github.com/peterjokumsen/memorywell/actions/runs/51654881567)
  on `5f9e1a57`: Validate job 287 s; standalone `Check .NET formatting` step
  25 s; setup 34 s; incremental Nx validation 8 s (warm main cache); cumulative
  coverage validation 123 s. Structured report: 98 passed tasks, 94 cacheable
  observed with 87 hits / 7 misses (92.55%). This is warm-cache main full scope,
  not a cold baseline.
- Baseline fresh main dispatch
  [`51655219369`](https://github.com/peterjokumsen/memorywell/actions/runs/51655219369)
  (`fresh-validation=true`, `no-cloud=true`): Validate job failed after 392 s
  because the existing `test_nx_cache` regression did not clear inherited
  `NX_SKIP_NX_CACHE` inside a fresh Nx validation task. Its legacy .NET
  formatting step took 20 s and incremental Nx validation took 124 s before the
  cumulative phase hit that pre-existing failure. PR #432 fixes the test
  isolation so fresh runs exercise the real cache contract.
- Post-migration fresh dispatch
  [`51658966796`](https://github.com/peterjokumsen/memorywell/actions/runs/51658966796)
  on PR #433 candidate `ec0eba62` (`fresh-validation=true`, `no-cloud=true`):
  **Validate job passed** in 483 s; no standalone `.NET` formatting step;
  setup 41 s including `dotnet tool restore`; incremental Nx validation 140 s;
  cumulative coverage validation 206 s; coverage verification 27 s. Structured
  report: **105/105 passed tasks** (7 more than the 98-task baseline: the seven
  new `.NET` `format:check` tasks, with the standalone `.NET` step removed),
  100 cacheable misses / 0 hits under fresh-validation, 4 non-cacheable and 1
  unknown-cache task. That dispatch's branch Sonar analysis failed only on one
  new-code `typescript:S2871` finding in the PR1 helper sort; fixed by an
  explicit `localeCompare` comparator in PR1 before final PR validation.
- Normal stacked-PR CI run
  [`51658956336`](https://github.com/peterjokumsen/memorywell/actions/runs/51658956336)
  on `ec0eba62` passed `Required` and `SonarCloud Code Analysis` (Validate job
  377 s, PR cumulative/stacked scope). Final-head checks are linked from #427
  and the PRs.

Limitations: the fresh baseline failed before completion, so the live
post-migration job result is compared with the successful warm baseline plus the
fresh baseline's partial step timings; task scopes differ by the seven new
formatter tasks. The fresh post-migration candidate predates the one-line Sonar
fix and benchmark documentation commit. Local repeatability used one host and a
single cold Nx sample per scope; no unmeasured speedup is claimed.

## Web E2E sharding evaluation (#436)

Local benchmark environment (one host, no concurrent benchmark jobs): Linux
x86_64, 16 logical CPUs, Node 22.23.4, pnpm 12.21.0, Nx 24.1.1, Playwright
1.66.1, workspace code at `c79c3346` (same tree as the #436 stack PR 3; PR 4 is
documentation-only). Commands used the same `WEB_E2E_SCREENSHOTS=1 CI=1` scope
as nightly/PR web E2E:

```sh
rm -rf dist/.playwright
/usr/bin/time -f 'UNSHARDED_WALL=%e RSS=%M' env WEB_E2E_SCREENSHOTS=1 CI=1 \
  pnpm exec nx run-many -t e2e --projects=tag:platform:angular \
  --parallel=1 --skip-nx-cache --output-style=stream

# Two isolated project-level shards, measured sequentially to avoid the
# shared shell port 4200 collision noted below.
rm -rf dist/.playwright
env WEB_E2E_SCREENSHOTS=1 CI=1 pnpm exec nx run-many -t e2e \
  --projects=web-dashboard,web-shell,web-integrations,ci-dashboard \
  --parallel=1 --skip-nx-cache --output-style=stream
rm -rf dist/.playwright
env WEB_E2E_SCREENSHOTS=1 CI=1 pnpm exec nx run-many -t e2e \
  --projects=web-timeline,web-capture,web-review,web-admin,web-admin-invite-claim \
  --parallel=1 --skip-nx-cache --output-style=stream

# Native Playwright sharding of the slowest app.
cd apps/web-dashboard
WEB_E2E_SCREENSHOTS=1 CI=1 pnpm exec playwright test \
  --config playwright.config.mts --shard=1/2
WEB_E2E_SCREENSHOTS=1 CI=1 pnpm exec playwright test \
  --config playwright.config.mts --shard=2/2

# Nx Atomizer (inferred per-spec e2e-ci tasks).
WEB_E2E_SCREENSHOTS=1 CI=1 pnpm exec nx run web-capture:e2e-ci \
  --skip-nx-cache --output-style=stream
```

### Measured local results

Unsharded full web scope (`tag:platform:angular`, 9 projects including
`ci-dashboard`):

| Run                              | Wall time           | Nx duration | Tests (passed/skipped) | Screenshots | Peak RSS |
| -------------------------------- | ------------------- | ----------- | ---------------------- | ----------- | -------- |
| Unsharded 1 runner               | 695.32 s (11m35)    | 11m32       | 212 (208/4)            | 134         | ~855 MiB |
| Project shard A (4 projects)     | 226.85 s (3m47)     | 3m44        | 108 (104/4)            | 59          | ~811 MiB |
| Project shard B (5 projects)     | 282.44 s (4m41)     | 4m41        | 104 (104/0)            | 75          | ~834 MiB |
| Shard sum / two-runner ideal max | 509.29 s / 282.44 s | —           | 212 total              | 134 total   | —        |

Parity checks: shard A+B test records exactly matched the unsharded JUnit
multiset (212 test entries, no missing or extra tests), shard screenshot sets
were disjoint and their union exactly matched all 134 unsharded PNGs (no
missing/duplicate screenshots), and the four skipped tests were the same
`web-shell` skips in both the unsharded and shard-A JUnit records. The
unsharded run was executed first
and shard runs later; per-app Playwright durations were ~30% lower in the
warmer later runs (for example `web-dashboard` 1.9m → 1.3m), so the raw local
wall difference is **not** used as a speedup claim.

Live GitHub-hosted unsharded baseline from successful `nightly-e2e` runs:
run `51613471471` Web E2E job 362 s (6m02; run step 271 s, toolchain setup
34 s, CLI build 21 s) and run `51654881577` Web E2E job 326 s (5m26; run step
233 s, toolchain setup 56 s, CLI build 2 s). Both ran all Web suites with
`--parallel=1`; the publish/report job added ~1–3m after Web E2E.

Native Playwright `--shard=i/2` on `web-dashboard` (same warmed candidate):

| Run                     | Wall time         | Tests    | Screenshots |
| ----------------------- | ----------------- | -------- | ----------- |
| Unsharded warmed        | 91.52 s           | 42       | 30          |
| Playwright shard 1 of 2 | 36.54 s           | 21       | 10          |
| Playwright shard 2 of 2 | 46.59 s           | 21       | 20          |
| Sum / two-runner max    | 83.13 s / 46.59 s | 42 total | 30 total    |

The native shards' test multiset matched all 42 unsharded tests and their
screenshot sets were disjoint, unioning to the exact 30-file unsharded tree.
Each shard independently starts the shell/remote web servers; on a shared host
the two shard processes collide on shell port 4200 unless isolated
(`http://localhost:4200 is already used` was observed when attempted
concurrently). A live second runner would also duplicate the measured ~34–56 s
checkout/toolchain setup and add artifact-transfer overhead.

Nx Atomizer assessment: the inferred graph currently has 18 per-spec `e2e-ci--*`
tasks across 9 Playwright projects (plus 9 aggregate `e2e-ci` no-op groups and
9 `e2e-ci--merge-reports` targets). Each per-spec task launches a separate
Playwright process/server chain, all remain non-cacheable, and the shared shell
port serializes/conflates concurrent attempts. `web-capture:e2e-ci` took
48.14 s wall for its 2 spec tasks (19 tests, 15 screenshots) versus 41.9 s for
the same warmed `web-capture:e2e` test suite, with separate per-spec JUnit/blob
outputs requiring an explicit merge-reports target. The executor's
`expectedSuites` check only **warns** when blob report counts mismatch; it
does not fail closed on missing suites.

### Decision: keep single-runner unsharded E2E

Sharding is **not enabled** in this stack. Rationale:

- PR validation is affected-only; most PRs run zero or one Web suite, where a
  second runner duplicates ~34–56 s of live checkout/toolchain setup and
  artifact overhead while Web E2E is normally not the Required/Sonar critical
  path. No end-to-end Required wall-time improvement is proven.
- The nightly full suite shows local wall reduction, but the local series has
  a warm-order confound; enabling it would add project partitioning, per-shard
  artifact names, expected-shard completeness, blob/report merging, screenshot
  tree assembly/provenance and a new fan-in path feeding the existing Pages/PR
  publisher trust boundary. That is substantial new failure surface for a
  non-blocking nightly and increases billed runner minutes/artifacts.
- Nx Atomizer adds per-spec server overhead and its merge check warns rather
  than fails closed on missing suites; native Playwright sharding requires
  custom completeness/report/screenshot merging and does not preserve
  baseline/provenance semantics by itself.
- The existing single-runner path remains the simple rollback/fallback: it
  preserves current public artifact names, single writer/publisher, merged
  JUnit/HTML reports, screenshot baseline provenance and expected-vs-actual
  coverage, failure propagation and cancellation. Existing regression suites
  (`test_nightly_gate.py`, `test_screenshot_publish.py`, `test_reports_noop.py`,
  `test_workflows.py`) pass. BFF E2E stays single-runner; no Nx Cloud Workers,
  per-spec caching, paid services, unit-test sharding or workflow changes were
  introduced.

Limitations: shard runs were measured sequentially on one host (project-level
shards to avoid shared port collision); no concurrent two-runner local wall
measurement or live sharded GitHub run was performed because rollout was not
justified. No savings claim is made beyond the measured table above.

## Reusable project-level E2E execution and hosted benchmark requirements (#482)

Three stacked layers add validated Nx project matrices, a `workflow_call`-only
`.github/workflows/e2e.yml`, fail-closed per-project evidence fan-in and canonical
report/screenshot assembly, then opt-in caller integration. Parallel mode runs
one explicit Nx project target per isolated `ubuntu-24.04` runner with initial
`max-parallel: 3` and `fail-fast: false`; serial execution remains the default
and rollback path. No Nx Cloud Workers, new paid services, new secrets or
broader permissions are added.

### Established threshold before hosted tests

- **Material benefit:** same-candidate, repeated hosted cold/warm serial-vs-
  project-parallel A/B runs show at least a 15% reduction in end-to-end nightly
  wall time or Required critical path, without regressing representative 0/1/
  multi-project PR scopes.
- **Cost/reliability limit:** summed/billed runner minutes do not increase by
  more than 10% (owner-approved budget is still required for any increase), no
  new failures/flakes, exact test/screenshot/report parity, and acceptable
  queue/fan-in latency. Available allowance and explicit per-minute pricing
  must be supplied separately; summed durations are never relabeled as billed
  minutes or cost.
- **Rollout rule:** only enable parallel by default after both thresholds pass
  on hosted runners; otherwise keep serial default and record an explicit
  owner-approved deferral.

### Current decision and evidence status (2026-12-25)

**Retain serial default; parallel remains explicit opt-in.** Hosted benchmark
defects found during the pilot were fixed in #494 (composite `shell: bash` and
MSBuild-safe `E2E_PLATFORM`) and #495 (discover JUnit/evidence paths for BFF and
exclude skipped/non-runner check jobs from benchmark timing).

Final paired no-Pages pilot on immutable fixed candidate `2db3b72`:

| Metric                      | Serial `51830662710`        | Project-parallel `51830672017` | Delta                                             |
| --------------------------- | --------------------------- | ------------------------------ | ------------------------------------------------- |
| Active wall (runner jobs)   | 580 s                       | 553 s                          | -27 s (-4.66%)                                    |
| Run wall (including queue)  | 584 s                       | 1134 s                         | +550 s                                            |
| Dispatch queue              | 3 s                         | 580 s                          | +577 s (queued concurrently)                      |
| Summed job time             | 679 s                       | 1355 s                         | +676 s                                            |
| Ceil-rounded billed minutes | 13                          | 33                             | +20 (~2.54×)                                      |
| Failed jobs                 | 0                           | 0                              | —                                                 |
| Web E2E tests (JUnit/check) | 336 (332 passed, 4 skipped) | 332 passed, 4 skipped          | exact per-project JUnit counts match (9 projects) |
| BFF E2E tests               | 8 passed                    | 8 passed                       | matching counts                                   |
| Web screenshots             | 230 PNGs                    | 230 PNGs                       | same path set; 17 byte-level hash differences     |

Both runs succeeded with `skip-report-publication=true`; no Pages deployment
occurred. Cost is unavailable because no explicit per-minute price/billing
allowance was supplied (public-repo standard runner usage does not add a paid
service). This one-pair comparison is not cold/warm repeated, but it already
misses the pre-established material threshold: only 4.66% active-wall
improvement (threshold ≥15%) with a ~2.54× runner-minute estimate increase
(limit ≤10%). The parallel default is therefore **not** enabled; serial remains
default/rollback and parallel remains explicit opt-in. Per-project JUnit
counts matched exactly across all 9 web projects; the 230 screenshot paths
matched with 17 byte-level hash differences recorded for follow-up rather than
claimed as byte-identical parity.

### Batching recommendation (next experiment, not implemented)

One isolated runner per Nx project does not pay for its duplicated
checkout/toolchain setup, inventory planning, artifact transfer and fan-in.
The better next design is a deterministic batch matrix: partition the
graph-selected projects into 2–3 isolated runner batches (for example 3 web
batches plus the single BFF project) and run each batch with
`nx run-many -t e2e --projects="<batch projects>" --parallel=1`. This keeps
Nx-selected inventory, avoids spec splitting and shared-port collisions, cuts
setup/artifact/fan-in overhead and preserves the same fan-in validation and
canonical artifacts; affected PRs with zero/one project use the single-batch
path without extra fan-in. It requires a follow-up implementation and hosted
A/B benchmark against the serial baseline before any default change.

### Reproducible pilot procedure

1. Choose one immutable candidate commit on a branch containing this stack.
   Dispatch `nightly-e2e.yml` at that exact commit in serial and parallel modes
   with Pages publication disabled (`-f skip-report-publication=true`) so the
   pilot creates no live Pages deployment:
   `gh workflow run nightly-e2e.yml --ref <sha> -f e2e-execution-mode=serial -f skip-report-publication=true`
   and the same with `-f e2e-execution-mode=parallel`.
2. Capture cold and warm repeats (alternate order/control cache state), plus
   representative affected PR dispatch scopes. Do not use a single warm-order
   run as the sole comparison.
3. Measure hosted and artifact evidence without inventing values:

   ```sh
   ./tools/shims/ci e2e-benchmark \
     --serial-run <id> --parallel-run <id> \
     --serial-report <downloaded-ci-report.json> \
     --parallel-report <downloaded-ci-report.json> \
     --output ci-reports/e2e-benchmark.json \
     --markdown ci-reports/e2e-benchmark.md \
     --price-per-minute <owner-approved-rate>
   ```

   Without `--price-per-minute` the tool reports cost as unavailable. It fails
   closed on malformed or truncated jobs payloads and labels incomplete/failed
   jobs as not a clean comparison. Compare per-project test identity/counts,
   screenshots/manifest parity and report artifacts alongside job timings.

4. If material benefit and acceptable cost/reliability are proven, enable the
   default through repository variable `E2E_EXECUTION_MODE=parallel` (initial
   `E2E_MAX_PARALLEL=3`) and record run links/threshold evidence on #482/#278.
   Rollback is immediate: set/clear `E2E_EXECUTION_MODE=serial` or omit the
   dispatch input. The existing serial `web-e2e`/`bff-e2e` and nightly serial
   jobs remain intact with unchanged canonical artifact names, baseline
   provenance and one writer/publisher; parallel fan-in validates exact
   project evidence before emitting the same canonical artifacts.
