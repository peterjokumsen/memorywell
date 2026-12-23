## CI workflow dashboard — **PASS**
> Schema v1 · generated `2026-12-23T09:30:10Z` · consolidated report

### Run context

- **Candidate:** `2116b7dfd4fd3a41700938629fa3d714d649aabe` · ref `nx-cloud-setup` · PR [#343](https://github.com/peterjokumsen/memorywell/pull/343)
- **Base:** `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3` · ref `main`
- **Scope:** affected (pr-cumulative) · validation: affected (pr-cumulative)
- **Scope refs:** base `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3` · head `2116b7dfd4fd3a41700938629fa3d714d649aabe` · incremental base `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3` · cumulative base `e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3`
- **No affected tasks:** no
- **Workflow run:** [51279026798 (attempt 1)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798) · event `pull_request`
- **Report generated:** `2026-12-23T09:30:10Z`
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

<details><summary>All recorded checks (34)</summary>

| Check | Producer | Requirement | Status | Reason |
| --- | --- | --- | --- | --- |
| Fast pre-commit hooks | validate | required | success | - |
| Nx formatting | validate | required | success | - |
| .NET formatting | validate | required | success | - |
| Go formatting | validate | required | success | - |
| Shell syntax, ShellCheck and logging | validate | required | success | - |
| Compile Bicep templates | validate | required | not-applicable | Bicep build and format skipped on an exact build/bicep cache hit. |
| Bicep formatting | validate | required | not-applicable | Bicep build and format skipped on an exact build/bicep cache hit. |
| Nx conformance checks | validate | required | success | - |
| Documentation duplication | validate | required | success | - |
| Unified Nx lint, build and test:coverage | validate | required | success | - |
| Mandatory coverage outputs | validate | required | success | - |
| .NET coverage summary | validate | informational | success | - |
| Web and agnostic coverage summary | validate | informational | success | - |
| Tools coverage summary | validate | informational | success | - |
| Playwright E2E tests | web-e2e | required | success | - |
| Screenshot baseline selection | web-e2e | informational | success | - |
| Screenshot comparison | web-e2e | required | success | - |
| Screenshot report provenance | web-e2e | required | success | - |
| Screenshot diff artifact | web-e2e | informational | success | - |
| Published E2E test results | web-e2e | informational | success | - |
| Playwright E2E tests | bff-e2e | required | success | - |
| Published E2E test results | bff-e2e | informational | success | - |
| SonarCloud scanner begin | sonar | required | success | - |
| .NET build for SonarCloud | sonar | required | success | - |
| SonarCloud scanner end | sonar | required | success | - |
| Exact SonarCloud quality gate verification | sonar | required | success | - |
| Build candidate workspace image | ci-image | required | success | - |
| Smoke-test candidate workspace image | ci-image | required | success | - |
| Validate Nx workspace | required | required | success | - |
| E2E (web) | required | required | success | - |
| E2E (BFF) | required | required | success | - |
| SonarCloud analysis | required | required | success | - |
| CI image validation | required | required | success | - |
| Required aggregate gate | required | required | success | - |

</details>

### Nx execution and cache
- **Execution mode:** local — Non-distributed local Nx execution (reference run 51279026798).
- **Nx Cloud:** enabled — Nx Cloud invocation used workspace credentials. · [Nx Cloud run](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1)

| Invocation | Mode | Scope | Command | Duration | Exit | Tasks | Cache |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `nx-validation` | local | affected | `nx affected -t lint build test:coverage --base=e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3 --head=2116b7dfd4fd3a41700938629fa3d714d649aabe --parallel=2` | 3m 14s | 0 | 69 | 7 remote / 0 local / 60 miss |

- **Nx task metadata:** available — available invocations 1 · unavailable 0 · incomplete 0
- **Cache hit rate:** 7/67 (10.4%) — measured denominator: cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)
- **Tasks:** total 69 · passed 69 · failed 0 · skipped 0 · cancelled 0 · unknown 0
- **Cache breakdown:** remote hits 7 · local hits 0 · misses 60 · non-cacheable 2 · unknown cache 0

<details><summary>Slowest Nx tasks</summary>

| Task | Project | Target | Duration |
| --- | --- | --- | --- |
| `web-chat:build` | web-chat | build | 15.4s |
| `web-shell:test:coverage` | web-shell | test:coverage | 14.2s |
| `screenshot-report:test:coverage` | screenshot-report | test:coverage | 9s |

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
| web-chat | 3 | 0 | 0 | 3 |
| web-dashboard | 3 | 0 | 0 | 3 |
| web-review | 3 | 0 | 0 | 3 |
| web-shell | 3 | 0 | 0 | 3 |
| web-timeline | 3 | 0 | 0 | 3 |
| @memorywell/api-plugin | 2 | 0 | 1 | 1 |
| @memorywell/web-plugin | 2 | 0 | 1 | 1 |
| MemoryWell.Api | 2 | 0 | 0 | 2 |
| MemoryWell.Core | 2 | 0 | 0 | 2 |
| MemoryWell.Functions | 2 | 0 | 0 | 2 |
| MemoryWell.WebBff | 2 | 0 | 0 | 2 |
| ts-lib-api-client | 2 | 0 | 0 | 2 |
| ts-lib-domain | 2 | 0 | 1 | 1 |
| web-lib-auth | 2 | 0 | 0 | 2 |
| web-lib-ui | 2 | 0 | 0 | 2 |
| @memorywell/ts-lib-api-types | 1 | 0 | 0 | 1 |
| web-lib-e2e | 1 | 0 | 0 | 1 |
| web-lib-federation | 1 | 0 | 0 | 1 |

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
| `ts-lib-api-client:lint` | success | miss | unavailable |
| `ts-lib-api-client:test:coverage` | success | miss | unavailable |
| `MemoryWell.Core:build` | success | miss | unavailable |
| `web-lib-federation:lint` | success | miss | unavailable |
| `MemoryWell.Api:build` | success | miss | unavailable |
| `MemoryWell.Functions:build` | success | miss | unavailable |
| `MemoryWell.WebBff:build` | success | miss | unavailable |
| `MemoryWell.Core.Tests:build` | success | miss | unavailable |
| `MemoryWell.Api.Tests:build` | success | miss | unavailable |
| `MemoryWell.WebBff.Tests:build` | success | miss | unavailable |
| `MemoryWell.Functions.Tests:build` | success | miss | unavailable |
| `web-lib-auth:lint` | success | miss | unavailable |
| `web-lib-auth:test:coverage` | success | miss | unavailable |
| `web-lib-e2e:lint` | success | miss | unavailable |
| `web-lib-ui:lint` | success | miss | unavailable |
| `web-lib-ui:test:coverage` | success | miss | unavailable |
| `MemoryWell.Core:lint` | success | miss | unavailable |
| `MemoryWell.Functions:lint` | success | miss | unavailable |
| `MemoryWell.Api:lint` | success | miss | unavailable |
| `web-admin-invite-claim:lint` | success | miss | unavailable |
| `MemoryWell.WebBff:lint` | success | miss | unavailable |
| `web-admin-invite-claim:build` | success | miss | unavailable |
| `web-admin-invite-claim:test:coverage` | success | miss | unavailable |
| `screenshot-report:lint` | success | miss | unavailable |
| `MemoryWell.Functions.Tests:lint` | success | miss | unavailable |
| `screenshot-report:test:coverage` | success | miss | unavailable |
| `@memorywell/ts-lib-api-types:lint` | success | miss | unavailable |
| `MemoryWell.Core.Tests:lint` | success | miss | unavailable |
| `MemoryWell.Api.Tests:lint` | success | miss | unavailable |
| `web-dashboard:lint` | success | miss | unavailable |
| `web-dashboard:build` | success | miss | unavailable |
| `MemoryWell.WebBff.Tests:lint` | success | miss | unavailable |
| `web-timeline:lint` | success | miss | unavailable |
| `web-dashboard:test:coverage` | success | miss | unavailable |
| `web-timeline:build` | success | miss | unavailable |
| `@memorywell/api-plugin:lint` | success | miss | unavailable |
| `web-timeline:test:coverage` | success | miss | unavailable |
| `@memorywell/web-plugin:lint` | success | miss | unavailable |
| `web-capture:lint` | success | miss | unavailable |
| `web-capture:test:coverage` | success | miss | unavailable |
| `web-review:lint` | success | miss | unavailable |
| `web-capture:build` | success | miss | unavailable |
| `web-review:test:coverage` | success | miss | unavailable |
| `web-review:build` | success | miss | unavailable |
| `web-admin:lint` | success | miss | unavailable |
| `web-admin:test:coverage` | success | miss | unavailable |
| `web-admin:build` | success | miss | unavailable |
| `web-shell:lint` | success | miss | unavailable |
| `web-shell:test:coverage` | success | miss | unavailable |
| `web-chat:lint` | success | miss | unavailable |
| `web-shell:build` | success | miss | unavailable |
| `web-chat:test:coverage` | success | miss | unavailable |
| `ci-cli:lint` | success | miss | unavailable |
| `web-chat:build` | success | miss | unavailable |
| `ci-cli:test:coverage` | success | miss | unavailable |
| `MemoryWell.Core.Tests:test:coverage` | success | miss | unavailable |
| `MemoryWell.Api.Tests:test:coverage` | success | miss | unavailable |
| `MemoryWell.WebBff.Tests:test:coverage` | success | miss | unavailable |
| `MemoryWell.Functions.Tests:test:coverage` | success | miss | unavailable |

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
- web-shell: verified 2 coverage report(s)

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

| Link | Kind | URL |
| --- | --- | --- |
| [Workflow run](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798) | run | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798` |
| [Nx Cloud run](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1) | cloud | `https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1` |
| [Screenshot diff artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640162345) | artifact | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640162345` |
| [Screenshot artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17639487900) | artifact | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17639487900` |
| [Playwright report artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640601044) | artifact | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640601044` |
| [Playwright report artifact](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640440652) | artifact | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/artifacts/17640440652` |
| [SonarCloud dashboard](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&analysisId=0fa6ac27-2d3d-4701-9b60-93b69d2164b9) | check | `https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&analysisId=0fa6ac27-2d3d-4701-9b60-93b69d2164b9` |
| [Nx Cloud resource usage run](https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1) | cloud | `https://cloud.nx.app/cipes/6b2b7c2f97562d8df88d2ce1` |
| [Job: E2E (BFF)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862208) | job | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862208` |
| [Job: E2E (web)](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862453) | job | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862453` |
| [Job: Validate workspace](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862566) | job | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862566` |
| [Job: SonarCloud analysis](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774535) | job | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774535` |
| [Job: Workspace image / Validate workspace image](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774939) | job | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158404774939` |
| [Job: Required](https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158406242379) | job | `https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158406242379` |

- **Report artifacts:** `ci-report-workflow` (`ci-report.json`, `ci-report.md`); producer reports: `ci-report-validate`, `ci-report-web-e2e`, `ci-report-bff-e2e`, `ci-report-sonar`, `ci-report-ci-image`, `ci-report-required`.
- **Raw evidence:** job logs, `coverage` artifact, Playwright report/test-output/screenshot artifacts, and Nx Cloud run/resource views linked above.

- **Contract/docs:** `docs/CI_REPORTING.md`, `docs/CI_WORKERS.md`, `docs/REMEDIATION.md`.
- **Next step:** human review and merge remain required; reporting never replaces the authoritative `Required` or `SonarCloud Code Analysis` checks.
