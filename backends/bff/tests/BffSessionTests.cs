using MemoryWell.Bff.Services;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffSessionTests
{
    private static BffSessionService Session(
        BffAuthorizationService? authorization = null,
        IBffCosmosStore? store = null
    )
    {
        var cosmos = store ?? new InMemoryBffCosmosStore();
        return new BffSessionService(
            authorization ?? new BffAuthorizationService(cosmos),
            new BffInstanceOwnerService(cosmos),
            cosmos
        );
    }

    private static JObject Json(BffResult result) => JObject.Parse(result.Body);

    [Fact]
    public async Task FreshAuthenticatedIdentityWithoutBootstrapIsUnassigned()
    {
        var store = new InMemoryBffCosmosStore();
        var response = await Session(store: store)
            .GetAsync(BffTestHelpers.Principal("new-user"), CancellationToken.None);

        Assert.Equal(200, response.StatusCode);
        var body = Json(response);
        Assert.Equal("unassigned", body["status"]?.Value<string>());
        Assert.False(body["canInitializeHousehold"]?.Value<bool>());
        Assert.Empty((JArray)body["memberships"]!);
    }

    [Fact]
    public async Task PendingBootstrapForVerifiedIdentityReportsSetupRequired()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(store, "owner-1");
        var service = Session(store: store);

        var owner = await service.GetAsync(
            BffTestHelpers.Principal("owner-1"),
            CancellationToken.None
        );
        var providerMismatch = await service.GetAsync(
            BffTestHelpers.Principal("owner-1", "Nana", "github"),
            CancellationToken.None
        );
        var userMismatch = await service.GetAsync(
            BffTestHelpers.Principal("owner-2"),
            CancellationToken.None
        );

        Assert.Equal("setup_required", Json(owner)["status"]?.Value<string>());
        Assert.True(Json(owner)["canInitializeHousehold"]?.Value<bool>());
        Assert.Equal("unassigned", Json(providerMismatch)["status"]?.Value<string>());
        Assert.False(Json(providerMismatch)["canInitializeHousehold"]?.Value<bool>());
        Assert.Equal("unassigned", Json(userMismatch)["status"]?.Value<string>());
    }

    [Fact]
    public async Task FirstHouseholdCreationConsumesBootstrapAndCreatesOwnerMembership()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(store, "owner-1");
        var owner = BffTestHelpers.Principal("owner-1");
        var crud = new BffCrudService(store);

        var created = await crud.CollectionAsync(
            owner,
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Family" },
            CancellationToken.None
        );

        Assert.Equal(201, created.StatusCode);
        var household = Json(created);
        var householdId = household["id"]?.Value<string>();
        Assert.False(string.IsNullOrWhiteSpace(householdId));

        var ownerRecord = await store.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("claimed", ownerRecord!["status"]?.Value<string>());
        Assert.Equal(householdId, ownerRecord["householdId"]?.Value<string>());
        Assert.False(string.IsNullOrWhiteSpace(ownerRecord["contributorId"]?.Value<string>()));

        var session = Json(await Session(store: store).GetAsync(owner, CancellationToken.None));
        Assert.Equal("ready", session["status"]?.Value<string>());
        Assert.False(session["canInitializeHousehold"]?.Value<bool>());
        var membership = Assert.Single((JArray)session["memberships"]!);
        Assert.Equal(householdId, membership["householdId"]?.Value<string>());
        Assert.Equal("Owner", membership["role"]?.Value<string>());

        var second = await crud.CollectionAsync(
            owner,
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Second" },
            CancellationToken.None
        );
        var other = await crud.CollectionAsync(
            BffTestHelpers.Principal("other-user"),
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Other" },
            CancellationToken.None
        );

        Assert.Equal(409, second.StatusCode);
        Assert.Equal(403, other.StatusCode);
        Assert.Single(
            await store.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        Assert.Single(
            await store.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
    }

    [Fact]
    public async Task WrongIdentityCannotConsumeBootstrapOrCreateHousehold()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(store, "owner-1");
        var crud = new BffCrudService(store);

        var result = await crud.CollectionAsync(
            BffTestHelpers.Principal("other-user"),
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Taken" },
            CancellationToken.None
        );

        Assert.Equal(403, result.StatusCode);
        Assert.Empty(
            await store.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        Assert.Empty(
            await store.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        var ownerRecord = await store.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("pending", ownerRecord!["status"]?.Value<string>());
    }

    [Fact]
    public async Task ExistingHouseholdStateIsPreservedAndNeverOverwritten()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "households",
            new JObject { ["id"] = "existing-house", ["name"] = "Existing" },
            CancellationToken.None
        );
        await BffTestHelpers.SeedMembershipAsync(store, "existing-house", "owner-1", "Owner");
        await BffTestHelpers.SeedBootstrapOwnerAsync(store, "owner-1");
        var crud = new BffCrudService(store);

        var result = await crud.CollectionAsync(
            BffTestHelpers.Principal("owner-1"),
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Replacement" },
            CancellationToken.None
        );

        Assert.Equal(409, result.StatusCode);
        var households = await store.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None
        );
        var existing = Assert.Single(households);
        Assert.Equal("existing-house", existing["id"]?.Value<string>());
        Assert.Equal("Existing", existing["name"]?.Value<string>());
        var ownerRecord = await store.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("pending", ownerRecord!["status"]?.Value<string>());
        Assert.Single(
            await store.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
    }

    [Fact]
    public async Task ConcurrentBootstrapAttemptsCreateOnlyOneHousehold()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(store, "owner-1");
        var owner = BffTestHelpers.Principal("owner-1");

        var results = await Task.WhenAll(
            new BffCrudService(store).CollectionAsync(
                owner,
                "households",
                "POST",
                new Dictionary<string, string>(),
                new JObject { ["name"] = "First" },
                CancellationToken.None
            ),
            new BffCrudService(store).CollectionAsync(
                owner,
                "households",
                "POST",
                new Dictionary<string, string>(),
                new JObject { ["name"] = "Second" },
                CancellationToken.None
            )
        );

        Assert.Single(results, result => result.StatusCode == 201);
        Assert.Single(results, result => result.StatusCode == 409);
        Assert.Single(
            await store.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        Assert.Single(
            await store.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
    }

    [Fact]
    public async Task FailedHouseholdWriteRollsBackAndRestoresPendingBootstrap()
    {
        var inner = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(inner, "owner-1");
        var store = new FailingStore(inner, failContributorUpsert: true);
        var result = await new BffCrudService(store).CollectionAsync(
            BffTestHelpers.Principal("owner-1"),
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Family" },
            CancellationToken.None
        );

        Assert.Equal(500, result.StatusCode);
        Assert.Empty(
            await inner.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        Assert.Empty(
            await inner.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        var ownerRecord = await inner.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("pending", ownerRecord!["status"]?.Value<string>());
    }

    [Fact]
    public async Task AmbiguousMembershipsAreExcludedFromSession()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedMembershipAsync(store, "h1", "user-1", "Observer", "one");
        await BffTestHelpers.SeedMembershipAsync(store, "h1", "user-1", "Owner", "two");
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h2",
            "user-1",
            "Full Contributor",
            "three"
        );

        var body = Json(
            await Session(store: store)
                .GetAsync(BffTestHelpers.Principal("user-1"), CancellationToken.None)
        );

        var membership = Assert.Single((JArray)body["memberships"]!);
        Assert.Equal("h2", membership["householdId"]?.Value<string>());
        Assert.Equal("Full Contributor", membership["role"]?.Value<string>());
    }

    [Fact]
    public async Task SessionRejectsUnauthenticatedPrincipal()
    {
        var result = await Session().GetAsync(null, CancellationToken.None);

        Assert.Equal(401, result.StatusCode);
    }

    private sealed class FailingStore(
        InMemoryBffCosmosStore inner,
        bool failContributorUpsert = false
    ) : IBffCosmosStore
    {
        public bool IsConfigured => inner.IsConfigured;

        public Task<IReadOnlyList<JObject>> ListAsync(
            string entity,
            IReadOnlyDictionary<string, string> filters,
            CancellationToken cancellationToken
        ) => inner.ListAsync(entity, filters, cancellationToken);

        public Task<JObject?> FindAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        ) => inner.FindAsync(entity, id, partitionKey, cancellationToken);

        public Task UpsertAsync(
            string entity,
            JObject document,
            CancellationToken cancellationToken
        )
        {
            if (failContributorUpsert && entity == "contributors")
                return Task.FromException(
                    new InvalidOperationException("contributor write failed")
                );
            return inner.UpsertAsync(entity, document, cancellationToken);
        }

        public Task<BffVersionedDocument?> FindVersionedAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        ) => inner.FindVersionedAsync(entity, id, partitionKey, cancellationToken);

        public Task<BffVersionedDocument?> ReplaceIfVersionAsync(
            string entity,
            JObject document,
            string expectedVersion,
            CancellationToken cancellationToken
        ) => inner.ReplaceIfVersionAsync(entity, document, expectedVersion, cancellationToken);

        public Task DeleteAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        ) => inner.DeleteAsync(entity, id, partitionKey, cancellationToken);
    }
}
