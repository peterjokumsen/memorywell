# Deployed dev performance benchmark

> **Historical baseline note:** timelines mentioning
> `persistence/processing`, PostgreSQL/`psycopg`, embeddings, events or Workers
> record pre-BYOAI measurements. Those code paths were retired by #552; current
> manual writes are deterministic and synchronous.

`apps/web-perf` is an opt-in Playwright project for measuring the
already-deployed dev app without provisioning, deploying, mutating data or
adding required CI work. The harness is intentionally separate from the normal
`E2E` tests and from the mandatory `Required`/Sonar checks.

## Cost and safety guardrails

- Benchmark only an existing deployed dev URL. No staging provisioning, Azure
  configuration change, always-ready instance, paid monitoring service,
  persistent keep-alive or synthetic traffic loop is added.
- The harness performs low-rate, read-only GET navigations and fails a run if
  any non-read-only request is observed. It never calls login, invite claim or
  AI endpoints.
- Repetitions and timeouts are bounded (`PERF_REPETITIONS` 1–10,
  `PERF_IDLE_WAIT_MS` 0–300000, navigation timeout 1–120 seconds).
- Reports contain sanitized paths and aggregate metrics only. Request/response
  bodies, cookies, authorization headers, query strings, opaque IDs, tokens,
  credentials and raw auth state are never written. Playwright traces,
  screenshots, video and HAR capture are disabled.
- Authenticated benchmarking requires an explicit owner-provided Playwright
  storage state outside the repository. Never commit auth state; the manual
  workflow accepts it only through the optional
  `PERF_AUTH_STORAGE_STATE_JSON` secret and deletes the temporary copy before
  artifacts are uploaded.
- Manual workflow artifacts are private to the repository and retained for 3
  days. Reports are not published to Pages and no scheduled/nightly job runs
  the live benchmark.

## Local run

```sh
PERF_BASE_URL=https://thankful-desert-0815f2403.6.azurestaticapps.net \
PERF_RUN_ID=baseline-dev \
PERF_DEPLOYMENT_REVISION=<confirmed-7-40-char-sha> \
PERF_REPETITIONS=3 \
PERF_IDLE_WAIT_MS=60000 \
pnpm exec nx run web-perf:perf
```

- `PERF_BASE_URL` is required and must be an explicit HTTPS origin root.
- Optional authenticated run (state file must live outside this repository):

```sh
PERF_BASE_URL=https://<dev-host> \
PERF_AUTH_STORAGE_STATE=/secure/path/playwright-state.json \
PERF_RUN_ID=auth-dev \
pnpm exec nx run web-perf:perf
```

- Reports are written under `dist/performance/<run-id>/`: `report.json`
  (machine-readable), `summary.md` (concise summary), `index.html`
  (self-contained HTML) and `playwright-report/` (Playwright HTML report).
  Per-sample sanitized JSON lives under `samples/` during the run and is
  collected into `report.json`; raw auth state is never copied.
- Run the unit/fixture checks offline with `pnpm exec nx run web-perf:test` or
  `pnpm exec nx run web-perf:test:coverage`. They never call the live app and
  are part of normal affected validation.

## Cohorts, journeys and metrics

The same browser (Chromium, 1280×800), location, network and dataset must be
used for comparable before/after runs. Record any deviation.

Journeys:

- `public-landing` — guest `/` load (default/safe public path).
- `authenticated-dashboard` — direct `/dashboard` load when auth state is
  supplied.
- `authenticated-navigation` — authenticated `/` shell then SPA navigation to
  Dashboard when auth state is supplied.

Cohorts:

- `cold` — fresh browser context per repetition, empty cache.
- `warm` — one context prewarmed once, then repeated measured navigations.
- `idle-first` — wait `PERF_IDLE_WAIT_MS` with no requests before the first
  navigation. This is **not** treated as a verified cold worker start unless
  matched telemetry includes cold-start/restart indicators; the report records
  `verifiedColdWorker: null` when unknown.

Captured metrics:

- Navigation TTFB (document journeys), FCP, LCP, CLS, shell-visible,
  content-ready and data-ready timings; load event and resource cache hits.
- Per-request sanitized path, method, resource type, status, duration/wait/
  receive timing, response bytes, cache-control, service-worker flag and
  validated W3C trace ID (no headers or bodies).
- Request count, transfer bytes, distinct remote origins, HTTP/console/page
  errors as sanitized categories.
- Optional telemetry export summary correlated by W3C trace ID and deployment
  revision: per-role duration/failures, Cosmos call count, request charge (RU),
  throttling, failures and explicit cold-start spans.

## Optional Azure telemetry export

The harness does not query Azure directly and creates no credentials or new
monitoring resources. When existing Application Insights/Log Analytics access
is available, export sanitized spans to a JSON file outside the repository (or
supply only its local path) and set `PERF_TELEMETRY_FILE`. Example input:

```json
{
  "source": "application-insights",
  "deploymentRevision": "abcdef1234567",
  "spans": [
    {
      "traceId": "0123456789abcdef0123456789abcdef",
      "role": "memorywell-bff",
      "name": "GET /api/session",
      "durationMs": 120,
      "success": true,
      "statusCode": "200",
      "coldStart": true
    },
    {
      "traceId": "0123456789abcdef0123456789abcdef",
      "role": "memorywell-bff",
      "type": "Azure Cosmos DB",
      "name": "Cosmos read",
      "durationMs": 40,
      "success": true,
      "requestCharge": 2.5,
      "throttled": false
    }
  ]
}
```

Only whitelisted fields are read. Unknown/sensitive keys (tokens, prompts,
content, aliases, emails, cookies) are ignored; reports include only aggregate
role/Cosmos/cold-start/deployment summaries. If telemetry is unavailable or the
file is missing/invalid, the report explicitly records `unavailable` and leaves
cold-worker/RU conclusions unverified rather than inventing results.

Existing read-only KQL approaches can query Application Insights
`requests`/`dependencies`/`traces` by `operation_Id` (W3C trace ID from the
browser `traceparent` header) around the run window, then project only the
fields above. Keep raw exports outside the repository and out of artifacts.

## Reported budgets

Suggested budgets are evaluated on p95 values in the report and remain
explicit when unmet or unavailable:

| Budget                       | Metric                                                | Initial target |
| ---------------------------- | ----------------------------------------------------- | -------------- |
| `initial-visible-content`    | Public landing FCP (cold + warm samples)              | < 1500 ms      |
| `landing-lcp`                | Public landing LCP (cold + warm samples)              | < 2500 ms      |
| `warm-api-p95`               | Warm cohort `/api/**` request duration                | < 500 ms       |
| `warm-dashboard-data-ready`  | Warm authenticated dashboard document-load data-ready | < 2000 ms      |
| `warm-navigation-data-ready` | Warm authenticated SPA-navigation data-ready          | < 2000 ms      |

Cold/idle-first data is reported separately. Percentiles are descriptive and
flagged when `n < 5`; do not treat small-sample p95 as a stable regression
gate. The offline unit tests cover report/config/parser fixtures only; they do
not introduce timing-sensitive CI gates.

## Manual workflow

`.github/workflows/performance-benchmark.yml` is manual-only
(`workflow_dispatch`). Inputs are the HTTPS `base_url`, optional confirmed
`deployment_revision`, bounded `repetitions`, `idle_wait_seconds`, and explicit
`use_authenticated` opt-in. Public runs need no secrets. Authenticated runs
require the owner-provided `PERF_AUTH_STORAGE_STATE_JSON` secret; the state is
written only to `$RUNNER_TEMP`, removed in an `always()` step, and never
uploaded. The workflow uploads only the three report files with 3-day
retention; it does not publish Pages or grant deployment permissions.

## Baseline / after report template

Record only observed values and identify unavailable fields explicitly.

| Field                                                         | Baseline | After |
| ------------------------------------------------------------- | -------- | ----- |
| Run ID / date / location                                      |          |       |
| Base origin / deployment revision / region                    |          |       |
| Browser, viewport, network, dataset                           |          |       |
| Repetitions / idle wait                                       |          |       |
| Public cold/warm TTFF/FCP/LCP/CLS                             |          |       |
| Public shell/content/data-ready                               |          |       |
| Authenticated dashboard cold/warm data-ready                  |          |       |
| Warm API p50/p95, request count, bytes, cache hits            |          |       |
| BFF/Cosmos telemetry matched spans, Cosmos calls/RU/throttled |          |       |
| Cold-start evidence and limitations                           |          |       |
| Budget results                                                |          |       |

Measured results are tied to exact run reports; source review estimates,
unverified live telemetry and unexecuted authenticated runs must be labeled as
such. See [`performance/baseline-2026-12-29-public.md`](performance/baseline-2026-12-29-public.md)
and the #522 issue for the current baseline/after evidence record and cost
guardrails (`#237`/`#239`).

## Lighthouse mobile validation (2026-12-29)

See [`performance/lighthouse-2026-12-29-mobile.md`](performance/lighthouse-2026-12-29-mobile.md)
for the three-run mobile Lighthouse baseline/after evidence on the local
production shell build (Lighthouse 13.6.0, Chrome 159, simulated mobile
throttling). Median performance moved from 93 (runs 93/93/94) to 96 (runs
96/96/96), total transfer from 490.4 KiB to 347.3 KiB, requests from 189 to 61
(99 to 35 non-blob), unused-JS estimate from 538 KiB to 376 KiB, render-blocking
from 450–1,280 ms to none, CLS from 0.09 deployed/0 locally-baseline to 0.0011,
and SEO from 82 to 100. Roboto is self-hosted via Fontsource: one Latin
variable WOFF2 (46,816 bytes transfer; static 400/500/700 would be 71,280
bytes) is content-hashed/immutable and there are zero external font requests. The report also records the authenticated Playwright
benchmark and read-only owner/startup validation against the currently deployed
dev revision; deployed after-validation and live cache/robots checks remain
pending owner-approved deployment.

## Python BFF cold-start profiling and lazy assembly (PR5)

Local component profiling was run in the repository `backends` Python 3.11
virtual environment on a Linux host, using fresh subprocesses for external
timings and Python `-X importtime` for import breakdown. These are local
measurements, not deployed Azure Flex cold-start measurements; host startup,
region latency, managed-identity token priming, Cosmos connection setup and
telemetry export remain unverified until an owner-approved dev deployment and
telemetry capture.

Before lazy assembly (commit `2d9f7c3`):

- `import function_app` took ~0.68 s in-process (998 loaded modules; ~0.82 s
  external subprocess median). `memorywell_bff.application` import was ~0.60 s
  (894 modules), including `memorywell_core.agents` ~416 ms,
  `memorywell_core.events` ~232 ms, persistence/`psycopg` ~164 ms and
  media/`azure.storage.blob`/PIL ~77 ms.
- The module exported an eagerly assembled `application` whose optional AI,
  event, media and invite services were all imported before the first request.

After lazy assembly (this phase):

- `import function_app` took ~0.16 s in-process (302 loaded modules; ~0.20–0.21 s
  external subprocess median). `memorywell_bff.application` import was ~0.10 s
  (175 modules; ~0.13 s external).
- `create_bff_application({"BFF_USE_IN_MEMORY_STORE": "1"})` after import took
  ~0.36 s in-process (~0.44 s external, including Python/Functions module
  imports) and still did not load `memorywell_core.agents`,
  `memorywell_core.events`, `memorywell_core.media`,
  `memorywell_core.persistence.processing/postgres`, `psycopg`, PIL,
  `azure.storage.blob` or `azure.eventgrid`.
- BFF `function_app.py` resolves handlers lazily on the first request; the
  session/dashboard CRUD, authorization, ownership and review/session services
  are assembled eagerly, while AI, event publishing, media storage/upload and
  invite-claim services are thread-safe process-lifetime lazy proxies
  (`LazyBffService`) initialized once on first use. Injecting fake/test
  services still resolves to the injected objects, and `Core` persistence
  exports are lazily loaded without changing BFF/Workers behavior.
- Regression tests (`backends/bff/tests/test_bff_cold_start.py`,
  `backends/core/tests/test_persistence_lazy_exports.py`) verify the light
  import path, no optional heavy module imports on session startup, lazy
  handler resolution and patch preservation, single lazy initialization,
  injected service reuse, worker entry import parity and lazy persistence
  exports. No dependency, requirements, hosting, Flex size, always-ready count
  or region change was made; scale-to-zero and near-R0 guardrails remain
  unchanged.

### After-deployment comparison and remaining evidence

An after report against deployed dev is **blocked pending owner approval to
deploy**. Once approved, run the same public/authenticated commands from the
baseline section with the same browser, location, network, repetitions and
idle wait, pass the confirmed deployment revision via
`PERF_DEPLOYMENT_REVISION`, and attach an optional sanitized telemetry export
via `PERF_TELEMETRY_FILE`. Compare the JSON/Markdown/HTML reports using the
template above and record actual measured deltas, Cosmos calls/RU/throttling
and exact deployment SHAs. Do not present local import timings or source
hypotheses as deployed latency or savings. Region and Flex-size changes are
not recommended from local profiling; any change requires live telemetry
evidence (including confirmed region and cold-start spans) and separate owner
approval. Current hosts keep FC1, 2048 MB and zero always-ready instances.
