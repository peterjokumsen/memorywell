using MemoryWell.Core.Services;

namespace MemoryWell.Core.Tests;

public sealed class TelemetrySafeguardsTests
{
    [Fact]
    public void ConventionsProvideConsistentResourceAttributes()
    {
        Assert.Equal("memorywell-functions", TelemetryConventions.ServiceName("memorywell-functions", null));
        Assert.Equal("custom-service", TelemetryConventions.ServiceName("memorywell-functions", " custom-service "));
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
        foreach (var key in new[]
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
                 })
        {
            Assert.True(TelemetrySafeguards.IsSensitiveKey(key), $"{key} should be sensitive");
        }

        foreach (var key in new[] { "service.name", "status", "duration_ms", "method", "agent", "model" })
        {
            Assert.False(TelemetrySafeguards.IsSensitiveKey(key), $"{key} should be safe");
        }

        var filtered = TelemetrySafeguards.FilterAttributes(new Dictionary<string, object?>
        {
            ["service.name"] = "memorywell-api",
            ["status"] = 200,
            ["prompt"] = "private prompt",
            ["token"] = "secret-token",
            ["alias"] = "Nana",
        });
        Assert.Equal(2, filtered.Count);
        Assert.Equal("memorywell-api", filtered["service.name"]);
        Assert.Equal(200, filtered["status"]);
        Assert.False(filtered.ContainsKey("prompt"));
        Assert.Equal("[redacted]", TelemetrySafeguards.SafeValue("api_key", "abc"));
        Assert.Equal("200", TelemetrySafeguards.SafeValue("status", 200));
    }
}
