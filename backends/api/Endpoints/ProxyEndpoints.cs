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
                Forward(ServicesDestination, route, HttpMethod.Get, request, proxy, ct));
            if (route != "memories")
            {
                app.MapPost($"/{route}", (HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                    Forward(ServicesDestination, route, HttpMethod.Post, request, proxy, ct));
                app.MapGet($"/{route}/{{itemId}}", (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                    Forward(ServicesDestination, route, HttpMethod.Get, request, proxy, ct, itemId));
            }
            app.MapPut($"/{route}/{{itemId}}", (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                Forward(ServicesDestination, route, HttpMethod.Put, request, proxy, ct, itemId));
            app.MapMethods($"/{route}/{{itemId}}", ["PATCH"], (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                Forward(ServicesDestination, route, HttpMethod.Patch, request, proxy, ct, itemId));
            app.MapDelete($"/{route}/{{itemId}}", (string itemId, HttpRequest request, IUpstreamProxy proxy, CancellationToken ct) =>
                Forward(ServicesDestination, route, HttpMethod.Delete, request, proxy, ct, itemId));
        }

        app.MapPost("/invites/claim", ClaimInvite)
            .WithName("ProxyInviteClaim")
            .WithSummary("Forward invite claiming to the Functions app");
    }

    private static async Task<IResult> Forward(
        string destination,
        string entity,
        HttpMethod method,
        HttpRequest request,
        IUpstreamProxy proxy,
        CancellationToken cancellationToken,
        string? itemId = null)
    {
        if (!IsProxyAuthorized(method, entity, request.HttpContext))
            return PrincipalContextExtensions.Forbidden();

        var path = itemId is null
            ? $"/{entity}"
            : $"/{entity}/{Uri.EscapeDataString(itemId)}";
        return await proxy.ForwardAsync(destination, path, method, request, cancellationToken);
    }

    private static bool IsProxyAuthorized(HttpMethod method, string entity, HttpContext context)
    {
        var principal = context.GetPrincipal();
        if (principal?.PrimaryRole is null)
            return false;
        if (entity == "flags")
            return ApiAuthorization.IsOwner(context);
        if (method == HttpMethod.Get)
            return true;
        if (entity is "households" or "chronicles" or "contributors" or "invites")
            return ApiAuthorization.IsOwner(context);
        return ApiAuthorization.CanWrite(context);
    }

    private static async Task<IResult> ClaimInvite(
        HttpRequest request,
        IUpstreamProxy proxy,
        CancellationToken cancellationToken)
    {
        if (request.HttpContext.GetPrincipal() is null)
            return PrincipalContextExtensions.Forbidden();

        request.EnableBuffering();
        string? token = null;
        string? displayAlias = null;
        if (request.ContentType?.StartsWith("application/json", StringComparison.OrdinalIgnoreCase) == true)
        {
            try
            {
                using (var body = await JsonDocument.ParseAsync(
                    request.Body,
                    cancellationToken: cancellationToken))
                {
                    if (body.RootElement.ValueKind == JsonValueKind.Object)
                    {
                        token = ReadString(body.RootElement, "token")
                            ?? ReadString(body.RootElement, "code");
                        displayAlias = ReadString(body.RootElement, "displayAlias");
                    }
                }
            }
            catch (JsonException)
            {
                // Treat an invalid body as empty and fall back to the query string.
            }
            finally
            {
                if (request.Body.CanSeek)
                    request.Body.Position = 0;
            }
        }

        token ??= request.Query["token"].FirstOrDefault()
            ?? request.Query["code"].FirstOrDefault()
            ?? "";
        displayAlias ??= request.Query["displayAlias"].FirstOrDefault();
        var query = new QueryString().Add("token", token);
        if (!string.IsNullOrWhiteSpace(displayAlias))
            query = query.Add("displayAlias", displayAlias);
        return await proxy.ForwardAsync(
            "functions",
            "/api/invites/claim",
            HttpMethod.Post,
            request,
            cancellationToken,
            query);
    }

    private static string? ReadString(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
