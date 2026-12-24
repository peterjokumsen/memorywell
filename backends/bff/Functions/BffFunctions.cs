using System.Net;
using System.Web;
using MemoryWell.Bff.Services;
using MemoryWell.Core.Events;
using MemoryWell.Core.Invites;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Functions;

public sealed class BffFunctions(
    BffCrudService crudService,
    BffReviewService reviewService,
    BffCorsPolicy corsPolicy,
    InviteClaimService? inviteClaimService = null,
    BffSessionService? sessionService = null
)
{
    private const string OptionsMethod = "OPTIONS";

    [Function("session")]
    public async Task<HttpResponseData> Session(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "options", Route = "session")]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        BffResult result;
        if (string.Equals(request.Method, OptionsMethod, StringComparison.OrdinalIgnoreCase))
        {
            result = new BffResult(204);
        }
        else
        {
            var service = sessionService
                ?? new BffSessionService(
                    new BffAuthorizationService(crudService.Store),
                    new BffInstanceOwnerService(crudService.Store),
                    crudService.Store
                );
            result = await service.GetAsync(ParsePrincipal(request), cancellationToken);
        }
        return await WriteResultAsync(request, result, cancellationToken);
    }

    [Function("households_collection")]
    public Task<HttpResponseData> HouseholdsCollection(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "post", "options", Route = "households")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("households", request, cancellationToken);

    [Function("households_item")]
    public Task<HttpResponseData> HouseholdsItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "households/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("households", request, cancellationToken);

    [Function("chronicles_collection")]
    public Task<HttpResponseData> ChroniclesCollection(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "post", "options", Route = "chronicles")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("chronicles", request, cancellationToken);

    [Function("chronicles_item")]
    public Task<HttpResponseData> ChroniclesItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "chronicles/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("chronicles", request, cancellationToken);

    [Function("contributors_collection")]
    public Task<HttpResponseData> ContributorsCollection(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "post",
            "options",
            Route = "contributors"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("contributors", request, cancellationToken);

    [Function("contributors_item")]
    public Task<HttpResponseData> ContributorsItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "contributors/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("contributors", request, cancellationToken);

    [Function("invites_collection")]
    public Task<HttpResponseData> InvitesCollection(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "post", "options", Route = "invites")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("invites", request, cancellationToken);

    [Function("invites_item")]
    public Task<HttpResponseData> InvitesItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "invites/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("invites", request, cancellationToken);

    [Function("invites_claim")]
    public async Task<HttpResponseData> InvitesClaim(
        [HttpTrigger(AuthorizationLevel.Anonymous, "post", "options", Route = "invites/claim")]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        BffResult result;
        if (string.Equals(request.Method, OptionsMethod, StringComparison.OrdinalIgnoreCase))
        {
            result = new BffResult(204);
        }
        else
        {
            var (token, displayAlias, bodyError) = await ReadClaimPayloadAsync(
                request,
                cancellationToken
            );
            if (bodyError is not null)
            {
                result = bodyError;
            }
            else
            {
                var claim = await ResolveInviteClaimService()
                    .ClaimAsync(ParsePrincipal(request), token, displayAlias, cancellationToken);
                result = claim.Succeeded
                    ? new BffResult(
                        claim.StatusCode,
                        claim.Document!.ToString(),
                        "application/json"
                    )
                    : new BffResult(
                        claim.StatusCode,
                        claim.Error ?? "We could not claim this invitation.",
                        RetryAfterSeconds: claim.RetryAfterSeconds
                    );
            }
        }

        return await WriteResultAsync(request, result, cancellationToken);
    }

    private InviteClaimService ResolveInviteClaimService() =>
        inviteClaimService
        ?? new InviteClaimService(
            new BffDocumentStore(crudService.Store),
            new NullEventPublisher()
        );

    [Function("prompts_collection")]
    public Task<HttpResponseData> PromptsCollection(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "post", "options", Route = "prompts")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("prompts", request, cancellationToken);

    [Function("prompts_item")]
    public Task<HttpResponseData> PromptsItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "prompts/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("prompts", request, cancellationToken);

    [Function("memories_collection")]
    public Task<HttpResponseData> MemoriesCollection(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "post", "options", Route = "memories")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("memories", request, cancellationToken);

    [Function("memories_item")]
    public Task<HttpResponseData> MemoriesItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "memories/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("memories", request, cancellationToken);

    [Function("transcripts_collection")]
    public Task<HttpResponseData> TranscriptsCollection(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "post", "options", Route = "transcripts")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("transcripts", request, cancellationToken);

    [Function("transcripts_item")]
    public Task<HttpResponseData> TranscriptsItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "transcripts/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("transcripts", request, cancellationToken);

    [Function("flags_collection")]
    public Task<HttpResponseData> FlagsCollection(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", "post", "options", Route = "flags")]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("flags", request, cancellationToken);

    [Function("flags_item")]
    public Task<HttpResponseData> FlagsItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "flags/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("flags", request, cancellationToken);

    [Function("aliasHistory_collection")]
    public Task<HttpResponseData> AliasHistoryCollection(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "post",
            "options",
            Route = "alias-history"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Collection("aliasHistory", request, cancellationToken);

    [Function("aliasHistory_item")]
    public Task<HttpResponseData> AliasHistoryItem(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "get",
            "put",
            "patch",
            "delete",
            "options",
            Route = "alias-history/{id}"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    ) => Item("aliasHistory", request, cancellationToken);

    [Function("review_alias_apply")]
    public async Task<HttpResponseData> ReviewAliasApply(
        [HttpTrigger(
            AuthorizationLevel.Anonymous,
            "post",
            "options",
            Route = "review/alias/{flagId}/apply"
        )]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        BffResult result;
        if (string.Equals(request.Method, OptionsMethod, StringComparison.OrdinalIgnoreCase))
        {
            result = new BffResult(204);
        }
        else
        {
            var segments = request.Url.AbsolutePath.TrimEnd('/').Split('/');
            var flagId = Uri.UnescapeDataString(segments[^2]);
            result = await reviewService.ApplyAliasAsync(
                ParsePrincipal(request),
                flagId,
                cancellationToken
            );
        }

        return await WriteResultAsync(request, result, cancellationToken);
    }

    private async Task<HttpResponseData> Collection(
        string entity,
        HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        var (body, bodyError) = await ReadBodyAsync(request, cancellationToken);
        if (bodyError is not null)
            return await WriteResultAsync(request, bodyError, cancellationToken);
        var result = await crudService.CollectionAsync(
            ParsePrincipal(request),
            entity,
            request.Method.ToUpperInvariant(),
            ParseQuery(request.Url.Query),
            body,
            cancellationToken
        );
        return await WriteResultAsync(request, result, cancellationToken);
    }

    private async Task<HttpResponseData> Item(
        string entity,
        HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        var segments = request.Url.AbsolutePath.TrimEnd('/').Split('/');
        var id = Uri.UnescapeDataString(segments[segments.Length - 1]);
        var (body, bodyError) = await ReadBodyAsync(request, cancellationToken);
        if (bodyError is not null)
            return await WriteResultAsync(request, bodyError, cancellationToken);
        var result = await crudService.ItemAsync(
            ParsePrincipal(request),
            entity,
            id,
            request.Method.ToUpperInvariant(),
            ParseQuery(request.Url.Query),
            body,
            cancellationToken
        );
        return await WriteResultAsync(request, result, cancellationToken);
    }

    private static AuthenticatedPrincipal? ParsePrincipal(HttpRequestData request) =>
        PrincipalParser.ParseFromHeaders(name => ReadHeader(request.Headers, name));

    internal static string? ReadHeader(
        IEnumerable<KeyValuePair<string, IEnumerable<string>>> headers,
        string name
    ) =>
        headers
            .FirstOrDefault(header => header.Key.Equals(name, StringComparison.OrdinalIgnoreCase))
            .Value?.FirstOrDefault();

    private static async Task<(
        string? Token,
        string? DisplayAlias,
        BffResult? Error
    )> ReadClaimPayloadAsync(HttpRequestData request, CancellationToken cancellationToken)
    {
        JObject? body = null;
        using (var reader = new StreamReader(request.Body, leaveOpen: true))
        {
            var raw = await reader.ReadToEndAsync(cancellationToken);
            if (!string.IsNullOrWhiteSpace(raw))
            {
                try
                {
                    body = JObject.Parse(raw);
                }
                catch (JsonException)
                {
                    return (null, null, BffResult.Text(400, "Invalid request body"));
                }
            }
        }

        var token = ReadString(body, "token") ?? ReadString(body, "code");
        var displayAlias = ReadString(body, "displayAlias");
        var query = HttpUtility.ParseQueryString(request.Url.Query);
        token ??= query["token"] ?? query["code"];
        displayAlias ??= query["displayAlias"];

        if (string.IsNullOrWhiteSpace(token))
            return (null, displayAlias, BffResult.Text(400, "Missing invite token"));
        return (token, displayAlias, null);
    }

    private static string? ReadString(JObject? body, string property) =>
        body?[property]?.Type == JTokenType.String ? body[property]!.Value<string>() : null;

    private static async Task<(JObject? Body, BffResult? Error)> ReadBodyAsync(
        HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        if (request.Method is "GET" or "DELETE" or OptionsMethod)
            return (null, null);

        using var reader = new StreamReader(request.Body, leaveOpen: true);
        var body = await reader.ReadToEndAsync(cancellationToken);
        if (string.IsNullOrWhiteSpace(body))
            return (null, null);
        try
        {
            return (JObject.Parse(body), null);
        }
        catch (JsonException)
        {
            return (null, BffResult.Text(400, "Invalid request body"));
        }
    }

    private static Dictionary<string, string> ParseQuery(string query)
    {
        var parameters = HttpUtility.ParseQueryString(query);
        return parameters
            .AllKeys.Where(key => key is not null)
            .ToDictionary(key => key!, key => parameters[key!] ?? "", StringComparer.Ordinal);
    }

    private async Task<HttpResponseData> WriteResultAsync(
        HttpRequestData request,
        BffResult result,
        CancellationToken cancellationToken
    )
    {
        var response = request.CreateResponse((HttpStatusCode)result.StatusCode);
        corsPolicy.Apply(request, response);
        if (result.RetryAfterSeconds is > 0)
            response.Headers.Add("Retry-After", result.RetryAfterSeconds.Value.ToString());
        if (result.Body.Length > 0)
        {
            response.Headers.Add("Content-Type", result.ContentType);
            await response.WriteStringAsync(result.Body, cancellationToken);
        }

        return response;
    }
}
