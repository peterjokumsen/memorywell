using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker.Http;

namespace MemoryWell.Bff.Services;

public sealed class BffCorsPolicy(CorsPolicySettings settings)
{
    public CorsPolicySettings Settings { get; } = settings;

    public static BffCorsPolicy FromEnvironment(bool isDevelopment = false) =>
        new(CorsPolicySettings.FromEnvironment(isDevelopment));

    public bool Apply(HttpRequestData request, HttpResponseData response)
    {
        var origin = ReadHeader(request.Headers, "Origin")?.Trim().TrimEnd('/');
        response.Headers.Add("Vary", "Origin");
        if (origin is null || !Settings.IsAllowed(origin))
            return false;

        response.Headers.Add("Access-Control-Allow-Origin", origin);
        response.Headers.Add("Access-Control-Allow-Credentials", "true");
        if (string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase))
        {
            response.Headers.Add(
                "Access-Control-Allow-Methods",
                "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            );
            var requestedHeaders = ReadHeader(request.Headers, "Access-Control-Request-Headers");
            var allowedHeaders = string.IsNullOrWhiteSpace(requestedHeaders)
                ? "Content-Type, Authorization"
                : requestedHeaders.Trim();
            response.Headers.Add("Access-Control-Allow-Headers", allowedHeaders);
            response.Headers.Add("Access-Control-Max-Age", "600");
        }

        return true;
    }

    private static string? ReadHeader(
        IEnumerable<KeyValuePair<string, IEnumerable<string>>> headers,
        string name
    ) =>
        headers
            .FirstOrDefault(header => header.Key.Equals(name, StringComparison.OrdinalIgnoreCase))
            .Value?.FirstOrDefault();
}
