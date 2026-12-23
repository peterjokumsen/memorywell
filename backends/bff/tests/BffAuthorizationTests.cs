using MemoryWell.Core.Security;
using MemoryWell.Bff.Services;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffAuthorizationTests
{
    private static AuthenticatedPrincipal Principal(
        params string[] roles) =>
        new(
            "user-1",
            "Nana",
            roles.Select(role => MemoryWellRoleExtensions.Parse(role)!.Value).ToHashSet(),
            new HashSet<string>(),
            new HashSet<string>());

    private static AuthenticatedPrincipal ScopedPrincipal(
        string userId,
        string householdId,
        params string[] roles) =>
        new(
            userId,
            userId,
            roles.Select(role => MemoryWellRoleExtensions.Parse(role)!.Value).ToHashSet(),
            new HashSet<string> { householdId },
            new HashSet<string>());

    [Fact]
    public async Task MissingPrincipalIsRejected()
    {
        var service = new BffCrudService(new InMemoryBffCosmosStore());

        var result = await service.CollectionAsync(
            null,
            "households",
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None);

        Assert.Equal(401, result.StatusCode);
    }

    [Fact]
    public async Task ObserverCanReadButCannotWrite()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c1", ["householdId"] = "h1", ["name"] = "Mila" },
            CancellationToken.None);
        var service = new BffCrudService(store);
        var observer = Principal("Observer");

        var read = await service.CollectionAsync(
            observer,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1" },
            null,
            CancellationToken.None);
        var write = await service.CollectionAsync(
            observer,
            "chronicles",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h1", ["name"] = "No" },
            CancellationToken.None);

        Assert.Equal(200, read.StatusCode);
        Assert.Equal(403, write.StatusCode);
    }

    [Fact]
    public async Task ContributorCanCreateMemoriesButCannotManageCircleOrFlags()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c1", ["householdId"] = "h1", ["name"] = "Mila" },
            CancellationToken.None);
        var service = new BffCrudService(store, new BffAuthorizationService(store), new TestMemoryWriter(store));
        var contributor = Principal("Full Contributor");

        var memory = await service.CollectionAsync(
            contributor,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["chronicleId"] = "c1",
                ["contributorId"] = "user-1",
                ["text"] = "A memory",
            },
            CancellationToken.None);
        var contributorCreate = await service.CollectionAsync(
            contributor,
            "contributors",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h1", ["name"] = "Someone" },
            CancellationToken.None);
        var flags = await service.CollectionAsync(
            contributor,
            "flags",
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None);

        Assert.Equal(201, memory.StatusCode);
        Assert.Equal(403, contributorCreate.StatusCode);
        Assert.Equal(403, flags.StatusCode);
    }

    [Fact]
    public async Task HouseholdScopePreventsCrossHouseholdAccess()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c2", ["householdId"] = "h2", ["name"] = "Other" },
            CancellationToken.None);
        var service = new BffCrudService(store);
        var ownerOfH1 = ScopedPrincipal("owner-1", "h1", "Owner");

        var readOther = await service.CollectionAsync(
            ownerOfH1,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h2" },
            null,
            CancellationToken.None);
        var createOther = await service.CollectionAsync(
            ownerOfH1,
            "chronicles",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h2", ["name"] = "No" },
            CancellationToken.None);

        Assert.Equal(403, readOther.StatusCode);
        Assert.Equal(403, createOther.StatusCode);
    }

    [Fact]
    public async Task ChronicleScopeClaimPreventsCrossChronicleMemoryAccess()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c1", ["householdId"] = "h1", ["name"] = "Mila" },
            CancellationToken.None);
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c2", ["householdId"] = "h1", ["name"] = "Other" },
            CancellationToken.None);
        var service = new BffCrudService(store, new BffAuthorizationService(store), new TestMemoryWriter(store));
        var scopedOwner = new AuthenticatedPrincipal(
            "owner-1",
            "Nana",
            new HashSet<MemoryWellRole> { MemoryWellRole.Owner },
            new HashSet<string> { "h1" },
            new HashSet<string> { "c1" });

        var allowed = await service.CollectionAsync(
            scopedOwner,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["chronicleId"] = "c1", ["contributorId"] = "owner-1", ["text"] = "Allowed" },
            CancellationToken.None);
        var wrongChronicle = await service.CollectionAsync(
            scopedOwner,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["chronicleId"] = "c2", ["contributorId"] = "owner-1", ["text"] = "Denied" },
            CancellationToken.None);
        var wrongChronicleRead = await service.CollectionAsync(
            scopedOwner,
            "memories",
            "GET",
            new Dictionary<string, string> { ["chronicleId"] = "c2" },
            null,
            CancellationToken.None);

        Assert.Equal(201, allowed.StatusCode);
        Assert.Equal(403, wrongChronicle.StatusCode);
        Assert.Equal(403, wrongChronicleRead.StatusCode);
    }

    [Fact]
    public async Task MemoryCreateFailsClosedWithoutConfiguredWriter()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c1", ["householdId"] = "h1", ["name"] = "Mila" },
            CancellationToken.None);
        var service = new BffCrudService(store, new BffAuthorizationService(store));

        var result = await service.CollectionAsync(
            Principal("Owner"),
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["chronicleId"] = "c1", ["contributorId"] = "user-1", ["text"] = "No writer" },
            CancellationToken.None);

        Assert.Equal(503, result.StatusCode);
        Assert.Empty(await store.ListAsync("memories", new Dictionary<string, string>(), CancellationToken.None));
    }

    [Fact]
    public async Task MembershipLookupCannotSpanHouseholdsWhenTargetHouseholdIsUnknown()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-h2",
                ["householdId"] = "h2",
                ["userId"] = "user-1",
                ["role"] = "Full Contributor",
            },
            CancellationToken.None);
        var service = new BffCrudService(store);
        var principal = new AuthenticatedPrincipal(
            "user-1",
            "Nana",
            new HashSet<MemoryWellRole>(),
            new HashSet<string>(),
            new HashSet<string>());

        var result = await service.CollectionAsync(
            principal,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["chronicleId"] = "missing-chronicle", ["text"] = "Hi" },
            CancellationToken.None);

        Assert.Equal(403, result.StatusCode);
    }

    [Fact]
    public async Task ContributorMembershipDocumentResolvesRoleForBoundHousehold()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["userId"] = "user-1",
                ["role"] = "Full Contributor",
            },
            CancellationToken.None);
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c1", ["householdId"] = "h1", ["name"] = "Mila" },
            CancellationToken.None);
        var service = new BffCrudService(store, new BffAuthorizationService(store), new TestMemoryWriter(store));
        var principal = new AuthenticatedPrincipal(
            "user-1",
            "Nana",
            new HashSet<MemoryWellRole>(),
            new HashSet<string>(),
            new HashSet<string>());

        var memory = await service.CollectionAsync(
            principal,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["chronicleId"] = "c1", ["contributorId"] = "user-1", ["text"] = "Hi" },
            CancellationToken.None);
        var householdWrite = await service.CollectionAsync(
            principal,
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Not allowed" },
            CancellationToken.None);

        Assert.Equal(201, memory.StatusCode);
        Assert.Equal(403, householdWrite.StatusCode);
    }
}
