using System.Text;
using System.Text.Json;
using MemoryWell.Api.Services;

namespace MemoryWell.Api.Endpoints;

public static class ProxyEndpoints
{
    private const string ServicesDestination = "services";
    private static readonly string[] Entities =
    [
        "households",
        "chronicles",
        "contributors",
        "invites",
        "prompts",
        "memories",
        "transcripts",
        "flags",
        "alias-history",
    ];

    public static void Map(WebApplication app)
    {
        foreach (var entity in Entities)
        {
            var route = entity;
            app.MapGet($"/{route}", (HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                proxy.ForwardAsync(ServicesDestination, $"/{route}", HttpMethod.Get, request, ct));
            if (route != "memories")
            {
                app.MapPost($"/{route}", (HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                    proxy.ForwardAsync(ServicesDestination, $"/{route}", HttpMethod.Post, request, ct));
                app.MapGet($"/{route}/{{itemId}}", (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                    proxy.ForwardAsync(ServicesDestination, $"/{route}/{itemId}", HttpMethod.Get, request, ct));
            }
            app.MapPut($"/{route}/{{itemId}}", (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                proxy.ForwardAsync(ServicesDestination, $"/{route}/{itemId}", HttpMethod.Put, request, ct));
            app.MapMethods($"/{route}/{{itemId}}", ["PATCH"], (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                proxy.ForwardAsync(ServicesDestination, $"/{route}/{itemId}", HttpMethod.Patch, request, ct));
            app.MapDelete($"/{route}/{{itemId}}", (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                proxy.ForwardAsync(ServicesDestination, $"/{route}/{itemId}", HttpMethod.Delete, request, ct));
        }

        app.MapPost("/invites/claim", ClaimInvite)
            .WithName("ProxyInviteClaim")
            .WithSummary("Forward invite claiming to the Functions app");
    }

    private static async Task<IResult> ClaimInvite(
        HttpRequest request,
        IUpstreamProxy proxy,
        CancellationToken cancellationToken)
    {
        string? token = null;
        if (request.ContentType?.StartsWith("application/json", StringComparison.OrdinalIgnoreCase) == true)
        {
            try
            {
                using var body = await JsonDocument.ParseAsync(request.Body, cancellationToken: cancellationToken);
                if (body.RootElement.ValueKind == JsonValueKind.Object
                    && body.RootElement.TryGetProperty("token", out var value))
                {
                    token = value.GetString();
                }
            }
            catch (JsonException)
            {
                // FastAPI treats an invalid body as empty and falls back to the query string.
            }
        }

        token ??= request.Query["token"].FirstOrDefault() ?? "";
        return await proxy.ForwardAsync(
            "functions",
            "/api/invites/claim",
            HttpMethod.Post,
            request,
            cancellationToken,
            new QueryString().Add("token", token));
    }
}
