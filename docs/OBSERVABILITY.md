# Observability

## Backend instrumentation

The single `backends/bff` HTTP API uses OpenTelemetry with Azure Monitor export
when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, OTLP
(`OTEL_EXPORTER_OTLP_ENDPOINT`) when configured, or console export when
`OTEL_CONSOLE_EXPORT=1|true|yes` for local debugging. `backends/workers` and
its background Function telemetry were retired by [ADR 0008](adr/0008-byoai-cutover.md).

| Service              | `service.name`   | Traces / metrics / logs                                                 | Notes                                                                 |
| -------------------- | ---------------- | ----------------------------------------------------------------------- | --------------------------------------------------------------------- |
| BFF (`backends/bff`) | `memorywell-bff` | Functions Worker defaults + HTTP client traces/metrics; structured logs | Resource/sampling conventions; no duplicate legacy App Insights setup |

Environment settings from Bicep app settings: `DEPLOYMENT_ENVIRONMENT`,
`OTEL_SERVICE_NAME`, `OTEL_TRACES_SAMPLER_ARG` (`1.0` dev, `0.25` non-dev),
`Logging__LogLevel__Default` (`Information` dev, `Warning` non-dev), and
`Logging__LogLevel__MemoryWell=Information`. Keep warning/error signals visible;
sampling is head-based and authorization/failed-write signals remain visible in
logs/metrics even when trace volume is sampled.

The foundation template provisions the Log Analytics workspace and Application
Insights component (`ai-<base>-<env>`). Log Analytics retention is 30 days for
dev and 90 days for non-dev, with a configurable daily ingestion cap
(`dailyIngestionCapGb`, default 1 GB/day). The cap is a ceiling, not a target.

## Browser telemetry and trace propagation

- `@memorywell/ts-lib-api-client` adds a W3C `traceparent` header (creating a
  valid sampled traceparent when absent) to every `apiFetch` request and emits
  sanitized `http.client`/`http.client.error` events (method, sanitized path,
  status, duration; UUID/long-id path segments replaced with `:id`).
- `@memorywell/web-lib-auth` exports `initBrowserTelemetry(serviceName)` and
  `BrowserTelemetryService`. `web-shell` and the seven active remotes
  (`web-dashboard`, `web-timeline`, `web-capture`, `web-integrations`,
  `web-review`, `web-admin`, `web-admin-invite-claim`) call it once at
  bootstrap, recording `app.loaded` and sanitized browser error/unhandled
  rejection events. Events queue on `window.__MEMWELL_TELEMETRY__` (bounded) or
  send to `window.__MEMWELL_TELEMETRY_ENDPOINT__` via `sendBeacon` when
  configured. Legacy `apps/web`/`apps/web-angular` are untouched.
- Events never include request/response bodies, prompts, memory text, aliases,
  tokens or user details; sensitive attribute keys are dropped client-side.

## Workbook and alerts

`infra/modules/workbook.bicep` loads `infra/modules/workbook.json` with KQL
panels (wired in `infra/foundation.bicep`):

1. Request failures and p95 latency by role/name.
2. Dependency failures (HTTP/Cosmos/Storage dependencies).
3. API and function errors (`traces` severity >= 3).
4. Failed memory saves and authorization failures (401/403).

Event Grid/DLQ/queue alerts and the legacy `dlq-<base>-<env>` /
`eventgrid-dlq-<base>-<env>` signals were removed with the messaging topology.
Operational alerting now relies on the monitoring/Budget resources plus the
read-only probes; any owner-requested action group remains an explicit
owner-approved addition.

## Automated validation

```bash
./tools/shims/validate telemetry   # config + recent ingestion probes
./tools/shims/validate resources   # resource health + the telemetry probes above
```

`RunTelemetry` performs read-only probes and unit-tested behavior:

- Application Insights `ai-<base>-<env>` exists and has a connection string;
  otherwise skipped clearly when not provisioned.
- The BFF app settings include
  `APPLICATIONINSIGHTS_CONNECTION_STRING`, `OTEL_SERVICE_NAME` (expected
  service name), `OTEL_TRACES_SAMPLER_ARG` and `Logging__LogLevel__Default`;
  missing settings/service mismatch fail; absent apps skip.
- Log Analytics workspace `log-<base>-<env>` recent ingestion query
  (`AppTraces/AppRequests/AppDependencies/AppExceptions/AppMetrics` over 24h)
  reports success with row count, fails on query/parse/zero rows, and skips when
  the workspace is absent.

`./tools/shims/memwell check logging` still validates CLI logging, not app
telemetry.

## Privacy and cost safeguards

- `TelemetrySafeguards` drops sensitive keys (`prompt`, `token`, `secret`,
  `password`, `content`, `body`, `text`, `alias`, `email`, `phone`, `author`,
  `question`, `query`, `transcript`, `audio`, cookies) and redacts values; unit
  tests cover conventions and filtering.
- Contributor API/MCP audit records store IDs, actor/integration, operation,
  outcome and request ID only; bearer tokens, headers, memory content and
  transcript content are never logged or stored in audit records.
- Telemetry volume/cost assumptions (verify current Azure Monitor/Log Analytics
  regional pricing; no live baseline is claimed here):

| Stage                       | Assumptions                                                                                                                                         | Expected direction                                                                           |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Baseline (pre-optimization) | Worker+BFF Application Insights telemetry, no explicit sampling, 30-day dev retention, 1 GB/day cap ceiling                                         | Higher sampled log/trace volume; duplicate trace paths possible                              |
| Optimized                   | Single BFF; head sampling 1.0 dev / 0.25 non-dev; Warning default logs non-dev, Information for MemoryWell only; retention 30/90 days; cap 1 GB/day | Lower non-dev telemetry volume/cost; dev keeps full traces for diagnosis; cap protects spend |

- Signals preserved under sampling/cap exhaustion: failed memory saves and
  authorization failures (`requests` where `success == false` or 401/403),
  API/function errors and backup verification (`memwell backup verify`/runbook
  evidence). Critical safeguards are never disabled to save cost; investigate
  cap exhaustion rather than dropping safeguards. Retired live queues/Event Grid
  resources may still emit cost metrics until owner-approved cleanup; they are
  not part of the target application path.
- Operational queries:

```kql
// Failed memory saves / authorization failures
requests | where success == false and (url has "/memories" or resultCode in ("401","403"))
| summarize Failures=count() by bin(timestamp, 5m), cloud_RoleName, resultCode, name

// API and function errors
traces | where severityLevel >= 3 | summarize Errors=count() by bin(timestamp, 5m), cloud_RoleName, message

// Contributor API / MCP failures by operation
requests | where url has "/api/v1" or url has "/api/mcp"
| summarize Requests=count(), Failures=countif(success == false) by bin(timestamp, 5m), name, resultCode
```

Compare before/after ingestion GB, retention and cost via `memwell cost` and
Log Analytics usage metrics (#239) once deployed; document tradeoffs in
`HOSTING.md`.

## References

- Resource definitions: `infra/foundation.bicep`, `infra/modules/monitor.bicep`,
  `infra/modules/appinsights.bicep`, `infra/modules/workbook.bicep`
- Retired messaging inventory/cleanup: [`INFRASTRUCTURE_RETIREMENT.md`](INFRASTRUCTURE_RETIREMENT.md)
- Logging conventions: `tools/memwell-cli/internal/log/` and
  `./tools/shims/memwell check logging`
- Hosting/cost context: [`HOSTING.md`](HOSTING.md)
