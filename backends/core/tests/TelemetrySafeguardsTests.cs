using MemoryWell.Core.Services;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Primitives;
using OpenTelemetry.Metrics;
using OpenTelemetry.Trace;

namespace MemoryWell.Core.Tests;

public sealed class TelemetrySafeguardsTests
{
    private sealed class StubConfiguration(Dictionary<string, string?> values) : IConfiguration
    {
        public string? this[string key]
        {
            get => values.GetValueOrDefault(key);
            set => values[key] = value;
        }

        public IEnumerable<IConfigurationSection> GetChildren() => [];

        public IChangeToken GetReloadToken() => new CancellationChangeToken(CancellationToken.None);

        public IConfigurationSection GetSection(string key) => throw new NotSupportedException();
    }

    [Theory]
    [InlineData("InstrumentationKey=test", null, null, true, true)]
    [InlineData(null, "https://otlp.example.com", null, false, false)]
    [InlineData(null, null, "1", false, true)]
    [InlineData(null, null, null, false, false)]
    public void TelemetryExtensionConfiguresExportModes(
        string? connectionString,
        string? otlpEndpoint,
        string? consoleExport,
        bool addAspNetCore,
        bool addFunctions
    )
    {
        var configuration = new StubConfiguration(
            new Dictionary<string, string?>
            {
                ["APPLICATIONINSIGHTS_CONNECTION_STRING"] = connectionString,
                ["OTEL_EXPORTER_OTLP_ENDPOINT"] = otlpEndpoint,
                ["OTEL_CONSOLE_EXPORT"] = consoleExport,
                ["OTEL_SERVICE_NAME"] = "telemetry-test",
                ["DEPLOYMENT_ENVIRONMENT"] = "test",
                ["OTEL_TRACES_SAMPLER_ARG"] = "0.5",
            }
        );
        var services = new ServiceCollection();
        services.AddMemoryWellTelemetry(
            configuration,
            "fallback-service",
            typeof(TelemetryExtensions).Assembly,
            addAspNetCoreInstrumentation: addAspNetCore,
            addFunctionsInstrumentation: addFunctions,
            configure: _ => { }
        );
        using var provider = services.BuildServiceProvider();
        Assert.NotNull(provider.GetService<TracerProvider>());
        Assert.NotNull(provider.GetService<MeterProvider>());
    }

    [Fact]
    public void ConventionsProvideConsistentResourceAttributes()
    {
        Assert.Equal(
            "memorywell-functions",
            TelemetryConventions.ServiceName("memorywell-functions", null)
        );
        Assert.Equal(
            "custom-service",
            TelemetryConventions.ServiceName("memorywell-functions", " custom-service ")
        );
        Assert.Equal("prod", TelemetryConventions.EnvironmentName(null, "prod"));
        Assert.Equal("unknown", TelemetryConventions.EnvironmentName());
        Assert.Equal(0.25, TelemetryConventions.SamplingRatio("0.25"));
        Assert.Equal(1.0, TelemetryConventions.SamplingRatio("not-a-number"));
        Assert.Equal(1.0, TelemetryConventions.SamplingRatio("5"));
        Assert.Equal(0.0, TelemetryConventions.SamplingRatio("-2"));
        Assert.False(string.IsNullOrWhiteSpace(TelemetryConventions.ServiceVersion()));

        var attributes = TelemetryConventions.ResourceAttributes("memorywell-api", "1.2.3", "dev");
        Assert.Equal("memorywell", attributes["service.namespace"]);
        Assert.Equal("memorywell-api", attributes["service.name"]);
        Assert.Equal("1.2.3", attributes["service.version"]);
        Assert.Equal("dev", attributes["deployment.environment"]);
    }

    [Fact]
    public void SafeguardsDropSensitiveAttributeKeysAndRedactValues()
    {
        foreach (
            var key in new[]
            {
                "prompt",
                "api_token",
                "secret",
                "password",
                "memory_content",
                "body_text",
                "alias",
                "email",
                "question",
                "query",
                "transcript",
                "audio_seconds",
            }
        )
        {
            Assert.True(TelemetrySafeguards.IsSensitiveKey(key), $"{key} should be sensitive");
        }

        foreach (
            var key in new[] { "service.name", "status", "duration_ms", "method", "agent", "model" }
        )
        {
            Assert.False(TelemetrySafeguards.IsSensitiveKey(key), $"{key} should be safe");
        }

        var filtered = TelemetrySafeguards.FilterAttributes(
            new Dictionary<string, object?>
            {
                ["service.name"] = "memorywell-api",
                ["status"] = 200,
                ["prompt"] = "private prompt",
                ["token"] = "secret-token",
                ["alias"] = "Nana",
            }
        );
        Assert.Equal(2, filtered.Count);
        Assert.Equal("memorywell-api", filtered["service.name"]);
        Assert.Equal(200, filtered["status"]);
        Assert.False(filtered.ContainsKey("prompt"));
        Assert.Equal("[redacted]", TelemetrySafeguards.SafeValue("api_key", "abc"));
        Assert.Equal("200", TelemetrySafeguards.SafeValue("status", 200));
    }
}
