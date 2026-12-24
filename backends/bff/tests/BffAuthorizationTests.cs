using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffAuthorizationTests
{
    private static readonly string[] LegacyRoles = ["Owner"];

    private static AuthenticatedPrincipal Principal(string userId = "user-1") =>
        BffTestHelpers.Principal(userId);

    private static async Task<InMemoryBffCosmosStore> StoreWithMembershipAsync(
        string householdId = "h1",
        string userId = "user-1",
        string role = "Owner",
        string? contributorId = null,
        string? identityProvider = "aad"
    )
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedMembershipAsync(
            store,
            householdId,
            userId,
            role,
            contributorId,
            identityProvider
        );
        return store;
    }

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
            CancellationToken.None
        );

        Assert.Equal(401, result.StatusCode);
    }

    [Fact]
    public async Task ObserverCanReadButCannotWrite()
    {
        var store = await StoreWithMembershipAsync(role: "Observer");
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
        var service = new BffCrudService(store);
        var observer = Principal();

        var read = await service.CollectionAsync(
            observer,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1" },
            null,
            CancellationToken.None
        );
        var write = await service.CollectionAsync(
            observer,
            "chronicles",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h1", ["name"] = "No" },
            CancellationToken.None
        );

        Assert.Equal(200, read.StatusCode);
        Assert.Equal(403, write.StatusCode);
    }

    [Fact]
    public async Task ContributorCanCreateMemoriesButCannotManageCircleOrFlags()
    {
        var store = await StoreWithMembershipAsync(role: "Full Contributor");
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
        var service = new BffCrudService(
            store,
            new BffAuthorizationService(store),
            new TestMemoryWriter(store)
        );
        var contributor = Principal();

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
            CancellationToken.None
        );
        var contributorCreate = await service.CollectionAsync(
            contributor,
            "contributors",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h1", ["name"] = "Someone" },
            CancellationToken.None
        );
        var flags = await service.CollectionAsync(
            contributor,
            "flags",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1" },
            null,
            CancellationToken.None
        );

        Assert.Equal(201, memory.StatusCode);
        Assert.Equal(403, contributorCreate.StatusCode);
        Assert.Equal(403, flags.StatusCode);
    }

    [Fact]
    public async Task HouseholdMembershipPreventsCrossHouseholdAccess()
    {
        var store = await StoreWithMembershipAsync("h1", "owner-1", "Owner");
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c2",
                ["householdId"] = "h2",
                ["name"] = "Other",
            },
            CancellationToken.None
        );
        var service = new BffCrudService(store);
        var ownerOfH1 = Principal("owner-1");

        var readOther = await service.CollectionAsync(
            ownerOfH1,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h2" },
            null,
            CancellationToken.None
        );
        var createOther = await service.CollectionAsync(
            ownerOfH1,
            "chronicles",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h2", ["name"] = "No" },
            CancellationToken.None
        );

        Assert.Equal(403, readOther.StatusCode);
        Assert.Equal(403, createOther.StatusCode);
    }

    [Fact]
    public async Task MembershipScopePreventsCrossHouseholdChronicleMemoryAccess()
    {
        var store = await StoreWithMembershipAsync("h1", "owner-1", "Owner");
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
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c2",
                ["householdId"] = "h2",
                ["name"] = "Other",
            },
            CancellationToken.None
        );
        var service = new BffCrudService(
            store,
            new BffAuthorizationService(store),
            new TestMemoryWriter(store)
        );
        var ownerOfH1 = Principal("owner-1");

        var allowed = await service.CollectionAsync(
            ownerOfH1,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["chronicleId"] = "c1",
                ["contributorId"] = "owner-1",
                ["text"] = "Allowed",
            },
            CancellationToken.None
        );
        var wrongChronicle = await service.CollectionAsync(
            ownerOfH1,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["chronicleId"] = "c2",
                ["contributorId"] = "owner-1",
                ["text"] = "Denied",
            },
            CancellationToken.None
        );
        var wrongChronicleRead = await service.CollectionAsync(
            ownerOfH1,
            "memories",
            "GET",
            new Dictionary<string, string> { ["chronicleId"] = "c2" },
            null,
            CancellationToken.None
        );

        Assert.Equal(201, allowed.StatusCode);
        Assert.Equal(403, wrongChronicle.StatusCode);
        Assert.Equal(403, wrongChronicleRead.StatusCode);
    }

    [Fact]
    public async Task MemoryCreateFailsClosedWithoutConfiguredWriter()
    {
        var store = await StoreWithMembershipAsync();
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
        var service = new BffCrudService(store, new BffAuthorizationService(store));

        var result = await service.CollectionAsync(
            Principal(),
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["chronicleId"] = "c1",
                ["contributorId"] = "user-1",
                ["text"] = "No writer",
            },
            CancellationToken.None
        );

        Assert.Equal(503, result.StatusCode);
        Assert.Empty(
            await store.ListAsync(
                "memories",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
    }

    [Fact]
    public async Task MembershipLookupCannotSpanHouseholdsWhenTargetHouseholdIsUnknown()
    {
        var store = await StoreWithMembershipAsync("h2", "user-1", "Full Contributor");
        var service = new BffCrudService(store);

        var result = await service.CollectionAsync(
            Principal(),
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["chronicleId"] = "missing-chronicle", ["text"] = "Hi" },
            CancellationToken.None
        );

        Assert.Equal(403, result.StatusCode);
    }

    [Fact]
    public async Task ContributorMembershipDocumentResolvesRoleForBoundHousehold()
    {
        var store = await StoreWithMembershipAsync(role: "Full Contributor");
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
        var service = new BffCrudService(
            store,
            new BffAuthorizationService(store),
            new TestMemoryWriter(store)
        );
        var principal = Principal();

        var memory = await service.CollectionAsync(
            principal,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["chronicleId"] = "c1",
                ["contributorId"] = "user-1",
                ["text"] = "Hi",
            },
            CancellationToken.None
        );
        var householdWrite = await service.CollectionAsync(
            principal,
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Not allowed" },
            CancellationToken.None
        );

        Assert.Equal(201, memory.StatusCode);
        Assert.Equal(403, householdWrite.StatusCode);
    }

    [Fact]
    public async Task LegacyPrincipalClaimsAndScopesDoNotGrantProductAccess()
    {
        var store = await StoreWithMembershipAsync("h1", "owner-2", "Owner");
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
        var encoded = Convert.ToBase64String(
            System.Text.Json.JsonSerializer.SerializeToUtf8Bytes(
                new
                {
                    identityProvider = "aad",
                    userId = "user-1",
                    userDetails = "Nana",
                    userRoles = LegacyRoles,
                    claims = new[]
                    {
                        new { typ = "roles", val = "Owner" },
                        new { typ = "householdId", val = "h1" },
                    },
                }
            )
        );
        var claimedPrincipal = PrincipalParser.ParseEncoded(encoded)!;
        var service = new BffCrudService(store);

        var households = await service.CollectionAsync(
            claimedPrincipal,
            "households",
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None
        );
        var chronicles = await service.CollectionAsync(
            claimedPrincipal,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1" },
            null,
            CancellationToken.None
        );

        Assert.Equal(200, households.StatusCode);
        Assert.Empty(JArray.Parse(households.Body));
        Assert.Equal(403, chronicles.StatusCode);
    }

    [Fact]
    public async Task MembershipMatchesOnlyStoredVerifiedUserIdAndProvider()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "legacy-email-only",
                ["householdId"] = "h1",
                ["email"] = "nana@example.com",
                ["contact"] = "nana@example.com",
                ["role"] = "Owner",
            },
            CancellationToken.None
        );
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h1",
            "user-1",
            "Observer",
            "provider-mismatch",
            "github"
        );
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
        var service = new BffCrudService(store);
        var principal = BffTestHelpers.Principal("user-1", "nana@example.com", "aad");

        var read = await service.CollectionAsync(
            principal,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1" },
            null,
            CancellationToken.None
        );

        Assert.Equal(403, read.StatusCode);

        await store.DeleteAsync("contributors", "provider-mismatch", "h1", CancellationToken.None);
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h1",
            "user-1",
            "Observer",
            "provider-match",
            "aad"
        );
        var allowed = await service.CollectionAsync(
            principal,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "h1" },
            null,
            CancellationToken.None
        );
        Assert.Equal(200, allowed.StatusCode);
    }
}
