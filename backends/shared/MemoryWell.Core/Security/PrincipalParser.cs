using System.Text.Json;

namespace MemoryWell.Core.Security;

/// <summary>
/// Parses the headers written by Azure Static Web Apps / App Service Easy Auth
/// into a domain principal. Both the SWA client-principal shape
/// (<c>{userId,userDetails,userRoles}</c>) and the Easy Auth claim shape
/// (<c>{claims:[{typ,val}]}</c>) are accepted. The header is unsigned and is
/// only trusted when edge authentication (SWA/Easy Auth/Container Apps)
/// overwrites client-supplied values.
/// </summary>
public static class PrincipalParser
{
    public const string ClientPrincipalHeader = "x-ms-client-principal";
    public const string ClientPrincipalIdHeader = "x-ms-client-principal-id";
    public const string ClientPrincipalNameHeader = "x-ms-client-principal-name";
    public const string ClientPrincipalIdpHeader = "x-ms-client-principal-idp";

#pragma warning disable S5332 // Claim type identifiers use the standard http:// XML namespace URIs.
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

    private const string NameIdentifierClaimType =
        "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier";
    private const string NameClaimType =
        "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name";
#pragma warning restore S5332

    private sealed class PrincipalAccumulator
    {
        public string? UserId { get; set; }
        public string? UserDetails { get; set; }
        public string IdentityProvider { get; set; } = "aad";
        public HashSet<MemoryWellRole> Roles { get; } = [];
        public HashSet<string> Households { get; } = new(StringComparer.Ordinal);
        public HashSet<string> Chronicles { get; } = new(StringComparer.Ordinal);
    }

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

        var accumulator = new PrincipalAccumulator
        {
            UserId = ReadString(root, "userId") ?? ReadString(root, "sub"),
            UserDetails = ReadString(root, "userDetails") ?? ReadString(root, "name"),
            IdentityProvider = ReadString(root, "identityProvider")
                ?? ReadString(root, "auth_typ")
                ?? "aad",
        };
        ApplyUserRoles(root, accumulator);
        ApplyClaims(root, accumulator);
        ApplyFlatScopes(root, accumulator);

        if (string.IsNullOrWhiteSpace(accumulator.UserId)
            || HasHeaderInjection(accumulator.UserId)
            || HasHeaderInjection(accumulator.UserDetails)
            || HasHeaderInjection(accumulator.IdentityProvider))
        {
            return null;
        }

        return new AuthenticatedPrincipal(
            accumulator.UserId.Trim(),
            string.IsNullOrWhiteSpace(accumulator.UserDetails)
                ? accumulator.UserId.Trim()
                : accumulator.UserDetails.Trim(),
            accumulator.Roles,
            accumulator.Households,
            accumulator.Chronicles,
            accumulator.IdentityProvider,
            rawHeader);
    }

    private static void ApplyUserRoles(JsonElement root, PrincipalAccumulator accumulator)
    {
        if (!root.TryGetProperty("userRoles", out var userRoles)
            || userRoles.ValueKind != JsonValueKind.Array)
        {
            return;
        }

        foreach (var item in userRoles.EnumerateArray())
        {
            if (item.ValueKind == JsonValueKind.String)
                AddRole(accumulator.Roles, item.GetString());
        }
    }

    private static void ApplyClaims(JsonElement root, PrincipalAccumulator accumulator)
    {
        if (!root.TryGetProperty("claims", out var claims)
            || claims.ValueKind != JsonValueKind.Array)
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
            ApplyClaim(accumulator, type, value);
        }
    }

    private static void ApplyClaim(PrincipalAccumulator accumulator, string type, string value)
    {
        if (RoleClaimTypes.Contains(type, StringComparer.OrdinalIgnoreCase))
        {
            AddRole(accumulator.Roles, value);
        }
        else if (HouseholdClaimTypes.Contains(type, StringComparer.OrdinalIgnoreCase))
        {
            AddIds(accumulator.Households, value);
        }
        else if (ChronicleClaimTypes.Contains(type, StringComparer.OrdinalIgnoreCase))
        {
            AddIds(accumulator.Chronicles, value);
        }
        else if (type.Equals(NameIdentifierClaimType, StringComparison.OrdinalIgnoreCase)
            && string.IsNullOrWhiteSpace(accumulator.UserId))
        {
            accumulator.UserId = value;
        }
        else if (type.Equals(NameClaimType, StringComparison.OrdinalIgnoreCase)
            && string.IsNullOrWhiteSpace(accumulator.UserDetails))
        {
            accumulator.UserDetails = value;
        }
    }

    private static void ApplyFlatScopes(JsonElement root, PrincipalAccumulator accumulator)
    {
        ReadIds(root, "householdId", accumulator.Households);
        ReadIds(root, "householdIds", accumulator.Households);
        ReadIds(root, "households", accumulator.Households);
        ReadIds(root, "chronicleId", accumulator.Chronicles);
        ReadIds(root, "chronicleIds", accumulator.Chronicles);
        ReadIds(root, "chronicles", accumulator.Chronicles);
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

    private static bool HasHeaderInjection(string? value) =>
        value is not null && (value.Contains('\r') || value.Contains('\n'));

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
                return;
            }
        }

        foreach (var part in trimmed.Split([',', ';', ' '], StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
            target.Add(part);
    }
}
