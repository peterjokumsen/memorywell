using Azure.Monitor.OpenTelemetry.AspNetCore;
using MemoryWell.Api.Endpoints;
using MemoryWell.Api.Services;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Services;
using MemoryWell.Core.Security;
using OpenTelemetry.Exporter;
using OpenTelemetry.Metrics;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddOpenApi();
var corsSettings = CorsPolicySettings.FromConfiguration(builder.Configuration, builder.Environment.IsDevelopment());
builder.Services.AddCors(options =>
    options.AddDefaultPolicy(policy =>
        policy.SetIsOriginAllowed(corsSettings.IsAllowed)
            .AllowCredentials()
            .AllowAnyMethod()
            .AllowAnyHeader()));
builder.Services.AddHttpClient("azure-openai", client => client.Timeout = TimeSpan.FromSeconds(30));
builder.Services.AddHttpClient("services", client => client.Timeout = TimeSpan.FromSeconds(30));
builder.Services.AddHttpClient("functions", client => client.Timeout = TimeSpan.FromSeconds(30));
builder.Services.AddMemoryWellCore(builder.Configuration);
builder.Services.AddSingleton<IUpstreamProxy, UpstreamProxy>();
var serviceName = TelemetryConventions.ServiceName(
    "memorywell-api",
    Environment.GetEnvironmentVariable("OTEL_SERVICE_NAME"));
var serviceVersion = TelemetryConventions.ServiceVersion(typeof(Program).Assembly);
var environment = TelemetryConventions.EnvironmentName(
    Environment.GetEnvironmentVariable("DEPLOYMENT_ENVIRONMENT"),
    Environment.GetEnvironmentVariable("ASPNETCORE_ENVIRONMENT"));
var samplingRatio = TelemetryConventions.SamplingRatio(
    Environment.GetEnvironmentVariable("OTEL_TRACES_SAMPLER_ARG"));
var telemetry = builder.Services.AddOpenTelemetry()
    .ConfigureResource(resource =>
        resource
            .AddService(serviceName, serviceVersion: serviceVersion)
            .AddAttributes(TelemetryConventions.ResourceAttributes(serviceName, serviceVersion, environment)))
    .WithTracing(tracing => tracing
        .SetSampler(new ParentBasedSampler(new TraceIdRatioBasedSampler(samplingRatio)))
        .AddAspNetCoreInstrumentation()
        .AddHttpClientInstrumentation())
    .WithMetrics(metrics => metrics
        .AddAspNetCoreInstrumentation()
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
    telemetry.WithTracing(tracing =>
            tracing.AddOtlpExporter(options =>
            {
                options.Endpoint = otlpEndpoint;
                options.Protocol = OtlpExportProtocol.HttpProtobuf;
            }))
        .WithMetrics(metrics =>
            metrics.AddOtlpExporter(options =>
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

var app = builder.Build();

app.UseCors();
app.UseMiddleware<PrincipalAuthenticationMiddleware>();
app.MapOpenApi("/openapi.json");
AgentEndpoints.Map(app);
MemoryEndpoints.Map(app);
ProxyEndpoints.Map(app);

await app.RunAsync();

public partial class Program
{
    protected Program() { }
}
