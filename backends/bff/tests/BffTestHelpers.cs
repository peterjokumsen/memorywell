using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

internal static class BffTestHelpers
{
    public static AuthenticatedPrincipal Principal(
        string userId = "user-1",
        string displayName = "Nana",
        string identityProvider = "aad"
    ) => new(userId, displayName, identityProvider);

    public static async Task<JObject> SeedMembershipAsync(
        IBffCosmosStore store,
        string householdId,
        string userId,
        string role,
        string? contributorId = null,
        string? identityProvider = "aad"
    )
    {
        var document = new JObject
        {
            ["id"] = contributorId ?? $"contrib-{householdId}-{userId}",
            ["householdId"] = householdId,
            ["userId"] = userId,
            ["name"] = userId,
            ["role"] = role,
        };
        if (identityProvider is not null)
            document["identityProvider"] = identityProvider;
        await store.UpsertAsync("contributors", document, CancellationToken.None);
        return document;
    }

    public static async Task SeedBootstrapOwnerAsync(
        IBffCosmosStore store,
        string userId,
        string identityProvider = "aad",
        string status = "pending"
    )
    {
        await store.UpsertAsync(
            "instance",
            new JObject
            {
                ["id"] = "owner",
                ["identityProvider"] = identityProvider,
                ["userId"] = userId,
                ["status"] = status,
            },
            CancellationToken.None
        );
    }
}
