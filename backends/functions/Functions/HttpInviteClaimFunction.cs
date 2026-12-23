using System.Net;
using System.Text.Json;
using System.Web;
using MemoryWell.Core.Invites;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class HttpInviteClaimFunction(
    InviteClaimService claimService,
    ILogger<HttpInviteClaimFunction>? logger = null)
{
    [Function("http_invite_claim")]
    public async Task<HttpResponseData> Run(
        [HttpTrigger(AuthorizationLevel.Anonymous, "post", Route = "invites/claim")] HttpRequestData request,
        CancellationToken cancellationToken)
    {
        var principal = PrincipalParser.ParseFromHeaders(name =>
            request.Headers
                .FirstOrDefault(header => header.Key.Equals(name, StringComparison.OrdinalIgnoreCase))
                .Value?.FirstOrDefault());
        if (principal is null)
            return await WriteTextAsync(request, HttpStatusCode.Unauthorized, "Unauthorized", cancellationToken);

        var query = HttpUtility.ParseQueryString(request.Url.Query);
        var token = FunctionBehavior.InviteToken(query["token"]);
        var displayAlias = query["displayAlias"];

        if (token is null || string.IsNullOrWhiteSpace(displayAlias))
        {
            var body = await ReadJsonBodyAsync(request, cancellationToken);
            if (body is not null)
            {
                token ??= FunctionBehavior.InviteToken(
                    ReadString(body.Value, "token") ?? ReadString(body.Value, "code"));
                if (string.IsNullOrWhiteSpace(displayAlias))
                    displayAlias = ReadString(body.Value, "displayAlias");
            }
        }

        if (token is null)
            return await WriteTextAsync(request, HttpStatusCode.BadRequest, "Missing token", cancellationToken);

        var result = await claimService.ClaimAsync(principal, token, displayAlias, cancellationToken);
        if (result.Succeeded)
        {
            var response = request.CreateResponse((HttpStatusCode)result.StatusCode);
            response.Headers.Add("Content-Type", "application/json");
            await response.WriteStringAsync(result.Document!.ToString(), cancellationToken);
            return response;
        }

        if (logger?.IsEnabled(LogLevel.Information) == true)
            logger.LogInformation(
                "invite claim rejected status={StatusCode} reason={Reason}",
                result.StatusCode,
                result.Error);
        var failure = request.CreateResponse((HttpStatusCode)result.StatusCode);
        if (result.RetryAfterSeconds is > 0)
            failure.Headers.Add("Retry-After", result.RetryAfterSeconds.Value.ToString());
        await failure.WriteStringAsync(
            result.Error ?? "We could not claim this invitation.",
            cancellationToken);
        return failure;
    }

    private static async Task<JsonElement?> ReadJsonBodyAsync(
        HttpRequestData request,
        CancellationToken cancellationToken)
    {
        string raw;
        using (var reader = new StreamReader(request.Body, leaveOpen: true))
            raw = await reader.ReadToEndAsync(cancellationToken);
        if (string.IsNullOrWhiteSpace(raw))
            return null;
        try
        {
            using var document = JsonDocument.Parse(raw);
            return document.RootElement.ValueKind == JsonValueKind.Object
                ? document.RootElement.Clone()
                : null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    private static string? ReadString(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

    private static async Task<HttpResponseData> WriteTextAsync(
        HttpRequestData request,
        HttpStatusCode status,
        string body,
        CancellationToken cancellationToken)
    {
        var response = request.CreateResponse(status);
        await response.WriteStringAsync(body, cancellationToken);
        return response;
    }
}
