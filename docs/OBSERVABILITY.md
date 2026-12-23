# Observability

## Backend instrumentation

`backends/api`, `bffs/web-bff`, and `backends/functions` all use OpenTelemetry
with Azure Monitor export when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set,
OTLP (`OTEL_EXPORTER_OTLP_ENDPOINT`) when configured, or console export when
`OTEL_CONSOLE_EXPORT=1|true|yes` for local debugging.

| Service                          | `service.name`                                      | Traces / metrics / logs                                                                     | Notes                                                                                                                                                                                            |
| -------------------------------- | --------------------------------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| API (`backends/api`)             | `memorywell-api` (env override `OTEL_SERVICE_NAME`) | ASP.NET Core/HTTP client traces + metrics; structured `ILogger` logs via Azure Monitor/OTLP | `Program.cs` uses shared `TelemetryConventions`, `ParentBasedSampler(TraceIdRatioBasedSampler)`, resource attributes `service.namespace=memorywell`, `service.version`, `deployment.environment` |
| BFF (`bffs/web-bff`)             | `memorywell-bff`                                    | Functions Worker defaults + HTTP client traces/metrics; structured logs                     | Same resource/sampling conventions; no duplicate legacy Application Insights registration                                                                                                        |
| Functions (`backends/functions`) | `memorywell-functions`                              | Functions Worker defaults + HTTP client traces/metrics; structured logs                     | Same resource/sampling conventions; timer/Storage Queue/Cosmos/Event Grid work correlated                                                                                                        |

Environment settings from Bicep app settings: `DEPLOYMENT_ENVIRONMENT`,
`OTEL_SERVICE_NAME`, `OTEL_TRACES_SAMPLER_ARG` (`1.0` dev, `0.25` non-dev),
`Logging__LogLevel__Default` (`Information` dev, `Warning` non-dev), and
`Logging__LogLevel__MemoryWell=Information`. Keep warning/error signals visible;
sampling is head-based and all error/authorization/DLQ alerts remain active even
when trace volume is sampled.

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
  (`web-dashboard`, `web-timeline`, `web-capture`, `web-chat`, `web-review`,
  `web-admin`, `web-admin-invite-claim`) call it once at bootstrap, recording
  `app.loaded` and sanitized browser error/unhandled-rejection events. Events
  queue on `window.__MEMWELL_TELEMETRY__` (bounded) or send to
  `window.__MEMWELL_TELEMETRY_ENDPOINT__` via `sendBeacon` when configured.
  Legacy `apps/web`/`apps/web-angular` are untouched.
- Events never include request/response bodies, prompts, memory text, aliases,
  tokens or user details; sensitive attribute keys are dropped client-side.

## Workbook and alerts

`infra/modules/workbook.bicep` loads `infra/modules/workbook.json` with KQL
panels (wired in `infra/foundation.bicep`):

1. Guardian flag rate (`memory.flagged` / POST `/memories`).
2. Request failures and p95 latency by role/name.
3. Dependency failures (HTTP/Cosmos/Storage Queue/Event Grid dependencies).
4. Function/background errors (`traces` severity >= 3).
5. Poison-queue/Event Grid DLQ signals (`QueueMessageCount` poison queues and Event Grid dead-letter/delivery-failure metrics).
6. Failed memory saves and authorization failures (401/403).

`infra/eventgrid.bicep` wires `infra/modules/dlqalert.bicep` for two distinct
signals: `dlq-<base>-<env>` alerts on poison queue depth (`QueueMessageCount`
filtered to `<queue>-poison`, > 0, 5-minute max window) and
`eventgrid-dlq-<base>-<env>` alerts on Event Grid dead-letter/delivery-failure
metrics (> 0, 5-minute window). Both are severity 2 unless an optional
action-group id/notification destination is configured by the owner. Actual
notification recipients and live alert firing require owner approval and
validation; no action group is required for Bicep deployment.

## Automated validation

```bash
./tools/shims/validate telemetry   # config + recent ingestion probes
./tools/shims/validate resources   # resource health + the telemetry probes above
```

`RunTelemetry` performs read-only probes and unit-tested behavior:

- Application Insights `ai-<base>-<env>` exists and has a connection string;
  otherwise skipped clearly when not provisioned.
- Function/BFF app settings and API Container App env include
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
- Raw payload logging was removed from the transcription and Event Grid/queue
  consumer paths; logs carry event IDs, memory IDs and counts rather than
  memory content, prompts, aliases, tokens or validation codes. The durable
  consumer ledger stores IDs/metadata/business keys/error type only under a
  30-day TTL, never message bodies. Generated image/build layers exclude `.env*`, tests and
  secrets.
- Telemetry volume/cost assumptions (verify current Azure Monitor/Log Analytics
  regional pricing; no live baseline is claimed here):

| Stage                       | Assumptions                                                                                                                             | Expected direction                                                                           |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Baseline (pre-optimization) | Default worker/Application Insights telemetry, no explicit sampling, 30-day dev retention, 1 GB/day cap ceiling                         | Higher sampled log/trace volume; duplicate trace paths possible                              |
| Optimized                   | Head sampling 1.0 dev / 0.25 non-dev; Warning default logs non-dev, Information for MemoryWell only; retention 30/90 days; cap 1 GB/day | Lower non-dev telemetry volume/cost; dev keeps full traces for diagnosis; cap protects spend |

- Signals preserved under sampling/cap exhaustion: failed memory saves and
  authorization failures (`requests` where `success == false` or 401/403),
  background/Function errors and poison/DLQ (`DeadletteredMessages` alert plus
  DLQ depth workbook panel), restore/backup verification
  (`memwell backup verify`/runbook evidence), and DLQ/event routes. Critical
  alerts are never disabled to save cost; investigate cap exhaustion rather
  than dropping safeguards.
- Operational queries:

```kql
// Failed memory saves / authorization failures
requests | where success == false and (url has "/memories" or resultCode in ("401","403"))
| summarize Failures=count() by bin(timestamp, 5m), cloud_RoleName, resultCode, name

// Background job / Event Grid / Storage Queue errors
traces | where severityLevel >= 3 | summarize Errors=count() by bin(timestamp, 5m), cloud_RoleName, message

// Poison-queue depth and Event Grid delivery/dead-letter signals
AzureMetrics | where MetricName in ("QueueMessageCount", "DeadLetteredEventCount", "DeliveryFailureCount")
| where ResourceId has "-poison" or ResourceId has "evg-" or true
| summarize max(Maximum) by ResourceId, MetricName, bin(TimeGenerated, 5m)
```

Compare before/after ingestion GB, retention and cost via `memwell cost` and
Log Analytics usage metrics (#239) once deployed; document tradeoffs in
`HOSTING.md`.

## References

- Resource definitions: `infra/foundation.bicep`, `infra/modules/monitor.bicep`,
  `infra/modules/appinsights.bicep`, `infra/modules/workbook.bicep`,
  `infra/modules/dlqalert.bicep`
- Event and dead-letter behavior: [`EVENTS.md`](EVENTS.md)
- Logging conventions: `tools/memwell-cli/internal/log/` and
  `./tools/shims/memwell check logging`
- Hosting/cost context: [`HOSTING.md`](HOSTING.md)
