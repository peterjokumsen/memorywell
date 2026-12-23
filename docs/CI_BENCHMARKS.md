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

### Remote GitHub-hosted benchmark status

Actual GitHub-hosted same-candidate cold/warm timings, runner-minute billing
and Nx Cloud credits require authorized Actions/billing access after pushing
the stacked candidates. Where that evidence was not available in the
implementation environment, it is recorded as unavailable rather than
estimated as measured. PR CI runs provide candidate Required/Sonar parity and
the post-migration timings that replace the historical container baseline; no
paid services, increased quota or default worker distribution were introduced.
