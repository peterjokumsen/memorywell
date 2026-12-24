using Microsoft.Extensions.Configuration;

namespace MemoryWell.Core.Security;

/// <summary>
/// Resolves explicit CORS origins from configuration. Wildcards are rejected:
/// a deployment must configure a real allowlist (for example the Static Web
/// App URL and local development ports).
/// </summary>
public sealed class CorsPolicySettings
{
    public const string ConfigurationKey = "CORS_ALLOWED_ORIGINS";
    public const string EnvironmentKey = "CORS_ALLOWED_ORIGINS";

    public static readonly string[] LocalDevelopmentOrigins =
    [
        "http://localhost:4200",
        "http://localhost:4201",
        "http://localhost:4202",
        "http://localhost:4203",
        "http://localhost:4204",
        "http://localhost:4205",
        "http://localhost:4206",
        "http://localhost:4207",
    ];

    public CorsPolicySettings(IReadOnlyCollection<string> allowedOrigins)
    {
        AllowedOrigins = allowedOrigins
            .Select(NormalizeOrigin)
            .Where(origin => origin is not null)
            .Select(origin => origin!)
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .ToArray();
    }

    public IReadOnlyList<string> AllowedOrigins { get; }

    public bool IsAllowed(string? origin) =>
        !string.IsNullOrWhiteSpace(origin)
        && AllowedOrigins.Contains(origin.Trim().TrimEnd('/'), StringComparer.OrdinalIgnoreCase);

    public static CorsPolicySettings FromConfiguration(
        IConfiguration configuration,
        bool isDevelopment = false
    )
    {
        var raw = configuration[ConfigurationKey];
        if (string.IsNullOrWhiteSpace(raw))
            raw = Environment.GetEnvironmentVariable(EnvironmentKey);
        return FromValue(raw, isDevelopment);
    }

    public static CorsPolicySettings FromEnvironment(bool isDevelopment = false) =>
        FromValue(Environment.GetEnvironmentVariable(EnvironmentKey), isDevelopment);

    public static CorsPolicySettings FromValue(string? raw, bool isDevelopment = false)
    {
        var origins = ParseOrigins(raw);
        if (origins.Count == 0 && isDevelopment)
            origins = LocalDevelopmentOrigins.ToList();
        return new CorsPolicySettings(origins);
    }

    public static IReadOnlyList<string> ParseOrigins(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw))
            return [];

        var origins = new List<string>();
        foreach (
            var part in raw.Split(
                [',', ';'],
                StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries
            )
        )
        {
            if (part.Contains('*', StringComparison.Ordinal))
                throw new InvalidOperationException(
                    $"{ConfigurationKey} must list explicit origins; wildcards are not allowed."
                );
            var normalized = NormalizeOrigin(part);
            if (normalized is not null)
                origins.Add(normalized);
        }

        return origins;
    }

    private static string? NormalizeOrigin(string? origin)
    {
        if (string.IsNullOrWhiteSpace(origin))
            return null;
        var trimmed = origin.Trim().TrimEnd('/');
        if (trimmed == "*" || trimmed.Contains('*'))
            return null;
        return trimmed;
    }
}
