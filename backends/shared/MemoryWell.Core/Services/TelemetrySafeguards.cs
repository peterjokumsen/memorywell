using System.Globalization;
using System.Reflection;

namespace MemoryWell.Core.Services;

/// <summary>
/// Shared telemetry naming and resource attributes so API, BFF and Functions
/// emit consistent service/environment identity.
/// </summary>
public static class TelemetryConventions
{
    public const string ServiceNamespace = "memorywell";

    public static string ServiceName(string fallback, string? configuredName = null) =>
        string.IsNullOrWhiteSpace(configuredName) ? fallback : configuredName.Trim();

    public static string ServiceVersion(Assembly? assembly = null)
    {
        var target = assembly ?? typeof(TelemetryConventions).Assembly;
        return target.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion
            ?? target.GetName().Version?.ToString()
            ?? "unknown";
    }

    public static string EnvironmentName(params string?[] configured)
    {
        foreach (var value in configured)
        {
            if (!string.IsNullOrWhiteSpace(value))
                return value.Trim();
        }
        return "unknown";
    }

    public static double SamplingRatio(string? raw, double fallback = 1.0)
    {
        if (double.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out var parsed))
            return Math.Clamp(parsed, 0.0, 1.0);
        return fallback;
    }

    public static IReadOnlyDictionary<string, object> ResourceAttributes(
        string serviceName,
        string serviceVersion,
        string environment) =>
        new Dictionary<string, object>(StringComparer.Ordinal)
        {
            ["service.namespace"] = ServiceNamespace,
            ["service.name"] = serviceName,
            ["service.version"] = serviceVersion,
            ["deployment.environment"] = environment,
        };
}

/// <summary>
/// Allowlist/redaction helpers for telemetry attributes. Memory text, prompts,
/// aliases, tokens, secrets and personal details must never be exported as
/// telemetry attributes/log fields.
/// </summary>
public static class TelemetrySafeguards
{
    private static readonly string[] SensitiveKeyFragments =
    [
        "prompt",
        "token",
        "secret",
        "password",
        "api_key",
        "apikey",
        "authorization",
        "content",
        "body",
        "text",
        "alias",
        "email",
        "phone",
        "author",
        "question",
        "query",
        "transcript",
        "audio",
        "cookie",
    ];

    public static bool IsSensitiveKey(string? key)
    {
        if (string.IsNullOrWhiteSpace(key))
            return true;
        var normalized = key.ToLowerInvariant();
        foreach (var fragment in SensitiveKeyFragments)
        {
            if (normalized.Contains(fragment, StringComparison.Ordinal))
                return true;
        }
        return false;
    }

    public static IReadOnlyDictionary<string, object?> FilterAttributes(
        IEnumerable<KeyValuePair<string, object?>> attributes)
    {
        var result = new Dictionary<string, object?>(StringComparer.Ordinal);
        foreach (var (key, value) in attributes)
        {
            if (!IsSensitiveKey(key))
                result[key] = value;
        }
        return result;
    }

    public static string SafeValue(string? key, object? value) =>
        IsSensitiveKey(key) ? "[redacted]" : Convert.ToString(value, CultureInfo.InvariantCulture) ?? "";
}
