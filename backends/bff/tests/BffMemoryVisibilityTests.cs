using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffMemoryVisibilityTests
{
    private static AuthenticatedPrincipal Principal(string userId) =>
        BffTestHelpers.Principal(userId, userId);

    private static async Task<InMemoryBffCosmosStore> SeedAsync()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c1",
                ["householdId"] = "h1",
                ["name"] = "Mila",
            },
            CancellationToken.None
        );
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h1",
            "owner-1",
            "Owner",
            "contrib-owner-1"
        );
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h1",
            "owner-2",
            "Owner",
            "contrib-owner-2"
        );
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h1",
            "user-2",
            "Full Contributor",
            "contrib-user-2"
        );
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h1",
            "observer-1",
            "Observer",
            "contrib-observer-1"
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "public-other-owner",
                ["householdId"] = "h1",
                ["chronicleId"] = "c1",
                ["contributorId"] = "owner-2",
                ["text"] = "Public",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "private-other-owner",
                ["householdId"] = "h1",
                ["chronicleId"] = "c1",
                ["contributorId"] = "owner-2",
                ["text"] = "Secret owner",
                ["isPrivate"] = true,
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "private-contributor",
                ["householdId"] = "h1",
                ["chronicleId"] = "c1",
                ["contributorId"] = "user-2",
                ["text"] = "Contributor private",
                ["isPrivate"] = true,
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "private-self",
                ["householdId"] = "h1",
                ["chronicleId"] = "c1",
                ["contributorId"] = "owner-1",
                ["text"] = "My private",
                ["isPrivate"] = true,
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "public-contributor",
                ["householdId"] = "h1",
                ["chronicleId"] = "c1",
                ["contributorId"] = "user-2",
                ["text"] = "Contributor public",
            },
            CancellationToken.None
        );
        return store;
    }

    private static async Task<string[]> VisibleIdsAsync(
        AuthenticatedPrincipal principal,
        InMemoryBffCosmosStore store
    )
    {
        var service = new BffCrudService(store);
        var result = await service.CollectionAsync(
            principal,
            "memories",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1" },
            null,
            CancellationToken.None
        );
        Assert.Equal(200, result.StatusCode);
        return JArray
            .Parse(result.Body)
            .Select(document => document["id"]!.Value<string>()!)
            .OrderBy(id => id, StringComparer.Ordinal)
            .ToArray();
    }

    [Fact]
    public async Task OwnerSeesAllExceptAnotherOwnersPrivateMemory()
    {
        var store = await SeedAsync();
        var visible = await VisibleIdsAsync(Principal("owner-1"), store);

        Assert.Equal(
            ["private-contributor", "private-self", "public-contributor", "public-other-owner"],
            visible
        );
    }

    [Fact]
    public async Task ContributorSeesOnlyOwnMemoriesAndObserverSeesNonPrivateMemories()
    {
        var store = await SeedAsync();

        var contributor = await VisibleIdsAsync(Principal("user-2"), store);
        var observer = await VisibleIdsAsync(Principal("observer-1"), store);

        Assert.Equal(["private-contributor", "public-contributor"], contributor);
        Assert.Equal(["public-contributor", "public-other-owner"], observer);
    }

    [Fact]
    public async Task OnlyOwnersCanMarkMemoriesPrivate()
    {
        var store = await SeedAsync();
        var service = new BffCrudService(store);

        var denied = await service.ItemAsync(
            Principal("user-2"),
            "memories",
            "public-contributor",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["isPrivate"] = true },
            CancellationToken.None
        );
        var allowed = await service.ItemAsync(
            Principal("owner-1"),
            "memories",
            "public-contributor",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["isPrivate"] = true },
            CancellationToken.None
        );

        Assert.Equal(403, denied.StatusCode);
        Assert.Equal(200, allowed.StatusCode);
        Assert.True(JObject.Parse(allowed.Body)["isPrivate"]?.Value<bool>());
    }

    [Fact]
    public async Task ItemPatchAuthorizesHouseholdAndSnakeCasePrivacyChanges()
    {
        var store = await SeedAsync();
        var service = new BffCrudService(store);

        var allowed = await service.ItemAsync(
            Principal("owner-1"),
            "memories",
            "public-contributor",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["is_private"] = true, ["householdId"] = "h1" },
            CancellationToken.None
        );
        var denied = await service.ItemAsync(
            Principal("user-2"),
            "memories",
            "public-contributor",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h1" },
            CancellationToken.None
        );

        Assert.Equal(200, allowed.StatusCode);
        Assert.True(JObject.Parse(allowed.Body)["isPrivate"]?.Value<bool>());
        Assert.Equal(403, denied.StatusCode);
    }

    [Fact]
    public void MemoryVisibilityRulesMatchDocumentedRoles()
    {
        Assert.True(
            MemoryVisibility.CanView(true, MemoryWellRole.Owner, false, authorIsOwner: false)
        );
        Assert.False(
            MemoryVisibility.CanView(true, MemoryWellRole.Owner, false, authorIsOwner: true)
        );
        Assert.True(
            MemoryVisibility.CanView(true, MemoryWellRole.Owner, true, authorIsOwner: true)
        );
        Assert.True(MemoryVisibility.CanView(true, MemoryWellRole.FullContributor, true));
        Assert.False(MemoryVisibility.CanView(true, MemoryWellRole.FullContributor, false));
        Assert.False(MemoryVisibility.CanView(true, MemoryWellRole.Observer, false));
        Assert.True(MemoryVisibility.CanView(false, MemoryWellRole.Observer, false));
    }

    [Fact]
    public async Task HouseholdMemoryQueryScopesSupportsPagingAndRejectsInvalidLimits()
    {
        var store = await SeedAsync();
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c2",
                ["householdId"] = "h1",
                ["name"] = "Theo",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c3",
                ["householdId"] = "h2",
                ["name"] = "Other",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "m-older",
                ["householdId"] = "h1",
                ["chronicleId"] = "c2",
                ["contributorId"] = "owner-1",
                ["text"] = "Older",
                ["date"] = "2026-11-01",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "m-mid",
                ["householdId"] = "h1",
                ["chronicleId"] = "c2",
                ["contributorId"] = "owner-1",
                ["text"] = "Mid",
                ["date"] = "2026-12-01",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "m-newer",
                ["householdId"] = "h1",
                ["chronicleId"] = "c2",
                ["contributorId"] = "owner-1",
                ["text"] = "Newer",
                ["date"] = "2026-12-15",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "m-other-house",
                ["householdId"] = "h2",
                ["chronicleId"] = "c3",
                ["contributorId"] = "owner-1",
                ["text"] = "Other house",
                ["date"] = "2026-12-20",
            },
            CancellationToken.None
        );
        var service = new BffCrudService(store);

        var results = await service.CollectionAsync(
            Principal("owner-1"),
            "memories",
            "GET",
            new Dictionary<string, string>
            {
                ["householdId"] = "h1",
                ["limit"] = "2",
                ["offset"] = "1",
                ["since"] = "2026-10-01",
            },
            null,
            CancellationToken.None
        );
        var invalid = await service.CollectionAsync(
            Principal("owner-1"),
            "memories",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1", ["limit"] = "0" },
            null,
            CancellationToken.None
        );

        Assert.Equal(200, results.StatusCode);
        var ids = JArray
            .Parse(results.Body)
            .Select(item => item["id"]?.Value<string>() ?? "")
            .ToArray();
        Assert.DoesNotContain("m-other-house", ids);
        Assert.Equal(["m-mid", "m-older"], ids);
        Assert.Equal(400, invalid.StatusCode);
    }
}
