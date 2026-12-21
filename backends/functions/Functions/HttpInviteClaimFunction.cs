using System.Net;
using System.Text.Json;
using System.Web;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class HttpInviteClaimFunction(ILogger<HttpInviteClaimFunction> logger)
{
    [Function("http_invite_claim")]
    public async Task<HttpResponseData> Run(
        [HttpTrigger(AuthorizationLevel.Anonymous, "post", Route = "invites/claim")] HttpRequestData request,
        CancellationToken cancellationToken)
    {
        var principal = PrincipalParser.ParseFromHeaders(name =>
        {
            foreach (var header in request.Headers)
            {
                if (header.Key.Equals(name, StringComparison.OrdinalIgnoreCase))
                    return header.Value?.FirstOrDefault();
            }

            return null;
        });
        if (principal is null)
            return await WriteTextAsync(request, HttpStatusCode.Unauthorized, "Unauthorized", cancellationToken);

        var query = HttpUtility.ParseQueryString(request.Url.Query);
        var token = FunctionBehavior.InviteToken(query["token"]);
        if (token is null)
            return await WriteTextAsync(request, HttpStatusCode.BadRequest, "Missing token", cancellationToken);

        // A magic-link token is a credential: only log its length, never its value.
        if (logger.IsEnabled(LogLevel.Information))
            logger.LogInformation("invite claim stub: token_len={TokenLength}", token.Length);
        var response = request.CreateResponse(HttpStatusCode.OK);
        response.Headers.Add("Content-Type", "application/json");
        await response.WriteStringAsync(
            JsonSerializer.Serialize(new { status = "stub", claimed = false }),
            cancellationToken);
        return response;
    }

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
