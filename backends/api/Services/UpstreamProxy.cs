using System.Text;
using System.Text.Json;
using MemoryWell.Core.Security;

namespace MemoryWell.Api.Services;

public interface IUpstreamProxy
{
    Task<IResult> ForwardAsync(
        string destination,
        string path,
        HttpMethod method,
        HttpRequest request,
        CancellationToken cancellationToken,
        QueryString? queryOverride = null);
}

public sealed class UpstreamProxy(
    IHttpClientFactory httpClientFactory,
    IConfiguration configuration) : IUpstreamProxy
{
    private const string ApplicationJson = "application/json";
    public async Task<IResult> ForwardAsync(
        string destination,
        string path,
        HttpMethod method,
        HttpRequest request,
        CancellationToken cancellationToken,
        QueryString? queryOverride = null)
    {
#pragma warning disable S1075
        var baseUrl = destination switch
        {
            "services" => configuration["SERVICES_BASE_URL"] ?? "http://localhost:8000",
            "functions" => configuration["FUNCTIONS_BASE_URL"] ?? "http://localhost:7071",
            _ => throw new ArgumentOutOfRangeException(nameof(destination)),
        };
#pragma warning restore S1075
        var uri = $"{baseUrl.TrimEnd('/')}{path}{queryOverride ?? request.QueryString}";
        using var outbound = new HttpRequestMessage(method, uri);
        ForwardPrincipal(request.HttpContext, outbound);

        if (method != HttpMethod.Get
            && method != HttpMethod.Delete
            && method != HttpMethod.Options
            && request.ContentType?.StartsWith(ApplicationJson, StringComparison.OrdinalIgnoreCase) == true)
        {
            using var reader = new StreamReader(request.Body, Encoding.UTF8, leaveOpen: true);
            var body = await reader.ReadToEndAsync(cancellationToken);
            outbound.Content = new StringContent(body, Encoding.UTF8, ApplicationJson);
        }

        using var response = await httpClientFactory.CreateClient(destination)
            .SendAsync(outbound, cancellationToken);
        if (response.StatusCode == System.Net.HttpStatusCode.NoContent)
            return Results.NoContent();

        var content = await response.Content.ReadAsStringAsync(cancellationToken);
        if (string.IsNullOrEmpty(content))
            return Results.Content("", ApplicationJson, statusCode: (int)response.StatusCode);

        try
        {
            using var _ = JsonDocument.Parse(content);
            return Results.Content(content, ApplicationJson, statusCode: (int)response.StatusCode);
        }
        catch (JsonException)
        {
            return Results.Content(
                JsonSerializer.Serialize(content),
                ApplicationJson,
                statusCode: (int)response.StatusCode);
        }
    }

    private static void ForwardPrincipal(HttpContext context, HttpRequestMessage outbound)
    {
        var principal = context.GetPrincipal();
        if (principal is null)
            return;

        if (!outbound.Headers.TryAddWithoutValidation(
                PrincipalParser.ClientPrincipalHeader,
                PrincipalParser.Serialize(principal))
            || !outbound.Headers.TryAddWithoutValidation(PrincipalParser.ClientPrincipalIdHeader, principal.UserId)
            || !outbound.Headers.TryAddWithoutValidation(PrincipalParser.ClientPrincipalNameHeader, principal.UserDetails)
            || !outbound.Headers.TryAddWithoutValidation(PrincipalParser.ClientPrincipalIdpHeader, principal.IdentityProvider))
        {
            throw new InvalidOperationException("Principal headers contain invalid values.");
        }
    }
}
