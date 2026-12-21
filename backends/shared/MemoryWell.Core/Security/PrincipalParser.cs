using System.Text.Json;

namespace MemoryWell.Core.Security;

/// <summary>
/// Parses the headers written by Azure Static Web Apps / App Service Easy Auth
/// into a domain principal. Both the SWA client-principal shape
/// (<c>{userId,userDetails,userRoles}</c>) and the Easy Auth claim shape
/// (<c>{claims:[{typ,val}]}</c>) are accepted.
/// </summary>
public static class PrincipalParser
{
    public const string ClientPrincipalHeader = "x-ms-client-principal";
    public const string ClientPrincipalIdHeader = "x-ms-client-principal-id";
    public const string ClientPrincipalNameHeader = "x-ms-client-principal-name";
    public const string ClientPrincipalIdpHeader = "x-ms-client-principal-idp";

    private static readonly string[] RoleClaimTypes =
    [
        "roles",
        "role",
        "userRoles",
        "http://schemas.microsoft.com/ws/2008/06/identity/claims/role",
        "http://schemas.microsoft.com/ws/2008/06/identity/claims/roles",
    ];

    private static readonly string[] HouseholdClaimTypes =
    [
        "householdId",
        "householdIds",
        "households",
        "household_id",
        "household_ids",
        "http://memorywell/households",
    ];

    private static readonly string[] ChronicleClaimTypes =
    [
        "chronicleId",
        "chronicleIds",
        "chronicles",
        "chronicle_id",
        "chronicle_ids",
        "http://memorywell/chronicles",
    ];

    /// <summary>
    /// Parses a principal from arbitrary request headers. <paramref name="getHeader"/>
    /// returns the first value for a case-insensitive header name.
    /// </summary>
    public static AuthenticatedPrincipal? ParseFromHeaders(Func<string, string?> getHeader)
    {
        ArgumentNullException.ThrowIfNull(getHeader);

        var encoded = getHeader(ClientPrincipalHeader);
        if (!string.IsNullOrWhiteSpace(encoded))
        {
            var parsed = ParseEncoded(encoded);
            if (parsed is not null)
                return parsed;
        }

        var userId = getHeader(ClientPrincipalIdHeader);
        if (string.IsNullOrWhiteSpace(userId))
            return null;

        var name = getHeader(ClientPrincipalNameHeader) ?? userId;
        var idp = getHeader(ClientPrincipalIdpHeader) ?? "aad";
        return new AuthenticatedPrincipal(
            userId.Trim(),
            name.Trim(),
            new HashSet<MemoryWellRole>(),
            new HashSet<string>(StringComparer.Ordinal),
            new HashSet<string>(StringComparer.Ordinal),
            idp.Trim());
    }

    public static AuthenticatedPrincipal? ParseFromHeaderDictionary(
        IReadOnlyDictionary<string, string> headers)
    {
        ArgumentNullException.ThrowIfNull(headers);
        var normalized = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var pair in headers)
            normalized[pair.Key] = pair.Value;
        return ParseFromHeaders(name =>
            normalized.TryGetValue(name, out var value) ? value : null);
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

        string? userId = ReadString(root, "userId") ?? ReadString(root, "sub");
        string? userDetails = ReadString(root, "userDetails") ?? ReadString(root, "name");
        var identityProvider = ReadString(root, "identityProvider")
            ?? ReadString(root, "auth_typ")
            ?? "aad";

        var roles = new HashSet<MemoryWellRole>();
        var households = new HashSet<string>(StringComparer.Ordinal);
        var chronicles = new HashSet<string>(StringComparer.Ordinal);

        if (root.TryGetProperty("userRoles", out var userRoles) && userRoles.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in userRoles.EnumerateArray())
            {
                if (item.ValueKind == JsonValueKind.String)
                    AddRole(roles, item.GetString());
            }
        }

        if (root.TryGetProperty("claims", out var claims) && claims.ValueKind == JsonValueKind.Array)
        {
            foreach (var claim in claims.EnumerateArray())
            {
                if (claim.ValueKind != JsonValueKind.Object)
                    continue;
                var type = ReadString(claim, "typ") ?? ReadString(claim, "type");
                var value = ReadString(claim, "val") ?? ReadString(claim, "value");
                if (type is null || value is null)
                    continue;

                if (RoleClaimTypes.Contains(type, StringComparer.OrdinalIgnoreCase))
                    AddRole(roles, value);
                if (HouseholdClaimTypes.Contains(type, StringComparer.OrdinalIgnoreCase))
                    AddIds(households, value);
                if (ChronicleClaimTypes.Contains(type, StringComparer.OrdinalIgnoreCase))
                    AddIds(chronicles, value);
                if (type.Equals("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier", StringComparison.OrdinalIgnoreCase)
                    && string.IsNullOrWhiteSpace(userId))
                    userId = value;
                if (type.Equals("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name", StringComparison.OrdinalIgnoreCase)
                    && string.IsNullOrWhiteSpace(userDetails))
                    userDetails = value;
            }
        }

        // Also accept flat household/chronicle claims on the SWA-style payload.
        ReadIds(root, "householdId", households);
        ReadIds(root, "householdIds", households);
        ReadIds(root, "households", households);
        ReadIds(root, "chronicleId", chronicles);
        ReadIds(root, "chronicleIds", chronicles);
        ReadIds(root, "chronicles", chronicles);

        if (string.IsNullOrWhiteSpace(userId))
            return null;

        return new AuthenticatedPrincipal(
            userId.Trim(),
            string.IsNullOrWhiteSpace(userDetails) ? userId.Trim() : userDetails.Trim(),
            roles,
            households,
            chronicles,
            identityProvider,
            rawHeader);
    }

    /// <summary>
    /// Serializes a principal into the SWA-compatible base64 header shape so
    /// the API can propagate the authenticated identity to the BFF/functions.
    /// </summary>
    public static string Serialize(AuthenticatedPrincipal principal)
    {
        ArgumentNullException.ThrowIfNull(principal);
        var payload = new Dictionary<string, object?>
        {
            ["identityProvider"] = principal.IdentityProvider,
            ["userId"] = principal.UserId,
            ["userDetails"] = principal.UserDetails,
            ["userRoles"] = principal.Roles.Select(role => role.ToDisplayName()).ToArray(),
        };
        var claims = new List<Dictionary<string, string>>();
        foreach (var role in principal.Roles)
            claims.Add(new Dictionary<string, string> { ["typ"] = "roles", ["val"] = role.ToDisplayName() });
        foreach (var household in principal.HouseholdIds)
            claims.Add(new Dictionary<string, string> { ["typ"] = "householdId", ["val"] = household });
        foreach (var chronicle in principal.ChronicleIds)
            claims.Add(new Dictionary<string, string> { ["typ"] = "chronicleId", ["val"] = chronicle });
        payload["claims"] = claims;

        var json = JsonSerializer.SerializeToUtf8Bytes(payload);
        return Convert.ToBase64String(json);
    }

    private static string? ReadString(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

    private static void AddRole(HashSet<MemoryWellRole> roles, string? value)
    {
        if (MemoryWellRoleExtensions.Parse(value) is { } role)
            roles.Add(role);
    }

    private static void ReadIds(JsonElement source, string property, HashSet<string> target)
    {
        if (!source.TryGetProperty(property, out var value))
            return;
        switch (value.ValueKind)
        {
            case JsonValueKind.String:
                AddIds(target, value.GetString());
                break;
            case JsonValueKind.Array:
                foreach (var item in value.EnumerateArray())
                {
                    if (item.ValueKind == JsonValueKind.String)
                        AddIds(target, item.GetString());
                }
                break;
        }
    }

    private static void AddIds(HashSet<string> target, string? value)
    {
        if (string.IsNullOrWhiteSpace(value))
            return;
        var trimmed = value.Trim();
        if (trimmed.StartsWith('['))
        {
            try
            {
                using var document = JsonDocument.Parse(trimmed);
                if (document.RootElement.ValueKind == JsonValueKind.Array)
                {
                    foreach (var item in document.RootElement.EnumerateArray())
                    {
                        if (item.ValueKind == JsonValueKind.String && !string.IsNullOrWhiteSpace(item.GetString()))
                            target.Add(item.GetString()!.Trim());
                    }
                    return;
                }
            }
            catch (JsonException)
            {
                // Fall through to delimiter splitting; a non-JSON claim is still usable.
            }
        }

        foreach (var part in trimmed.Split([',', ';', ' '], StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
            target.Add(part);
    }
}
