using System.Net;
using Microsoft.Azure.Functions.Worker.Http;

namespace MemoryWell.Bff.Services;

public static class BffHttpResponses
{
    public static async Task<string> ReadBodyAsync(
        HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        using var reader = new StreamReader(request.Body, leaveOpen: true);
        return await reader.ReadToEndAsync(cancellationToken);
    }

    public static async Task<HttpResponseData> WriteAsync(
        HttpRequestData request,
        BffResult result,
        BffCorsPolicy corsPolicy,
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
