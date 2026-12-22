using MemoryWell.Core.Security;
using MemoryWell.WebBff.Services;
using Newtonsoft.Json.Linq;

namespace MemoryWell.WebBff.Tests;

public sealed class BffReviewServiceTests
{
    private const string FlagId = "flag-1";
    private const string HouseholdId = "h1";
    private const string ContributorId = "contrib-1";
    private const string ChronicleId = "c1";

    private static AuthenticatedPrincipal Owner(string? householdId = HouseholdId) =>
        new(
            "owner-1",
            "Nana",
            new HashSet<MemoryWellRole> { MemoryWellRole.Owner },
            householdId is null ? new HashSet<string>() : new HashSet<string> { householdId },
            new HashSet<string>());

    private static async Task SeedAsync(
        IBffCosmosStore store,
        JObject? contributor = null,
        JObject? flag = null)
    {
        await store.UpsertAsync(
            "contributors",
            contributor ?? new JObject
            {
                ["id"] = ContributorId,
                ["householdId"] = HouseholdId,
                ["name"] = "June",
                ["displayAlias"] = new JObject
                {
                    [ChronicleId] = "Auntie",
                    ["c2"] = "Tia",
                },
            },
            CancellationToken.None);
        await store.UpsertAsync(
            "flags",
            flag ?? new JObject
            {
                ["id"] = FlagId,
                ["householdId"] = HouseholdId,
                ["chronicleId"] = ChronicleId,
                ["contributorId"] = ContributorId,
                ["type"] = "alias",
                ["status"] = "pending",
                ["requestedAlias"] = "Aunt",
                ["reason"] = "Alias change requested",
            },
            CancellationToken.None);
    }

    private static BffReviewService Service(IBffCosmosStore store) =>
        new(store, new BffAuthorizationService(store));

    [Fact]
    public async Task OwnerAppliesAliasAtomicallyAndReturnsUpdatedFlag()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(store);

        var result = await Service(store).ApplyAliasAsync(
            Owner(),
            FlagId,
            CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        var returned = JObject.Parse(result.Body);
        Assert.Equal("approved", returned["status"]?.Value<string>());
        Assert.Equal(FlagId, returned["id"]?.Value<string>());

        var contributor = await store.FindAsync("contributors", ContributorId, null, CancellationToken.None);
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Aunt", aliases[ChronicleId]?.Value<string>());
        Assert.Equal("Tia", aliases["c2"]?.Value<string>());

        var history = Assert.Single(
            await store.ListAsync(
                "aliasHistory",
                new Dictionary<string, string> { ["chronicleId"] = ChronicleId },
                CancellationToken.None));
        Assert.Equal("Auntie", history["previousAlias"]?.Value<string>());
        Assert.Equal("Aunt", history["newAlias"]?.Value<string>());
        Assert.Equal(FlagId, history["sourceFlagId"]?.Value<string>());
        Assert.Equal(HouseholdId, history["householdId"]?.Value<string>());
        Assert.Equal(ContributorId, history["contributorId"]?.Value<string>());

        var flag = await store.FindAsync("flags", FlagId, null, CancellationToken.None);
        Assert.Equal("approved", flag!["status"]?.Value<string>());
    }

    [Fact]
    public async Task LegacyStringAliasIsNormalisedAndPreservedAsFallback()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(
            store,
            contributor: new JObject
            {
                ["id"] = ContributorId,
                ["householdId"] = HouseholdId,
                ["displayAlias"] = "Auntie",
            });

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        var contributor = await store.FindAsync("contributors", ContributorId, null, CancellationToken.None);
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Auntie", aliases["*"]?.Value<string>());
        Assert.Equal("Aunt", aliases[ChronicleId]?.Value<string>());
        var history = Assert.Single(await store.ListAsync("aliasHistory", new Dictionary<string, string>(), CancellationToken.None));
        Assert.Equal("Auntie", history["previousAlias"]?.Value<string>());
    }

    [Fact]
    public async Task UnauthenticatedCallerIsRejected()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(store);

        var result = await Service(store).ApplyAliasAsync(null, FlagId, CancellationToken.None);

        Assert.Equal(401, result.StatusCode);
    }

    [Fact]
    public async Task NonOwnerAndOtherHouseholdOwnerAreForbiddenWithoutWrites()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(store);
        var contributor = new AuthenticatedPrincipal(
            "user-2",
            "Contributor",
            new HashSet<MemoryWellRole> { MemoryWellRole.FullContributor },
            new HashSet<string>(),
            new HashSet<string>());
        var otherOwner = Owner("h2");

        var nonOwner = await Service(store).ApplyAliasAsync(contributor, FlagId, CancellationToken.None);
        var wrongHousehold = await Service(store).ApplyAliasAsync(otherOwner, FlagId, CancellationToken.None);

        Assert.Equal(403, nonOwner.StatusCode);
        Assert.Equal(403, wrongHousehold.StatusCode);
        var storedContributor = await store.FindAsync("contributors", ContributorId, null, CancellationToken.None);
        Assert.Equal("Auntie", storedContributor?["displayAlias"]?[ChronicleId]?.Value<string>());
        var flag = await store.FindAsync("flags", FlagId, null, CancellationToken.None);
        Assert.Equal("pending", flag!["status"]?.Value<string>());
        Assert.Empty(await store.ListAsync("aliasHistory", new Dictionary<string, string>(), CancellationToken.None));
    }

    [Fact]
    public async Task MissingOrInvalidFlagIsRejected()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(store);
        var service = Service(store);

        var missing = await service.ApplyAliasAsync(Owner(), "missing", CancellationToken.None);

        await store.UpsertAsync(
            "flags",
            new JObject { ["id"] = "memory-flag", ["householdId"] = HouseholdId, ["type"] = "memory", ["status"] = "pending" },
            CancellationToken.None);
        var wrongType = await service.ApplyAliasAsync(Owner(), "memory-flag", CancellationToken.None);

        await store.UpsertAsync(
            "flags",
            new JObject { ["id"] = "dismissed-flag", ["householdId"] = HouseholdId, ["type"] = "alias", ["status"] = "dismissed" },
            CancellationToken.None);
        var dismissed = await service.ApplyAliasAsync(Owner(), "dismissed-flag", CancellationToken.None);

        await store.UpsertAsync(
            "flags",
            new JObject { ["id"] = "malformed", ["householdId"] = HouseholdId, ["type"] = "alias", ["status"] = "pending" },
            CancellationToken.None);
        var malformed = await service.ApplyAliasAsync(Owner(), "malformed", CancellationToken.None);

        Assert.Equal(404, missing.StatusCode);
        Assert.Equal(400, wrongType.StatusCode);
        Assert.Equal(409, dismissed.StatusCode);
        Assert.Equal(400, malformed.StatusCode);
    }

    [Fact]
    public async Task MissingContributorIsReportedWithoutPartialWrites()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(store);
        await store.DeleteAsync("contributors", ContributorId, HouseholdId, CancellationToken.None);

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(404, result.StatusCode);
        var flag = await store.FindAsync("flags", FlagId, null, CancellationToken.None);
        Assert.Equal("pending", flag!["status"]?.Value<string>());
        Assert.Empty(await store.ListAsync("aliasHistory", new Dictionary<string, string>(), CancellationToken.None));
    }

    [Fact]
    public async Task ApprovedFlagReturnsIdempotentlyWithoutWrites()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var existing = await inner.FindAsync("flags", FlagId, null, CancellationToken.None);
        existing!["status"] = "approved";
        await inner.UpsertAsync("flags", existing, CancellationToken.None);
        var store = new FaultStore(inner);

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        Assert.Empty(store.Upserts);
        Assert.Empty(store.Deletes);
    }

    [Fact]
    public async Task ConcurrentAppliesOnlyWriteOnce()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var store = new FaultStore(inner)
        {
            OnUpsert = async (entity, _) =>
            {
                if (entity == "contributors")
                    await Task.Delay(25);
            },
        };
        var service = Service(store);

        var results = await Task.WhenAll(
            service.ApplyAliasAsync(Owner(), FlagId, CancellationToken.None),
            service.ApplyAliasAsync(Owner(), FlagId, CancellationToken.None));

        Assert.All(results, result => Assert.Equal(200, result.StatusCode));
        Assert.Equal(3, store.Upserts.Count);
        Assert.Single(await inner.ListAsync("aliasHistory", new Dictionary<string, string>(), CancellationToken.None));
    }

    [Fact]
    public async Task ContributorWriteFailureLeavesNoChanges()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var failedOnce = false;
        var store = new FaultStore(inner)
        {
            UpsertFailure = (entity, _) =>
            {
                if (entity != "contributors" || failedOnce)
                    return null;
                failedOnce = true;
                return new InvalidOperationException("write failed");
            },
        };

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("no changes were kept", result.Body);
        await AssertOriginalStateAsync(inner);
        Assert.Single(store.Upserts);
        Assert.Empty(store.Deletes);
    }

    [Fact]
    public async Task HistoryWriteFailureRollsBackContributor()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var failedOnce = false;
        var store = new FaultStore(inner)
        {
            UpsertFailure = (entity, _) =>
            {
                if (entity != "aliasHistory" || failedOnce)
                    return null;
                failedOnce = true;
                return new InvalidOperationException("write failed");
            },
        };

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("no changes were kept", result.Body);
        await AssertOriginalStateAsync(inner);
        Assert.Equal(3, store.Upserts.Count);
        Assert.Empty(store.Deletes);
    }

    [Fact]
    public async Task FlagWriteFailureRollsBackContributorAndDeletesHistory()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var failedOnce = false;
        var store = new FaultStore(inner)
        {
            UpsertFailure = (entity, _) =>
            {
                if (entity != "flags" || failedOnce)
                    return null;
                failedOnce = true;
                return new InvalidOperationException("write failed");
            },
        };

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("no changes were kept", result.Body);
        await AssertOriginalStateAsync(inner);
        Assert.Contains(store.Deletes, item => item.Entity == "aliasHistory");
        Assert.Equal(4, store.Upserts.Count);
    }

    [Fact]
    public async Task RollbackRetriesTransientDeleteFailure()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var flagFailedOnce = false;
        var deleteFailedOnce = false;
        var store = new FaultStore(inner)
        {
            UpsertFailure = (entity, _) =>
            {
                if (entity != "flags" || flagFailedOnce)
                    return null;
                flagFailedOnce = true;
                return new InvalidOperationException("write failed");
            },
            DeleteFailure = (entity, _) =>
            {
                if (entity != "aliasHistory" || deleteFailedOnce)
                    return null;
                deleteFailedOnce = true;
                return new InvalidOperationException("transient delete failure");
            },
        };

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("no changes were kept", result.Body);
        await AssertOriginalStateAsync(inner);
        Assert.Equal(2, store.Deletes.Count(item => item.Entity == "aliasHistory"));
    }

    private static async Task AssertOriginalStateAsync(IBffCosmosStore store)
    {
        var contributor = await store.FindAsync("contributors", ContributorId, null, CancellationToken.None);
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Auntie", aliases[ChronicleId]?.Value<string>());
        Assert.Equal("Tia", aliases["c2"]?.Value<string>());
        var flag = await store.FindAsync("flags", FlagId, null, CancellationToken.None);
        Assert.Equal("pending", flag!["status"]?.Value<string>());
        Assert.Empty(await store.ListAsync("aliasHistory", new Dictionary<string, string>(), CancellationToken.None));
    }

    private sealed class FaultStore(InMemoryBffCosmosStore inner) : IBffCosmosStore
    {
        public bool IsConfigured => inner.IsConfigured;
        public List<(string Entity, string Id)> Upserts { get; } = [];
        public List<(string Entity, string Id)> Deletes { get; } = [];
        public Func<string, JObject, Exception?>? UpsertFailure { get; init; }
        public Func<string, string, Exception?>? DeleteFailure { get; init; }
        public Func<string, JObject, Task>? OnUpsert { get; init; }

        public Task<IReadOnlyList<JObject>> ListAsync(
            string entity,
            IReadOnlyDictionary<string, string> filters,
            CancellationToken cancellationToken) =>
            inner.ListAsync(entity, filters, cancellationToken);

        public Task<JObject?> FindAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken) =>
            inner.FindAsync(entity, id, partitionKey, cancellationToken);

        public async Task UpsertAsync(
            string entity,
            JObject document,
            CancellationToken cancellationToken)
        {
            Upserts.Add((entity, document["id"]?.Value<string>() ?? ""));
            if (OnUpsert is not null)
                await OnUpsert(entity, document);
            var failure = UpsertFailure?.Invoke(entity, document);
            if (failure is not null)
                throw failure;
            await inner.UpsertAsync(entity, document, cancellationToken);
        }

        public async Task DeleteAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken)
        {
            Deletes.Add((entity, id));
            var failure = DeleteFailure?.Invoke(entity, id);
            if (failure is not null)
                throw failure;
            await inner.DeleteAsync(entity, id, partitionKey, cancellationToken);
        }
    }
}
