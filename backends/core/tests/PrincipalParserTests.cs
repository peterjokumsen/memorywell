using System.Text;
using System.Text.Json;
using MemoryWell.Core.Security;

namespace MemoryWell.Core.Tests;

public sealed class PrincipalParserTests
{
    private static readonly string[] AuthenticatedOwnerRoles = ["authenticated", "Owner"];
    private static readonly string[] OwnerRole = ["Owner"];
    private static readonly string[] HouseholdScopeIds = ["h1", "h2"];
    private static readonly string[] ChronicleScopeIds = ["c1", "c2"];
    private static readonly object[] MixedRoleValues = ["authenticated", "Observer", 42];

    [Fact]
    public void ParsesStaticWebAppClientPrincipal()
    {
        var encoded = Encode(new
        {
            identityProvider = "aad",
            userId = "user-1",
            userDetails = "alice@example.com",
            userRoles = AuthenticatedOwnerRoles,
        });

        var principal = PrincipalParser.ParseEncoded(encoded);

        Assert.NotNull(principal);
        Assert.Equal("user-1", principal!.UserId);
        Assert.Equal("alice@example.com", principal.UserDetails);
        Assert.Equal(MemoryWellRole.Owner, principal.PrimaryRole);
    }

    [Fact]
    public void ParsesEasyAuthClaimsAndScopeClaims()
    {
        var encoded = Encode(new
        {
            auth_typ = "aad",
            claims = new[]
            {
                new { typ = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier", val = "user-2" },
                new { typ = "name", val = "Bob" },
                new { typ = "roles", val = "Full Contributor" },
                new { typ = "householdId", val = "h1,h2" },
                new { typ = "chronicleId", val = "[\"c1\"]" },
            },
        });

        var principal = PrincipalParser.ParseEncoded(encoded);

        Assert.NotNull(principal);
        Assert.Equal("user-2", principal!.UserId);
        Assert.True(principal.HasRole(MemoryWellRole.FullContributor));
        Assert.Contains("h1", principal.HouseholdIds);
        Assert.Contains("h2", principal.HouseholdIds);
        Assert.Contains("c1", principal.ChronicleIds);
        Assert.True(principal.CanContribute);
        Assert.False(principal.IsOwner);
    }

    [Fact]
    public void ParsesFlatScopeArraysAndHeaderDictionary()
    {
        var encoded = Encode(new
        {
            userId = "user-4",
            userDetails = "Dana",
            userRoles = MixedRoleValues,
            households = HouseholdScopeIds,
            chronicleIds = ChronicleScopeIds,
        });

        var principal = PrincipalParser.ParseFromHeaderDictionary(
            new Dictionary<string, string> { [PrincipalParser.ClientPrincipalHeader] = encoded });

        Assert.NotNull(principal);
        Assert.Equal("user-4", principal!.UserId);
        Assert.Equal(new HashSet<string> { "h1", "h2" }, principal.HouseholdIds);
        Assert.Equal(new HashSet<string> { "c1", "c2" }, principal.ChronicleIds);
    }

    [Fact]
    public void ParsesNameClaimsMalformedScopeJsonAndFlatStringScopes()
    {
        var encoded = Encode(new
        {
            claims = new[]
            {
                new { typ = "nameidentifier", val = "ignored" },
                new { typ = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier", val = "user-5" },
                new { typ = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name", val = "Erin" },
                new { typ = "roles", val = "Owner" },
                new { typ = "householdId", val = "[not-json" },
            },
            chronicles = "c1;c2",
        });

        var principal = PrincipalParser.ParseEncoded(encoded);

        Assert.NotNull(principal);
        Assert.Equal("user-5", principal!.UserId);
        Assert.Equal("Erin", principal.UserDetails);
        Assert.Contains("c1", principal.ChronicleIds);
        Assert.Contains("c2", principal.ChronicleIds);
        Assert.Empty(principal.HouseholdIds);
        Assert.True(principal.IsOwner);
    }

    [Fact]
    public void MissingOrMalformedHeadersReturnNull()
    {
        Assert.Null(PrincipalParser.ParseFromHeaders(_ => null));
        Assert.Null(PrincipalParser.ParseEncoded("not-base64"));
        Assert.Null(PrincipalParser.ParseEncoded(Convert.ToBase64String("not json"u8.ToArray())));
        Assert.Null(PrincipalParser.ParseFromHeaders(name =>
            name == PrincipalParser.ClientPrincipalIdHeader ? "user-1" : null));
        Assert.Null(PrincipalParser.ParseEncoded(Encode(new
        {
            userId = "user\nforged",
            userDetails = "Alice",
            userRoles = OwnerRole,
        })));
    }

    [Fact]
    public void SerializesRoundTrippablePrincipalHeader()
    {
        var principal = new AuthenticatedPrincipal(
            "user-3",
            "Carol",
            new HashSet<MemoryWellRole> { MemoryWellRole.FullContributor },
            new HashSet<string> { "h1" },
            new HashSet<string> { "c1" });

        var parsed = PrincipalParser.ParseEncoded(PrincipalParser.Serialize(principal));

        Assert.NotNull(parsed);
        Assert.Equal(principal.UserId, parsed!.UserId);
        Assert.Equal(principal.UserDetails, parsed.UserDetails);
        Assert.Equal(principal.Roles, parsed.Roles);
        Assert.Equal(principal.HouseholdIds, parsed.HouseholdIds);
        Assert.Equal(principal.ChronicleIds, parsed.ChronicleIds);
    }

    [Fact]
    public void CorsPolicyRejectsWildcardsAndUsesExplicitOrigins()
    {
        var settings = CorsPolicySettings.FromValue("https://app.example/, http://localhost:4200");
        Assert.True(settings.IsAllowed("https://app.example"));
        Assert.True(settings.IsAllowed("http://localhost:4200"));
        Assert.False(settings.IsAllowed("https://evil.example"));

        Assert.Throws<InvalidOperationException>(() => CorsPolicySettings.FromValue("*"));
        Assert.Throws<InvalidOperationException>(() =>
            CorsPolicySettings.FromValue("https://*.example.com"));
    }

    private static string Encode(object value) =>
        Convert.ToBase64String(JsonSerializer.SerializeToUtf8Bytes(value));
}
