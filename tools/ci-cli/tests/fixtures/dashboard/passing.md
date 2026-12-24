## CI workflow dashboard — **PASS**
> Schema v1 · reporting complete · generated `2026-12-23T09:30:10Z` · consolidated report

### Run context

- **Candidate:** `2116b7dfd4fd3a41700938629fa3d714d649aabe` · ref `nx-cloud-setup` · PR [#343](https://github.com/peterjokumsen/memorywell/pull/343)
- **Base:** `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3` · ref `main`
- **Scope:** affected (pr-cumulative) · validation: affected (pr-cumulative)
- **Scope refs:** base `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3` · head `2116b7dfd4fd3a41700938629fa3d714d649aabe` · incremental base `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3` · cumulative base `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3`
- **No affected tasks:** no
- **Workflow run:** [51279026798 (attempt 1)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798) · event `pull_request`
- **Elapsed (measured):** 8m 16s through report generation (not final workflow wall time); completed job time 16m 51s

### Check matrix

**Required checks (authoritative `Required` gate)**

| Check | Requirement | Status | Duration | Details |
| --- | --- | --- | --- | --- |
| Validate Nx workspace | required | success | 5m 1s | [Validate Nx workspace](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862566) |
| E2E (web) | required | success | 5m 56s | [E2E (web)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862453) |
| E2E (BFF) | required | success | 1m 47s | [E2E (BFF)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862208) |
| SonarCloud analysis | required | success | 2m 21s | [SonarCloud analysis](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774535) |
| CI image validation | required | success | 1m 13s | [CI image validation](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774939) |

**Gate decision:** success (authoritative)

<details><summary>All recorded checks (32): 32 success</summary>

All recorded checks succeeded or were not applicable; full per-producer check rows are in `ci-report-workflow` JSON.

</details>

### Nx execution and cache
- **Execution mode:** local — Non-distributed local Nx execution (reference run 51279026798).
- **Nx Cloud:** enabled — Nx Cloud invocation used workspace credentials. · [Nx Cloud run](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1)

<details><summary>Nx invocations (1)</summary>

| Invocation | Mode | Scope | Command | Duration | Exit | Tasks | Cache |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `nx-validation` | local | affected | `nx affected -t lint build format:check test:coverage --base=e60bba6f39e598f6b4e5bfa8a6facc14fe ...[truncated]... dfd4fd3a41700938629fa3d714d649aabe --parallel=2` | 3m 14s | 0 | 69 | 7 remote / 0 local / 60 miss |

</details>

- **Nx task metadata:** available — available invocations 1 · unavailable 0 · incomplete 0
- **Cache hit rate:** 7/67 (10.4%) — measured denominator: cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)
- **Tasks:** total 69 · passed 69 · failed 0 · skipped 0 · cancelled 0 · unknown 0
- **Cache breakdown:** remote hits 7 · local hits 0 · misses 60 · non-cacheable 2 · unknown cache 0

<details><summary>Slowest Nx tasks (top 3)</summary>

| Task | Project | Target | Cache | Duration |
| --- | --- | --- | --- | --- |
| `web-chat:build` | web-chat | build | unknown | 15.4s |
| `web-shell:test:coverage` | web-shell | test:coverage | unknown | 14.2s |
| `screenshot-report:test:coverage` | screenshot-report | test:coverage | unknown | 9s |

</details>

<details><summary>Target breakdown</summary>

| Target | Tasks | Failed | Cache hits | Cache misses |
| --- | --- | --- | --- | --- |
| lint | 28 | 0 | 1 | 27 |
| test:coverage | 21 | 0 | 4 | 17 |
| build | 18 | 0 | 2 | 16 |
| ensure-coverage-dir | 2 | 0 | 0 | 0 |

</details>

<details><summary>Project breakdown (28)</summary>

| Project | Tasks | Failed | Cache hits | Cache misses |
| --- | --- | --- | --- | --- |
| memwell-cli | 4 | 0 | 3 | 0 |
| MemoryWell.Api.Tests | 3 | 0 | 0 | 3 |
| MemoryWell.Core.Tests | 3 | 0 | 0 | 3 |
| MemoryWell.Functions.Tests | 3 | 0 | 0 | 3 |
| MemoryWell.WebBff.Tests | 3 | 0 | 0 | 3 |
| ci-cli | 3 | 0 | 0 | 2 |
| screenshot-report | 3 | 0 | 1 | 2 |
| web-admin | 3 | 0 | 0 | 3 |
| web-admin-invite-claim | 3 | 0 | 0 | 3 |
| web-capture | 3 | 0 | 0 | 3 |

_Showing 10 of 28 projects (failed first); full breakdown in `ci-report-workflow` JSON._

</details>

<details><summary>Nx tasks (69)</summary>

| Task | Status | Cache | Duration |
| --- | --- | --- | --- |
| `ts-lib-domain:test:coverage` | success | remote-hit | unavailable |
| `screenshot-report:build` | success | remote-hit | unavailable |
| `memwell-cli:lint` | success | remote-hit | unavailable |
| `memwell-cli:build` | success | remote-hit | unavailable |
| `@memorywell/api-plugin:test:coverage` | success | remote-hit | unavailable |
| `@memorywell/web-plugin:test:coverage` | success | remote-hit | unavailable |
| `memwell-cli:ensure-coverage-dir` | success | non-cacheable | unavailable |
| `memwell-cli:test:coverage` | success | remote-hit | unavailable |
| `ci-cli:ensure-coverage-dir` | success | non-cacheable | unavailable |
| `ts-lib-domain:lint` | success | miss | unavailable |

_Showing 10 of 69 tasks (failed first); full task evidence is in `ci-report-workflow` JSON._

</details>

### Workers, resources and credits
- **Workers:** not used (execution mode local).
- **Resource usage:** **unavailable** — Raw resource metrics were not collected by the reference run; the resource usage report is available only in the Nx Cloud UI for this historical run.
  - Nx Cloud resource view: [open run Resource usage tab](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1)
- **Credits (measured):** **unavailable** — Nx Cloud credit usage is owner billing data; CI tokens do not expose a reliable measured balance.
- **Credits (estimate, not billed):** 510 credits — Published BYO CI pricing (2026-12-23): 500 credits per CI pipeline execution + 10 credits per non-distributed resource report on the same machine.

### Tests, coverage and visual evidence

**Tests**

| Suite | Platform | Status | Passed | Failed | Skipped | Total | Duration | Report |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Web E2E tests | angular | passed | 199 | 0 | 4 | 203 | unavailable | - |
| BFF E2E tests | dotnet | passed | 6 | 0 | 0 | 6 | unavailable | - |
| Workspace tests | workspace | not-collected | unavailable | unavailable | unavailable | unavailable | unavailable | No structured workspace JUnit report was produced; existing coverage artifacts do not contain test counts. |

_Zero tests (`empty`), missing reports (`not-collected`/`unavailable`) and genuine passes are reported distinctly._

**Coverage**

- **Status:** success · verification success · required yes

| Coverage group | Status | Lines | Branches | Reports | Source | Reason |
| --- | --- | --- | --- | --- | --- | --- |
| .NET | available | 45.1% | 36.6% | 4 | ci-reports/coverage-dotnet.json | - |
| Web and agnostic libs | available | 92.6% | 83.6% | 13 | ci-reports/coverage-web.json | - |
| CI CLI | available | 96.4% | unavailable | 1 | ci-reports/coverage-ci-cli.json | - |
| Go CLI | available | 84.2% | unavailable | 0 | go tool cover -func | - |

<details><summary>Coverage verification messages</summary>

- MemoryWell.Api.Tests: verified 1 coverage report(s)
- MemoryWell.Core.Tests: verified 1 coverage report(s)
- MemoryWell.Functions.Tests: verified 1 coverage report(s)
- MemoryWell.WebBff.Tests: verified 1 coverage report(s)
- ci-cli: verified 1 coverage report(s)
- memwell-cli: verified 1 coverage report(s)
- screenshot-report: verified 2 coverage report(s)
- ts-lib-api-client: verified 2 coverage report(s)
- ts-lib-domain: verified 2 coverage report(s)
- web-admin: verified 2 coverage report(s)
- _1 more message in `ci-report-workflow` JSON._

</details>


**Visual regression evidence**

- **Baseline:** valid — no reason recorded · label nightly-web-screenshots.yml run #51024562222
  - Provenance: run [51024562222](https://github.com/peterjokumsen/memorywell/actions/runs/51024562222) · commit `86217e874ad6932c3656b8d6ba2f372d2d760d5b` · branch main · captured 2026-12-22T09:44:15Z
- **Capture:** succeeded · scope affected
- **Comparison:** compared · complete yes · comparable yes
- **Compared screenshots (measured):** changed 38 · new 54 · removed 0 · unchanged 42
- **Current capture provenance:** run [51279026798](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798) · commit `2116b7dfd4fd3a41700938629fa3d714d649aabe` · captured 2026-12-23T07:50:45Z

### SonarCloud and workspace image validation

- **SonarCloud:** success · gate OK · analysis `0fa6ac27-2d3d-4701-9b60-93b69d2164b9` · project `peterjokumsen_memorywell`
  - [SonarCloud dashboard](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&analysisId=0fa6ac27-2d3d-4701-9b60-93b69d2164b9)

- **Workspace image:** success · mode build · reason matched-inputs
  - Matched inputs: `.github/workflows/ci.yml` · candidate `memorywell-workspace:candidate-2116b7dfd4fd3a41700938629fa3d714d649aabe` · image ID -

### Links and drill-down

<details><summary>Direct links (14)</summary>

- [Workflow run](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798) (run)
- [Nx Cloud run](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1) (cloud)
- [Screenshot diff artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640162345) (artifact)
- [Screenshot artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17639487900) (artifact)
- [Playwright report artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640601044) (artifact)
- [Playwright report artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640440652) (artifact)
- [SonarCloud dashboard](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&analysisId=0fa6ac27-2d3d-4701-9b60-93b69d2164b9) (check)
- [Nx Cloud resource usage run](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1) (cloud)
- [Job: E2E (BFF)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862208) (job)
- [Job: E2E (web)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862453) (job)
- [Job: Validate workspace](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862566) (job)
- [Job: SonarCloud analysis](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774535) (job)
- [Job: Workspace image / Validate workspace image](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774939) (job)
- [Job: Required](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158406242379) (job)

</details>

- **Report artifacts:** `ci-report-workflow` (`ci-report.json`, `ci-report.md`); producer reports: `ci-report-validate`, `ci-report-web-e2e`, `ci-report-bff-e2e`, `ci-report-sonar`, `ci-report-ci-image`, `ci-report-required`.
- **Raw evidence:** job logs, `coverage` artifact, Playwright report/test-output/screenshot artifacts, and Nx Cloud run/resource views linked above.

- **Contract/docs:** `docs/CI_REPORTING.md`, `docs/CI_WORKERS.md`, `docs/REMEDIATION.md`.
- **Next step:** human review and merge remain required; reporting never replaces the authoritative `Required` or `SonarCloud Code Analysis` checks.
