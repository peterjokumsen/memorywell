using System.Text;
using System.Text.Json;
using MemoryWell.Core.Security;

namespace MemoryWell.Core.Tests;

public sealed class PrincipalParserTests
{
    private static readonly string[] LegacyRoles = ["authenticated", "Owner"];
    private static readonly string[] HouseholdScopes = ["h1", "h2"];
    private static readonly string[] ChronicleScopes = ["c1", "c2"];

    [Fact]
    public void ParsesStaticWebAppIdentityAndIgnoresLegacyRoles()
    {
        var encoded = Encode(
            new
            {
                identityProvider = "aad",
                userId = "user-1",
                userDetails = "alice@example.com",
                userRoles = LegacyRoles,
            }
        );

        var principal = PrincipalParser.ParseEncoded(encoded);

        Assert.NotNull(principal);
        Assert.Equal("user-1", principal!.UserId);
        Assert.Equal("alice@example.com", principal.UserDetails);
        Assert.Equal("aad", principal.IdentityProvider);
        Assert.DoesNotContain("Owner", principal.ToString(), StringComparison.Ordinal);
    }

    [Fact]
    public void ParsesEasyAuthIdentityClaimsAndIgnoresRoleAndScopeClaims()
    {
        var encoded = Encode(
            new
            {
                auth_typ = "aad",
                claims = new[]
                {
                    new
                    {
                        typ = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier",
                        val = "user-2",
                    },
                    new { typ = "name", val = "Bob" },
                    new { typ = "roles", val = "Owner" },
                    new { typ = "householdId", val = "h1,h2" },
                    new { typ = "chronicleId", val = "[\"c1\"]" },
                },
            }
        );

        var principal = PrincipalParser.ParseEncoded(encoded);

        Assert.NotNull(principal);
        Assert.Equal("user-2", principal!.UserId);
        Assert.Equal("Bob", principal.UserDetails);
        Assert.Equal("aad", principal.IdentityProvider);
        Assert.Equal(
            ["IdentityProvider", "RawPrincipalHeader", "UserDetails", "UserId"],
            typeof(AuthenticatedPrincipal).GetProperties().Select(property => property.Name).Order()
        );
    }

    [Fact]
    public void ParsesFlatScopesAreIgnoredAndHeaderDictionaryWorks()
    {
        var encoded = Encode(
            new
            {
                userId = "user-4",
                userDetails = "Dana",
                userRoles = LegacyRoles,
                households = HouseholdScopes,
                chronicleIds = ChronicleScopes,
            }
        );

        var principal = PrincipalParser.ParseFromHeaderDictionary(
            new Dictionary<string, string> { [PrincipalParser.ClientPrincipalHeader] = encoded }
        );

        Assert.NotNull(principal);
        Assert.Equal("user-4", principal!.UserId);
        Assert.Equal("Dana", principal.UserDetails);
        Assert.Equal("aad", principal.IdentityProvider);
    }

    [Fact]
    public void ParsesNameClaimsWithoutTrustingLegacyScopeJson()
    {
        var encoded = Encode(
            new
            {
                claims = new[]
                {
                    new { typ = "nameidentifier", val = "ignored" },
                    new
                    {
                        typ = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier",
                        val = "user-5",
                    },
                    new
                    {
                        typ = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
                        val = "Erin",
                    },
                    new { typ = "roles", val = "Owner" },
                    new { typ = "householdId", val = "[not-json" },
                },
                chronicles = "c1;c2",
            }
        );

        var principal = PrincipalParser.ParseEncoded(encoded);

        Assert.NotNull(principal);
        Assert.Equal("user-5", principal!.UserId);
        Assert.Equal("Erin", principal.UserDetails);
    }

    [Fact]
    public void MissingOrMalformedHeadersReturnNull()
    {
        Assert.Null(PrincipalParser.ParseFromHeaders(_ => null));
        Assert.Null(PrincipalParser.ParseEncoded("not-base64"));
        Assert.Null(PrincipalParser.ParseEncoded(Convert.ToBase64String("not json"u8.ToArray())));
        Assert.Null(
            PrincipalParser.ParseFromHeaders(name =>
                name == PrincipalParser.ClientPrincipalIdHeader ? "user-1" : null
            )
        );
        Assert.Null(
            PrincipalParser.ParseEncoded(
                Encode(
                    new
                    {
                        userId = "user\nforged",
                        userDetails = "Alice",
                        userRoles = LegacyRoles,
                    }
                )
            )
        );
    }

    [Fact]
    public void SerializesRoundTrippableIdentityOnlyHeader()
    {
        var principal = new AuthenticatedPrincipal("user-3", "Carol", "github");

        var serialized = PrincipalParser.Serialize(principal);
        var parsed = PrincipalParser.ParseEncoded(serialized);

        Assert.NotNull(parsed);
        Assert.Equal(principal.UserId, parsed!.UserId);
        Assert.Equal(principal.UserDetails, parsed.UserDetails);
        Assert.Equal(principal.IdentityProvider, parsed.IdentityProvider);
        var decoded = Encoding.UTF8.GetString(Convert.FromBase64String(serialized));
        Assert.DoesNotContain("role", decoded, StringComparison.OrdinalIgnoreCase);
        Assert.DoesNotContain("household", decoded, StringComparison.OrdinalIgnoreCase);
        Assert.DoesNotContain("chronicle", decoded, StringComparison.OrdinalIgnoreCase);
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
            CorsPolicySettings.FromValue("https://*.example.com")
        );
    }

    private static string Encode(object value) =>
        Convert.ToBase64String(JsonSerializer.SerializeToUtf8Bytes(value));
}
