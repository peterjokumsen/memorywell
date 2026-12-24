using System.Text.Json;

namespace MemoryWell.Core.Security;

/// <summary>
/// Parses the headers written by Azure Static Web Apps / App Service Easy Auth
/// into a domain principal. Only verified identity fields are retained; role,
/// household and chronicle claims are deliberately ignored and resolved from
/// Cosmos membership documents instead. The header is unsigned and is only
/// trusted when edge authentication (SWA/Easy Auth/Container Apps) overwrites
/// client-supplied values.
/// </summary>
public static class PrincipalParser
{
    public const string ClientPrincipalHeader = "x-ms-client-principal";
    public const string ClientPrincipalIdHeader = "x-ms-client-principal-id";
    public const string ClientPrincipalNameHeader = "x-ms-client-principal-name";
    public const string ClientPrincipalIdpHeader = "x-ms-client-principal-idp";

#pragma warning disable S5332 // Claim type identifiers use the standard http:// XML namespace URIs.
    private const string NameIdentifierClaimType =
        "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier";
    private const string NameClaimType =
        "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name";
#pragma warning restore S5332

    /// <summary>
    /// Parses a principal from arbitrary request headers. <paramref name="getHeader"/>
    /// returns the first value for a case-insensitive header name.
    /// </summary>
    public static AuthenticatedPrincipal? ParseFromHeaders(Func<string, string?> getHeader)
    {
        ArgumentNullException.ThrowIfNull(getHeader);

        var encoded = getHeader(ClientPrincipalHeader);
        if (string.IsNullOrWhiteSpace(encoded))
            return null;
        return ParseEncoded(encoded);
    }

    public static AuthenticatedPrincipal? ParseFromHeaderDictionary(
        IReadOnlyDictionary<string, string> headers
    )
    {
        ArgumentNullException.ThrowIfNull(headers);
        var normalized = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var pair in headers)
            normalized[pair.Key] = pair.Value;
        return ParseFromHeaders(name => normalized.TryGetValue(name, out var value) ? value : null);
    }

    public static AuthenticatedPrincipal? ParseEncoded(string encoded)
    {
        byte[] bytes;
        try
        {
            bytes = Convert.FromBase64String(encoded);
        }
        catch (FormatException)
        {
            return null;
        }

        try
        {
            using var document = JsonDocument.Parse(bytes);
            return ParseElement(document.RootElement, encoded);
        }
        catch (JsonException)
        {
            return null;
        }
    }

    private static AuthenticatedPrincipal? ParseElement(JsonElement root, string rawHeader)
    {
        if (root.ValueKind != JsonValueKind.Object)
            return null;

        var userId = ReadString(root, "userId") ?? ReadString(root, "sub");
        var userDetails = ReadString(root, "userDetails") ?? ReadString(root, "name");
        var identityProvider = ReadString(root, "identityProvider")
            ?? ReadString(root, "auth_typ")
            ?? "aad";
        ApplyIdentityClaims(root, ref userId, ref userDetails);

        if (
            string.IsNullOrWhiteSpace(userId)
            || HasHeaderInjection(userId)
            || HasHeaderInjection(userDetails)
            || HasHeaderInjection(identityProvider)
        )
        {
            return null;
        }

        return new AuthenticatedPrincipal(
            userId.Trim(),
            string.IsNullOrWhiteSpace(userDetails) ? userId.Trim() : userDetails.Trim(),
            identityProvider.Trim(),
            rawHeader
        );
    }

    private static void ApplyIdentityClaims(
        JsonElement root,
        ref string? userId,
        ref string? userDetails
    )
    {
        if (
            !root.TryGetProperty("claims", out var claims)
            || claims.ValueKind != JsonValueKind.Array
        )
        {
            return;
        }

        foreach (var claim in claims.EnumerateArray())
        {
            if (claim.ValueKind != JsonValueKind.Object)
                continue;
            var type = ReadString(claim, "typ") ?? ReadString(claim, "type");
            var value = ReadString(claim, "val") ?? ReadString(claim, "value");
            if (type is null || value is null)
                continue;
            if (
                type.Equals(NameIdentifierClaimType, StringComparison.OrdinalIgnoreCase)
                && string.IsNullOrWhiteSpace(userId)
            )
            {
                userId = value;
            }
            else if (
                (
                    type.Equals(NameClaimType, StringComparison.OrdinalIgnoreCase)
                    || type.Equals("name", StringComparison.OrdinalIgnoreCase)
                ) && string.IsNullOrWhiteSpace(userDetails)
            )
            {
                userDetails = value;
            }
        }
    }

    /// <summary>
    /// Serializes a principal into the SWA-compatible base64 header shape so
    /// the API can propagate the authenticated identity to the BFF/functions.
    /// No role or scope claims are serialized.
    /// </summary>
    public static string Serialize(AuthenticatedPrincipal principal)
    {
        ArgumentNullException.ThrowIfNull(principal);
        var payload = new Dictionary<string, object?>
        {
            ["identityProvider"] = principal.IdentityProvider,
            ["userId"] = principal.UserId,
            ["userDetails"] = principal.UserDetails,
        };
        var json = JsonSerializer.SerializeToUtf8Bytes(payload);
        return Convert.ToBase64String(json);
    }

    private static bool HasHeaderInjection(string? value) =>
        value is not null && (value.Contains('\r') || value.Contains('\n'));

    private static string? ReadString(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
