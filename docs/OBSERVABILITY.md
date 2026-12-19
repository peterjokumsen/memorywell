# Observability

## Current instrumentation

- `backends/api/Program.cs` instruments the ASP.NET Core API with OpenTelemetry.
  It exports through Azure Monitor when
  `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, through OTLP when configured,
  and can emit console spans when explicitly enabled.
- `backends/functions/Program.cs` configures Azure Monitor for the isolated
  Functions worker when an Application Insights connection string is available.
- The active foundation template provisions a Log Analytics workspace and
  Application Insights resource. Other workbook and alert modules exist in
  `infra/modules/`; verify their wiring in the selected deployment template
  before assuming those resources are deployed.
- `./tools/shims/memwell check logging` validates the shared logging backends and
  command-log behavior; it is not an application telemetry test.

## References

- Resource definitions: `infra/foundation.bicep`,
  `infra/modules/monitor.bicep`, and `infra/modules/appinsights.bicep`
- Event and dead-letter behavior: [`EVENTS.md`](EVENTS.md)
- Logging conventions: `tools/memwell-cli/internal/log/` and
  `./tools/shims/memwell check logging` (self-check)

Use the active phase brief for observability work that is still planned.
