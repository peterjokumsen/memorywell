using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffReviewServiceTests
{
    private const string FlagId = "flag-1";
    private const string HouseholdId = "h1";
    private const string ContributorId = "contrib-1";
    private const string ChronicleId = "c1";

    private static AuthenticatedPrincipal Owner(string userId = "owner-1") =>
        BffTestHelpers.Principal(userId);

    private static async Task SeedAsync(
        InMemoryBffCosmosStore store,
        JObject? contributor = null,
        JObject? flag = null
    )
    {
        await BffTestHelpers.SeedMembershipAsync(
            store,
            HouseholdId,
            "owner-1",
            "Owner",
            "owner-membership-1"
        );
        await BffTestHelpers.SeedMembershipAsync(
            store,
            HouseholdId,
            "user-2",
            "Full Contributor",
            "user-2-membership"
        );
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = ChronicleId,
                ["householdId"] = HouseholdId,
                ["name"] = "Mila",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "contributors",
            contributor
                ?? new JObject
                {
                    ["id"] = ContributorId,
                    ["householdId"] = HouseholdId,
                    ["name"] = "June",
                    ["displayAlias"] = new JObject { [ChronicleId] = "Auntie", ["c2"] = "Tia" },
                },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "flags",
            flag
                ?? new JObject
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
            CancellationToken.None
        );
    }

    private static BffReviewService Service(IBffCosmosStore store) =>
        new(store, new BffAuthorizationService(store));

    [Fact]
    public async Task OwnerAppliesAliasAtomicallyAndReturnsUpdatedFlag()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(store);

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        var returned = JObject.Parse(result.Body);
        Assert.Equal("approved", returned["status"]?.Value<string>());
        Assert.Equal(FlagId, returned["id"]?.Value<string>());

        var contributor = await store.FindAsync(
            "contributors",
            ContributorId,
            null,
            CancellationToken.None
        );
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Aunt", aliases[ChronicleId]?.Value<string>());
        Assert.Equal("Tia", aliases["c2"]?.Value<string>());

        var history = Assert.Single(
            await store.ListAsync(
                "aliasHistory",
                new Dictionary<string, string> { ["chronicleId"] = ChronicleId },
                CancellationToken.None
            )
        );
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
            }
        );

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        var contributor = await store.FindAsync(
            "contributors",
            ContributorId,
            null,
            CancellationToken.None
        );
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Auntie", aliases["*"]?.Value<string>());
        Assert.Equal("Aunt", aliases[ChronicleId]?.Value<string>());
        var history = Assert.Single(
            await store.ListAsync(
                "aliasHistory",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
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
        var contributor = BffTestHelpers.Principal("user-2", "Contributor");
        var otherOwner = Owner("other-owner");

        var nonOwner = await Service(store)
            .ApplyAliasAsync(contributor, FlagId, CancellationToken.None);
        var wrongHousehold = await Service(store)
            .ApplyAliasAsync(otherOwner, FlagId, CancellationToken.None);

        Assert.Equal(403, nonOwner.StatusCode);
        Assert.Equal(403, wrongHousehold.StatusCode);
        var storedContributor = await store.FindAsync(
            "contributors",
            ContributorId,
            null,
            CancellationToken.None
        );
        Assert.Equal("Auntie", storedContributor?["displayAlias"]?[ChronicleId]?.Value<string>());
        var flag = await store.FindAsync("flags", FlagId, null, CancellationToken.None);
        Assert.Equal("pending", flag!["status"]?.Value<string>());
        Assert.Empty(
            await store.ListAsync(
                "aliasHistory",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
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
            new JObject
            {
                ["id"] = "memory-flag",
                ["householdId"] = HouseholdId,
                ["type"] = "memory",
                ["status"] = "pending",
            },
            CancellationToken.None
        );
        var wrongType = await service.ApplyAliasAsync(
            Owner(),
            "memory-flag",
            CancellationToken.None
        );

        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = "dismissed-flag",
                ["householdId"] = HouseholdId,
                ["type"] = "alias",
                ["status"] = "dismissed",
            },
            CancellationToken.None
        );
        var dismissed = await service.ApplyAliasAsync(
            Owner(),
            "dismissed-flag",
            CancellationToken.None
        );

        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = "malformed",
                ["householdId"] = HouseholdId,
                ["type"] = "alias",
                ["status"] = "pending",
            },
            CancellationToken.None
        );
        var malformed = await service.ApplyAliasAsync(Owner(), "malformed", CancellationToken.None);

        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = "missing-chronicle",
                ["householdId"] = HouseholdId,
                ["contributorId"] = ContributorId,
                ["type"] = "alias",
                ["status"] = "pending",
                ["requestedAlias"] = "Aunt",
            },
            CancellationToken.None
        );
        var missingChronicle = await service.ApplyAliasAsync(
            Owner(),
            "missing-chronicle",
            CancellationToken.None
        );

        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = "missing-requested",
                ["householdId"] = HouseholdId,
                ["contributorId"] = ContributorId,
                ["chronicleId"] = ChronicleId,
                ["type"] = "alias",
                ["status"] = "pending",
            },
            CancellationToken.None
        );
        var missingRequested = await service.ApplyAliasAsync(
            Owner(),
            "missing-requested",
            CancellationToken.None
        );

        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = "missing-household",
                ["contributorId"] = ContributorId,
                ["chronicleId"] = "unknown-chronicle",
                ["type"] = "alias",
                ["status"] = "pending",
                ["requestedAlias"] = "Aunt",
            },
            CancellationToken.None
        );
        var missingHousehold = await service.ApplyAliasAsync(
            Owner(),
            "missing-household",
            CancellationToken.None
        );

        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = "missing-household-and-chronicle",
                ["contributorId"] = ContributorId,
                ["type"] = "alias",
                ["status"] = "pending",
                ["requestedAlias"] = "Aunt",
            },
            CancellationToken.None
        );
        var missingHouseholdAndChronicle = await service.ApplyAliasAsync(
            Owner(),
            "missing-household-and-chronicle",
            CancellationToken.None
        );

        Assert.Equal(404, missing.StatusCode);
        Assert.Equal(400, wrongType.StatusCode);
        Assert.Equal(409, dismissed.StatusCode);
        Assert.Equal(400, malformed.StatusCode);
        Assert.Equal(400, missingChronicle.StatusCode);
        Assert.Equal(400, missingRequested.StatusCode);
        Assert.Equal(403, missingHousehold.StatusCode);
        Assert.Equal(403, missingHouseholdAndChronicle.StatusCode);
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
        Assert.Empty(
            await store.ListAsync(
                "aliasHistory",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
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
            service.ApplyAliasAsync(Owner(), FlagId, CancellationToken.None)
        );

        Assert.All(results, result => Assert.Equal(200, result.StatusCode));
        Assert.Equal(3, store.Upserts.Count);
        Assert.Single(
            await inner.ListAsync(
                "aliasHistory",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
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

    [Fact]
    public async Task UnconfiguredStoreReturnsServiceUnavailable()
    {
        var service = Service(new InMemoryCosmosStore { IsConfigured = false });

        var result = await service.ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(503, result.StatusCode);
    }

    [Fact]
    public async Task MissingFlagIdIsRejected()
    {
        var store = new InMemoryBffCosmosStore();

        var result = await Service(store).ApplyAliasAsync(Owner(), " ", CancellationToken.None);

        Assert.Equal(400, result.StatusCode);
    }

    [Fact]
    public async Task ResolvesHouseholdFromChronicleWhenFlagOmitsIt()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = ChronicleId,
                ["householdId"] = HouseholdId,
                ["name"] = "Mila",
            },
            CancellationToken.None
        );
        await SeedAsync(
            store,
            flag: new JObject
            {
                ["id"] = FlagId,
                ["chronicleId"] = ChronicleId,
                ["contributorId"] = ContributorId,
                ["type"] = "alias",
                ["status"] = "pending",
                ["requestedAlias"] = "Aunt",
            }
        );

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        var history = Assert.Single(
            await store.ListAsync(
                "aliasHistory",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        Assert.Equal(HouseholdId, history["householdId"]?.Value<string>());
    }

    [Fact]
    public async Task ContributorWithoutDisplayAliasStartsCanonicalMap()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(
            store,
            contributor: new JObject { ["id"] = ContributorId, ["householdId"] = HouseholdId }
        );

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        var contributor = await store.FindAsync(
            "contributors",
            ContributorId,
            null,
            CancellationToken.None
        );
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Aunt", aliases[ChronicleId]?.Value<string>());
        Assert.Single(aliases.Properties());
    }

    [Fact]
    public async Task NonStringDisplayAliasValuesAreIgnored()
    {
        var store = new InMemoryBffCosmosStore();
        await SeedAsync(
            store,
            contributor: new JObject
            {
                ["id"] = ContributorId,
                ["householdId"] = HouseholdId,
                ["displayAlias"] = new JObject { [ChronicleId] = "Auntie", ["invalid"] = 42 },
            }
        );

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        var contributor = await store.FindAsync(
            "contributors",
            ContributorId,
            null,
            CancellationToken.None
        );
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Aunt", aliases[ChronicleId]?.Value<string>());
        Assert.Null(aliases["invalid"]);
    }

    [Theory]
    [InlineData("approved", 200)]
    [InlineData("dismissed", 409)]
    [InlineData("changed-contributor", 409)]
    [InlineData("missing", 404)]
    [InlineData("missing-requested-alias", 400)]
    public async Task ReloadAfterLockRevalidatesFlag(string mutation, int expectedStatus)
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var flagFinds = 0;
        var store = new FaultStore(inner)
        {
            OnFind = async (entity, id) =>
            {
                if (entity != "flags")
                    return;
                flagFinds++;
                if (flagFinds != 2)
                    return;
                if (mutation == "missing")
                {
                    await inner.DeleteAsync("flags", id, null, CancellationToken.None);
                    return;
                }

                var flag = await inner.FindAsync("flags", id, null, CancellationToken.None);
                switch (mutation)
                {
                    case "approved":
                        flag!["status"] = "approved";
                        break;
                    case "dismissed":
                        flag!["status"] = "dismissed";
                        break;
                    case "changed-contributor":
                        flag!["contributorId"] = "other-contributor";
                        break;
                    case "missing-requested-alias":
                        flag!["requestedAlias"] = "";
                        break;
                }

                await inner.UpsertAsync("flags", flag!, CancellationToken.None);
            },
        };

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(expectedStatus, result.StatusCode);
        Assert.Empty(store.Upserts);
    }

    [Fact]
    public async Task CancellationDuringWriteRollsBack()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        using var source = new CancellationTokenSource();
        var store = new FaultStore(inner)
        {
            OnUpsert = (entity, _) =>
            {
                if (entity == "flags")
                {
                    source.Cancel();
                    throw new OperationCanceledException(source.Token);
                }

                return Task.CompletedTask;
            },
        };

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            Service(store).ApplyAliasAsync(Owner(), FlagId, source.Token)
        );

        await AssertOriginalStateAsync(inner);
    }

    [Fact]
    public async Task ReportsIncompleteRollbackWhenRestoreFails()
    {
        var inner = new InMemoryBffCosmosStore();
        await SeedAsync(inner);
        var store = new FaultStore(inner)
        {
            UpsertFailure = (entity, document) =>
            {
                if (entity == "flags")
                    return new InvalidOperationException("flag failure");
                if (
                    entity == "contributors"
                    && document["displayAlias"]?[ChronicleId]?.Value<string>() == "Auntie"
                )
                {
                    return new InvalidOperationException("restore failure");
                }

                return null;
            },
        };

        var result = await Service(store).ApplyAliasAsync(Owner(), FlagId, CancellationToken.None);

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("rollback incomplete", result.Body);
        Assert.Equal(4, store.Upserts.Count(item => item.Entity == "contributors"));
    }

    [Fact]
    public async Task DefaultStoreDeleteSoftDeletesWhenNotOverridden()
    {
        IBffCosmosStore store = new DefaultDeleteStore();
        await store.UpsertAsync(
            "aliasHistory",
            new JObject { ["id"] = "history-1", ["chronicleId"] = ChronicleId },
            CancellationToken.None
        );

        await store.DeleteAsync("aliasHistory", "history-1", ChronicleId, CancellationToken.None);
        await store.DeleteAsync("aliasHistory", "missing", ChronicleId, CancellationToken.None);

        var deleted = await store.FindAsync(
            "aliasHistory",
            "history-1",
            ChronicleId,
            CancellationToken.None
        );
        Assert.True(deleted!["isDeleted"]?.Value<bool>());
        Assert.False(string.IsNullOrWhiteSpace(deleted["deletedAt"]?.Value<string>()));
    }

    private static async Task AssertOriginalStateAsync(InMemoryBffCosmosStore store)
    {
        var contributor = await store.FindAsync(
            "contributors",
            ContributorId,
            null,
            CancellationToken.None
        );
        var aliases = (JObject)contributor!["displayAlias"]!;
        Assert.Equal("Auntie", aliases[ChronicleId]?.Value<string>());
        Assert.Equal("Tia", aliases["c2"]?.Value<string>());
        var flag = await store.FindAsync("flags", FlagId, null, CancellationToken.None);
        Assert.Equal("pending", flag!["status"]?.Value<string>());
        Assert.Empty(
            await store.ListAsync(
                "aliasHistory",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
    }

    private sealed class FaultStore(InMemoryBffCosmosStore inner) : IBffCosmosStore
    {
        public bool IsConfigured => inner.IsConfigured;
        public List<(string Entity, string Id)> Upserts { get; } = [];
        public List<(string Entity, string Id)> Deletes { get; } = [];
        public Func<string, JObject, Exception?>? UpsertFailure { get; init; }
        public Func<string, string, Exception?>? DeleteFailure { get; init; }
        public Func<string, JObject, Task>? OnUpsert { get; init; }
        public Func<string, string, Task>? OnFind { get; init; }

        public Task<IReadOnlyList<JObject>> ListAsync(
            string entity,
            IReadOnlyDictionary<string, string> filters,
            CancellationToken cancellationToken
        ) => inner.ListAsync(entity, filters, cancellationToken);

        public async Task<JObject?> FindAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        )
        {
            if (OnFind is not null)
                await OnFind(entity, id);
            return await inner.FindAsync(entity, id, partitionKey, cancellationToken);
        }

        public async Task UpsertAsync(
            string entity,
            JObject document,
            CancellationToken cancellationToken
        )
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
            CancellationToken cancellationToken
        )
        {
            Deletes.Add((entity, id));
            var failure = DeleteFailure?.Invoke(entity, id);
            if (failure is not null)
                throw failure;
            await inner.DeleteAsync(entity, id, partitionKey, cancellationToken);
        }
    }

    private sealed class DefaultDeleteStore : IBffCosmosStore
    {
        private readonly Dictionary<string, List<JObject>> _items = new(StringComparer.Ordinal);

        public bool IsConfigured => true;

        public Task<IReadOnlyList<JObject>> ListAsync(
            string entity,
            IReadOnlyDictionary<string, string> filters,
            CancellationToken cancellationToken
        ) =>
            Task.FromResult<IReadOnlyList<JObject>>(
                _items
                    .GetValueOrDefault(entity, [])
                    .Select(item => (JObject)item.DeepClone())
                    .ToArray()
            );

        public Task<JObject?> FindAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        )
        {
            var item = _items
                .GetValueOrDefault(entity, [])
                .FirstOrDefault(candidate => candidate["id"]?.Value<string>() == id);
            return Task.FromResult(item is null ? null : (JObject)item.DeepClone());
        }

        public Task UpsertAsync(
            string entity,
            JObject document,
            CancellationToken cancellationToken
        )
        {
            if (!_items.TryGetValue(entity, out var items))
                _items[entity] = items = [];
            var id = document["id"]?.Value<string>();
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (index >= 0)
                items[index] = (JObject)document.DeepClone();
            else
                items.Add((JObject)document.DeepClone());
            return Task.CompletedTask;
        }
    }
}
