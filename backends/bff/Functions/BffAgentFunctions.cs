using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Functions;

public sealed class BffAgentFunctions(
    BffPromptService promptService,
    BffUploadService uploadService,
    BffCorsPolicy corsPolicy
)
{
    [Function("prompts_generate")]
    public async Task<HttpResponseData> GeneratePrompt(
        [HttpTrigger(AuthorizationLevel.Anonymous, "post", "options", Route = "prompts/generate")]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        if (string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase))
            return await BffHttpResponses.WriteAsync(
                request,
                new BffResult(204),
                corsPolicy,
                cancellationToken
            );

        var body = await BffHttpResponses.ReadBodyAsync(request, cancellationToken);
        var result = await promptService.GenerateAsync(
            ParsePrincipal(request),
            body,
            cancellationToken
        );
        return await BffHttpResponses.WriteAsync(request, result, corsPolicy, cancellationToken);
    }

    [Function("uploads")]
    public async Task<HttpResponseData> Upload(
        [HttpTrigger(AuthorizationLevel.Anonymous, "post", "options", Route = "uploads")]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        if (string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase))
            return await BffHttpResponses.WriteAsync(
                request,
                new BffResult(204),
                corsPolicy,
                cancellationToken
            );

        var contentType = BffSharing.ReadHeader(request.Headers, "Content-Type");
        var result = await uploadService.UploadAsync(
            ParsePrincipal(request),
            contentType,
            request.Body,
            cancellationToken
        );
        return await BffHttpResponses.WriteAsync(request, result, corsPolicy, cancellationToken);
    }

    private static AuthenticatedPrincipal? ParsePrincipal(HttpRequestData request) =>
        PrincipalParser.ParseFromHeaders(name => BffSharing.ReadHeader(request.Headers, name));
}

public sealed class BffMemoryCompatibilityFunctions(
    BffLegacyMemoryService legacyMemoryService,
    BffCorsPolicy corsPolicy
)
{
    [Function("memories_record")]
    public async Task<HttpResponseData> RecordMemory(
        [HttpTrigger(AuthorizationLevel.Anonymous, "post", "options", Route = "memories/record")]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        if (string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase))
            return await BffHttpResponses.WriteAsync(
                request,
                new BffResult(204),
                corsPolicy,
                cancellationToken
            );

        var body = await BffHttpResponses.ReadBodyAsync(request, cancellationToken);
        var result = await legacyMemoryService.RecordAsync(
            ParsePrincipal(request),
            body,
            cancellationToken
        );
        return await BffHttpResponses.WriteAsync(request, result, corsPolicy, cancellationToken);
    }

    [Function("memories_chronicle")]
    public async Task<HttpResponseData> ListMemories(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "options",
            Route = "memories/chronicle/{chronicleId}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        if (string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase))
            return await BffHttpResponses.WriteAsync(
                request,
                new BffResult(204),
                corsPolicy,
                cancellationToken
            );

        var segments = request.Url.AbsolutePath.TrimEnd('/').Split('/');
        var chronicleId = Uri.UnescapeDataString(segments[^1]);
        var result = await legacyMemoryService.ListByChronicleAsync(
            ParsePrincipal(request),
            chronicleId,
            cancellationToken
        );
        return await BffHttpResponses.WriteAsync(request, result, corsPolicy, cancellationToken);
    }

    private static AuthenticatedPrincipal? ParsePrincipal(HttpRequestData request) =>
        PrincipalParser.ParseFromHeaders(name => BffSharing.ReadHeader(request.Headers, name));
}

public sealed class BffHealthFunctions(BffCorsPolicy corsPolicy, IBffCosmosStore store)
{
    private const string JsonContentType = "application/json";
    private static readonly JObject Healthy = new() { ["status"] = "ok" };
    private static readonly JObject Unavailable = new()
    {
        ["status"] = "unavailable",
        ["detail"] = "Cosmos store is not ready",
    };

    [Function("health")]
    public Task<HttpResponseData> Health(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "options", Route = "health")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) =>
        WriteAsync(
            request,
            new BffResult(204),
            new BffResult(200, Healthy.ToString(), JsonContentType),
            cancellationToken
        );

    [Function("ready")]
    public async Task<HttpResponseData> Ready(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "options", Route = "ready")]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        if (string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase))
            return await BffHttpResponses.WriteAsync(
                request,
                new BffResult(204),
                corsPolicy,
                cancellationToken
            );

        var ready = await store.IsReadyAsync(cancellationToken);
        var result = ready
            ? new BffResult(200, Healthy.ToString(), JsonContentType)
            : new BffResult(503, Unavailable.ToString(), JsonContentType);
        return await BffHttpResponses.WriteAsync(request, result, corsPolicy, cancellationToken);
    }

    private Task<HttpResponseData> WriteAsync(
        HttpRequestData request,
        BffResult optionsResult,
        BffResult getResult,
        CancellationToken cancellationToken
    )
    {
        var result = string.Equals(request.Method, "OPTIONS", StringComparison.OrdinalIgnoreCase)
            ? optionsResult
            : getResult;
        return BffHttpResponses.WriteAsync(request, result, corsPolicy, cancellationToken);
    }
}

internal static class BffSharing
{
    public static string? ReadHeader(
        IEnumerable<KeyValuePair<string, IEnumerable<string>>> headers,
        string name
    ) =>
        headers
            .FirstOrDefault(header => header.Key.Equals(name, StringComparison.OrdinalIgnoreCase))
            .Value?.FirstOrDefault();
}
