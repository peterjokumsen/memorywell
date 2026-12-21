using Azure.Monitor.OpenTelemetry.AspNetCore;
using MemoryWell.Core.Services;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.OpenTelemetry;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using OpenTelemetry.Exporter;
using OpenTelemetry.Metrics;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;

var host = new HostBuilder()
    .ConfigureFunctionsWorkerDefaults()
    .ConfigureAppConfiguration((_, configuration) => configuration.AddEnvironmentVariables())
    .ConfigureServices((context, services) =>
    {
        var serviceName = TelemetryConventions.ServiceName(
            "memorywell-functions",
            Environment.GetEnvironmentVariable("OTEL_SERVICE_NAME"));
        var serviceVersion = TelemetryConventions.ServiceVersion(typeof(Program).Assembly);
        var environment = TelemetryConventions.EnvironmentName(
            Environment.GetEnvironmentVariable("DEPLOYMENT_ENVIRONMENT"),
            Environment.GetEnvironmentVariable("AZURE_FUNCTIONS_ENVIRONMENT"));
        var samplingRatio = TelemetryConventions.SamplingRatio(
            Environment.GetEnvironmentVariable("OTEL_TRACES_SAMPLER_ARG"));
        var telemetry = services.AddOpenTelemetry();
        telemetry.ConfigureResource(resource =>
            resource
                .AddService(serviceName, serviceVersion: serviceVersion)
                .AddAttributes(TelemetryConventions.ResourceAttributes(serviceName, serviceVersion, environment)));
        telemetry.UseFunctionsWorkerDefaults();
        telemetry.WithTracing(tracing => tracing
            .SetSampler(new ParentBasedSampler(new TraceIdRatioBasedSampler(samplingRatio)))
            .AddSource("Microsoft.Azure.Functions.Worker")
            .AddHttpClientInstrumentation());
        telemetry.WithMetrics(metrics => metrics
            .AddMeter("Microsoft.Azure.Functions.Worker")
            .AddHttpClientInstrumentation());

        var appInsightsConnectionString =
            Environment.GetEnvironmentVariable("APPLICATIONINSIGHTS_CONNECTION_STRING");
        if (!string.IsNullOrWhiteSpace(appInsightsConnectionString))
        {
            telemetry.UseAzureMonitor(options => options.ConnectionString = appInsightsConnectionString);
        }
        else if (Uri.TryCreate(
                     Environment.GetEnvironmentVariable("OTEL_EXPORTER_OTLP_ENDPOINT"),
                     UriKind.Absolute,
                     out var otlpEndpoint))
        {
            telemetry.WithTracing(tracing => tracing.AddOtlpExporter(options =>
                    {
                        options.Endpoint = otlpEndpoint;
                        options.Protocol = OtlpExportProtocol.HttpProtobuf;
                    }))
                .WithMetrics(metrics => metrics.AddOtlpExporter(options =>
                {
                    options.Endpoint = otlpEndpoint;
                    options.Protocol = OtlpExportProtocol.HttpProtobuf;
                }));
        }
        else if (Environment.GetEnvironmentVariable("OTEL_CONSOLE_EXPORT") is "1" or "true" or "yes")
        {
            telemetry.WithTracing(tracing => tracing.AddConsoleExporter())
                .WithMetrics(metrics => metrics.AddConsoleExporter());
        }

        services.AddMemoryWellCore(context.Configuration);
    })
    .Build();

await host.RunAsync();
