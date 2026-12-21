using MemoryWell.Core.Security;

namespace MemoryWell.Api.Services;

public static class PrincipalContextExtensions
{
    public const string PrincipalItemKey = "MemoryWell.Principal";

    public static AuthenticatedPrincipal? GetPrincipal(this HttpContext context) =>
        context.Items.TryGetValue(PrincipalItemKey, out var value)
            ? value as AuthenticatedPrincipal
            : null;

    public static IResult Unauthorized() =>
        TypedResults.Json(new { detail = "Unauthorized" }, statusCode: StatusCodes.Status401Unauthorized);

    public static IResult Forbidden() =>
        TypedResults.Json(new { detail = "Forbidden" }, statusCode: StatusCodes.Status403Forbidden);
}

public sealed class PrincipalAuthenticationMiddleware(RequestDelegate next)
{
    private static readonly string[] PublicPaths = ["/health", "/ready", "/openapi.json"];

    public async Task InvokeAsync(HttpContext context)
    {
        if (HttpMethods.IsOptions(context.Request.Method) || IsPublicPath(context.Request.Path))
        {
            await next(context);
            return;
        }

        var principal = PrincipalParser.ParseFromHeaders(name =>
            context.Request.Headers.TryGetValue(name, out var value) ? value.FirstOrDefault() : null);
        if (principal is null)
        {
            context.Response.StatusCode = StatusCodes.Status401Unauthorized;
            context.Response.ContentType = "application/json";
            await context.Response.WriteAsJsonAsync(new { detail = "Unauthorized" }, context.RequestAborted);
            return;
        }

        if (principal.PrimaryRole is null)
        {
            context.Response.StatusCode = StatusCodes.Status403Forbidden;
            context.Response.ContentType = "application/json";
            await context.Response.WriteAsJsonAsync(new { detail = "Forbidden" }, context.RequestAborted);
            return;
        }

        context.Items[PrincipalContextExtensions.PrincipalItemKey] = principal;
        await next(context);
    }

    private static bool IsPublicPath(PathString path) =>
        PublicPaths.Any(publicPath =>
            path.Equals(publicPath, StringComparison.OrdinalIgnoreCase));
}

public static class ApiAuthorization
{
    public static bool CanWrite(HttpContext context) =>
        context.GetPrincipal()?.CanContribute == true;

    public static bool IsOwner(HttpContext context) =>
        context.GetPrincipal()?.IsOwner == true;

    public static bool CanAccessChronicle(HttpContext context, string? chronicleId)
    {
        var principal = context.GetPrincipal();
        if (principal is null)
            return false;
        if (principal.ChronicleIds.Count == 0)
            return true;
        return chronicleId is not null && principal.ChronicleIds.Contains(chronicleId);
    }

    public static bool CanAccessHousehold(HttpContext context, string? householdId)
    {
        var principal = context.GetPrincipal();
        if (principal is null)
            return false;
        if (principal.HouseholdIds.Count == 0)
            return true;
        return householdId is not null && principal.HouseholdIds.Contains(householdId);
    }
}
