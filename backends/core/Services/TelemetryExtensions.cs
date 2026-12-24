using System.Reflection;
using Azure.Monitor.OpenTelemetry.AspNetCore;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using OpenTelemetry;
using OpenTelemetry.Exporter;
using OpenTelemetry.Metrics;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;

namespace MemoryWell.Core.Services;

public static class TelemetryExtensions
{
    public static IServiceCollection AddMemoryWellTelemetry(
        this IServiceCollection services,
        IConfiguration configuration,
        string fallbackServiceName,
        Assembly? serviceAssembly = null,
        bool addAspNetCoreInstrumentation = false,
        bool addFunctionsInstrumentation = false,
        Action<IOpenTelemetryBuilder>? configure = null
    )
    {
        var serviceName = TelemetryConventions.ServiceName(
            fallbackServiceName,
            Setting(configuration, "OTEL_SERVICE_NAME")
        );
        var serviceVersion = TelemetryConventions.ServiceVersion(serviceAssembly);
        var environment = TelemetryConventions.EnvironmentName(
            Setting(configuration, "DEPLOYMENT_ENVIRONMENT"),
            Setting(configuration, "ASPNETCORE_ENVIRONMENT"),
            Setting(configuration, "AZURE_FUNCTIONS_ENVIRONMENT")
        );
        var samplingRatio = TelemetryConventions.SamplingRatio(
            Setting(configuration, "OTEL_TRACES_SAMPLER_ARG")
        );

        var telemetry = services.AddOpenTelemetry();
        configure?.Invoke(telemetry);
        telemetry
            .ConfigureResource(resource =>
                resource
                    .AddService(serviceName, serviceVersion: serviceVersion)
                    .AddAttributes(
                        TelemetryConventions.ResourceAttributes(
                            serviceName,
                            serviceVersion,
                            environment
                        )
                    )
            )
            .WithTracing(tracing =>
            {
                tracing
                    .SetSampler(new ParentBasedSampler(new TraceIdRatioBasedSampler(samplingRatio)))
                    .AddHttpClientInstrumentation();
                if (addAspNetCoreInstrumentation)
                    tracing.AddAspNetCoreInstrumentation();
                if (addFunctionsInstrumentation)
                    tracing.AddSource("Microsoft.Azure.Functions.Worker");
            })
            .WithMetrics(metrics =>
            {
                metrics.AddHttpClientInstrumentation();
                if (addAspNetCoreInstrumentation)
                    metrics.AddAspNetCoreInstrumentation();
                if (addFunctionsInstrumentation)
                    metrics.AddMeter("Microsoft.Azure.Functions.Worker");
            });

        var appInsightsConnectionString = Setting(
            configuration,
            "APPLICATIONINSIGHTS_CONNECTION_STRING"
        );
        var otlpEndpointRaw = Setting(configuration, "OTEL_EXPORTER_OTLP_ENDPOINT");
        if (!string.IsNullOrWhiteSpace(appInsightsConnectionString))
        {
            telemetry.UseAzureMonitor(options =>
                options.ConnectionString = appInsightsConnectionString
            );
        }
        else if (Uri.TryCreate(otlpEndpointRaw, UriKind.Absolute, out var otlpEndpoint))
        {
            telemetry
                .WithTracing(tracing =>
                    tracing.AddOtlpExporter(options =>
                    {
                        options.Endpoint = otlpEndpoint;
                        options.Protocol = OtlpExportProtocol.HttpProtobuf;
                    })
                )
                .WithMetrics(metrics =>
                    metrics.AddOtlpExporter(options =>
                    {
                        options.Endpoint = otlpEndpoint;
                        options.Protocol = OtlpExportProtocol.HttpProtobuf;
                    })
                );
        }
        else if (Setting(configuration, "OTEL_CONSOLE_EXPORT") is "1" or "true" or "yes")
        {
            telemetry
                .WithTracing(tracing => tracing.AddConsoleExporter())
                .WithMetrics(metrics => metrics.AddConsoleExporter());
        }

        return services;
    }

    private static string? Setting(IConfiguration configuration, string key) =>
        configuration[key] ?? Environment.GetEnvironmentVariable(key);
}
