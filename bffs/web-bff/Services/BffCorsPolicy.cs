using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker.Http;

namespace MemoryWell.WebBff.Services;

public sealed class BffCorsPolicy(CorsPolicySettings settings)
{
    public CorsPolicySettings Settings { get; } = settings;

    public static BffCorsPolicy FromEnvironment(bool isDevelopment = false) =>
        new(CorsPolicySettings.FromEnvironment(isDevelopment));

    public bool Apply(HttpRequestData request, HttpResponseData response)
    {
        var origin = ReadHeader(request.Headers, "Origin");
        if (!Settings.IsAllowed(origin))
            return false;

        response.Headers.Add("Access-Control-Allow-Origin", origin!.Trim().TrimEnd('/'));
        response.Headers.Add("Access-Control-Allow-Credentials", "true");
        response.Headers.Add("Vary", "Origin");
        if (string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase))
        {
            response.Headers.Add("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS");
            var requestedHeaders = ReadHeader(request.Headers, "Access-Control-Request-Headers");
            response.Headers.Add(
                "Access-Control-Allow-Headers",
                string.IsNullOrWhiteSpace(requestedHeaders)
                    ? "Content-Type, Authorization, X-MS-CLIENT-PRINCIPAL"
                    : requestedHeaders!);
            response.Headers.Add("Access-Control-Max-Age", "600");
        }

        return true;
    }

    private static string? ReadHeader(
        IEnumerable<KeyValuePair<string, IEnumerable<string>>> headers,
        string name)
    {
        foreach (var header in headers)
        {
            if (header.Key.Equals(name, StringComparison.OrdinalIgnoreCase))
                return header.Value?.FirstOrDefault();
        }

        return null;
    }
}
