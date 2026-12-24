using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffSetupFencingTests
{
    private static async Task<(InMemoryBffCosmosStore Inner, ScriptedStore Store)> PendingStoreAsync()
    {
        var inner = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(inner, "owner-1");
        return (inner, new ScriptedStore(inner));
    }

    private static Task<BffResult> CreateHouseholdAsync(BffCrudService service) =>
        service.CollectionAsync(
            BffTestHelpers.Principal("owner-1"),
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Family" },
            CancellationToken.None);

    [Fact]
    public async Task StaleSetupAfterRecoveryWritesNothingAndPreservesRecoveredData()
    {
        var (inner, store) = await PendingStoreAsync();
        var recovered = false;
        store.OnReplaceVersion = async (entity, document, expectedVersion, cancellationToken) =>
        {
            var replaced = await inner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken);
            if (!recovered
                && entity == "instance"
                && document["status"]?.Value<string>() == "initializing")
            {
                recovered = true;
                var current = await inner.FindVersionedAsync("instance", "owner", "owner", cancellationToken);
                Assert.NotNull(current);
                var recoveredOwner = (JObject)current!.Document.DeepClone();
                recoveredOwner["userId"] = "recovered-owner";
                recoveredOwner["status"] = "initializing";
                recoveredOwner["claimToken"] = "recovery-claim";
                recoveredOwner["claimStartedAt"] = "2026-12-24T12:00:00.000000Z";
                recoveredOwner["claimMode"] = "repair";
                Assert.NotNull(await inner.ReplaceIfVersionAsync(
                    "instance",
                    recoveredOwner,
                    current.Version,
                    cancellationToken));
                await inner.UpsertAsync(
                    "households",
                    new JObject { ["id"] = "recovered-household", ["name"] = "Recovered" },
                    cancellationToken);
                await inner.UpsertAsync(
                    "contributors",
                    new JObject
                    {
                        ["id"] = "recovered-contributor",
                        ["householdId"] = "recovered-household",
                        ["userId"] = "recovered-owner",
                        ["identityProvider"] = "aad",
                        ["role"] = "Owner",
                    },
                    cancellationToken);
            }
            return replaced;
        };

        var result = await CreateHouseholdAsync(new BffCrudService(store));

        Assert.NotEqual(201, result.StatusCode);
        Assert.Empty(store.DeletedVersions);
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("recovered-owner", owner!["userId"]?.Value<string>());
        Assert.Equal("recovery-claim", owner["claimToken"]?.Value<string>());
        var households = await inner.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None);
        var household = Assert.Single(households);
        Assert.Equal("recovered-household", household["id"]?.Value<string>());
        var contributors = await inner.ListAsync(
            "contributors",
            new Dictionary<string, string>(),
            CancellationToken.None);
        Assert.Contains(contributors, item => item["id"]?.Value<string>() == "recovered-contributor");
    }

    [Fact]
    public async Task StartCommitWithLostResponseReconcilesAsStarted()
    {
        var (inner, store) = await PendingStoreAsync();
        store.OnReplaceVersion = async (entity, document, expectedVersion, cancellationToken) =>
        {
            var replaced = await inner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken);
            if (entity == "instance" && document["status"]?.Value<string>() == "initializing")
                throw new TimeoutException("start response lost");
            return replaced;
        };
        var owners = new BffInstanceOwnerService(store);

        var start = await owners.TryStartInitializationAsync(
            BffTestHelpers.Principal("owner-1"),
            CancellationToken.None);

        Assert.True(start.Started);
        Assert.False(string.IsNullOrWhiteSpace(start.OwnerVersion));
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("initializing", owner!["status"]?.Value<string>());
        Assert.Equal(start.ClaimToken, owner["claimToken"]?.Value<string>());
    }

    [Fact]
    public async Task CommittedCompletionWithLostResponseReturnsSuccessWithoutCompensation()
    {
        var (inner, store) = await PendingStoreAsync();
        store.OnReplaceVersion = async (entity, document, expectedVersion, cancellationToken) =>
        {
            var replaced = await inner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken);
            if (entity == "instance" && document["status"]?.Value<string>() == "claimed")
                throw new TimeoutException("response lost after commit");
            return replaced;
        };

        var result = await CreateHouseholdAsync(new BffCrudService(store));

        Assert.Equal(201, result.StatusCode);
        Assert.Empty(store.DeletedVersions);
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("claimed", owner!["status"]?.Value<string>());
        Assert.False(string.IsNullOrWhiteSpace(owner["householdId"]?.Value<string>()));
        var households = await inner.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None);
        var household = Assert.Single(households);
        var response = JObject.Parse(result.Body);
        Assert.Equal(household["id"]?.Value<string>(), response["id"]?.Value<string>());
        Assert.Null(response["setupOperationId"]);
        Assert.Null(response["setupOwnerVersion"]);
    }

    [Fact]
    public async Task AmbiguousHouseholdOrContributorCommitConvergesWithoutDeletingValidData()
    {
        foreach (var ambiguousEntity in new[] { "households", "contributors" })
        {
            var (inner, store) = await PendingStoreAsync();
            var injected = false;
            store.OnUpsert = async (entity, document, cancellationToken) =>
            {
                await inner.UpsertAsync(entity, document, cancellationToken);
                if (!injected && entity == ambiguousEntity)
                {
                    injected = true;
                    throw new TimeoutException("response lost after upsert");
                }
            };

            var result = await CreateHouseholdAsync(new BffCrudService(store));

            Assert.Equal(201, result.StatusCode);
            Assert.Empty(store.DeletedVersions);
            var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
            Assert.Equal("claimed", owner!["status"]?.Value<string>());
            Assert.Single(await inner.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None));
            Assert.Single(await inner.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None));
        }
    }

    [Fact]
    public async Task UncommittedContributorWriteRollsBackOwnedResources()
    {
        var (inner, store) = await PendingStoreAsync();
        store.OnUpsert = (entity, document, cancellationToken) =>
        {
            if (entity == "contributors")
                throw new TimeoutException("write rejected");
            return inner.UpsertAsync(entity, document, cancellationToken);
        };

        var result = await CreateHouseholdAsync(new BffCrudService(store));

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("No changes were kept", result.Body);
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("pending", owner!["status"]?.Value<string>());
        Assert.Empty(await inner.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None));
        Assert.Empty(await inner.ListAsync(
            "contributors",
            new Dictionary<string, string>(),
            CancellationToken.None));
        Assert.Contains(store.DeletedVersions, entry => entry.StartsWith("households:", StringComparison.Ordinal));
    }

    [Fact]
    public async Task ReadFailureDuringAmbiguousWritePreservesStateWithoutDestructiveCleanup()
    {
        var (inner, _) = await PendingStoreAsync();
        var failHouseholdRead = false;
        var wrapped = new ScriptedStore(inner)
        {
            OnUpsert = async (entity, document, cancellationToken) =>
            {
                await inner.UpsertAsync(entity, document, cancellationToken);
                if (entity == "households")
                {
                    failHouseholdRead = true;
                    throw new TimeoutException("response lost after household commit");
                }
            },
            OnFindVersioned = async (entity, id, partitionKey, cancellationToken) =>
            {
                if (failHouseholdRead && entity == "households")
                {
                    failHouseholdRead = false;
                    throw new IOException("read unavailable");
                }
                return await inner.FindVersionedAsync(entity, id, partitionKey, cancellationToken);
            },
        };

        var result = await CreateHouseholdAsync(new BffCrudService(wrapped));

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("operator repair", result.Body, StringComparison.OrdinalIgnoreCase);
        Assert.Empty(wrapped.DeletedVersions);
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("initializing", owner!["status"]?.Value<string>());
        Assert.Single(await inner.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None));
    }

    [Fact]
    public async Task EditedHouseholdIsPreservedWhenCleanupFollowsUncommittedContributor()
    {
        var (inner, store) = await PendingStoreAsync();
        store.OnUpsert = async (entity, document, cancellationToken) =>
        {
            if (entity == "contributors")
            {
                var householdId = await HouseholdIdAsync(inner);
                var current = await inner.FindVersionedAsync("households", householdId, householdId, cancellationToken);
                Assert.NotNull(current);
                var edited = (JObject)current!.Document.DeepClone();
                edited["name"] = "Edited by operator";
                Assert.NotNull(await inner.ReplaceIfVersionAsync(
                    "households",
                    edited,
                    current.Version,
                    cancellationToken));
                throw new TimeoutException("contributor write failed");
            }
            await inner.UpsertAsync(entity, document, cancellationToken);
        };

        var result = await CreateHouseholdAsync(new BffCrudService(store));

        Assert.Equal(500, result.StatusCode);
        Assert.Contains("operator repair", result.Body, StringComparison.OrdinalIgnoreCase);
        Assert.Empty(store.DeletedVersions);
        var households = await inner.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None);
        var household = Assert.Single(households);
        Assert.Equal("Edited by operator", household["name"]?.Value<string>());
        Assert.Empty(await inner.ListAsync(
            "contributors",
            new Dictionary<string, string>(),
            CancellationToken.None));
    }

    [Fact]
    public async Task DirectCompletionAndRollbackReconcileCommittedWritesWithLostResponses()
    {
        var (inner, store) = await PendingStoreAsync();
        var owners = new BffInstanceOwnerService(store);
        var principal = BffTestHelpers.Principal("owner-1");
        var start = await owners.TryStartInitializationAsync(principal, CancellationToken.None);
        Assert.True(start.Started);
        store.OnReplaceVersion = async (entity, document, expectedVersion, cancellationToken) =>
        {
            var replaced = await inner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken);
            if (entity == "instance" && document["status"]?.Value<string>() == "claimed")
                throw new TimeoutException("completion response lost");
            return replaced;
        };
        Assert.Equal(
            OwnerInitializationStatus.Completed,
            await owners.TryCompleteInitializationAsync(
                principal,
                start,
                "h1",
                "c1",
                CancellationToken.None));

        var rollbackStore = new ScriptedStore(inner);
        await BffTestHelpers.SeedBootstrapOwnerAsync(inner, "owner-2");
        var rollbackOwners = new BffInstanceOwnerService(rollbackStore);
        var rollbackStart = await rollbackOwners.TryStartInitializationAsync(
            BffTestHelpers.Principal("owner-2"),
            CancellationToken.None);
        Assert.True(rollbackStart.Started);
        rollbackStore.OnReplaceVersion = async (entity, document, expectedVersion, cancellationToken) =>
        {
            var replaced = await inner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken);
            if (entity == "instance" && document["status"]?.Value<string>() == "pending")
                throw new TimeoutException("rollback response lost");
            return replaced;
        };
        Assert.Equal(
            OwnerInitializationStatus.RolledBack,
            await rollbackOwners.TryRollbackInitializationAsync(
                BffTestHelpers.Principal("owner-2"),
                rollbackStart,
                null,
                null,
                CancellationToken.None));
    }

    private static async Task<string> HouseholdIdAsync(InMemoryBffCosmosStore store)
    {
        var households = await store.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None);
        return Assert.Single(households)["id"]!.Value<string>()!;
    }

    private sealed class ScriptedStore(InMemoryBffCosmosStore inner) : IBffCosmosStore
    {
        public Func<string, JObject, CancellationToken, Task>? OnUpsert { get; set; }

        public Func<string, JObject, string, CancellationToken, Task<BffVersionedDocument?>>?
            OnReplaceVersion
        { get; set; }

        public Func<string, string, string?, CancellationToken, Task<BffVersionedDocument?>>?
            OnFindVersioned
        { get; set; }

        public List<string> DeletedVersions { get; } = [];

        public bool IsConfigured => inner.IsConfigured;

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

        public Task UpsertAsync(
            string entity,
            JObject document,
            CancellationToken cancellationToken) =>
            OnUpsert is null
                ? inner.UpsertAsync(entity, document, cancellationToken)
                : OnUpsert(entity, document, cancellationToken);

        public Task<BffVersionedDocument?> FindVersionedAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken) =>
            OnFindVersioned is null
                ? inner.FindVersionedAsync(entity, id, partitionKey, cancellationToken)
                : OnFindVersioned(entity, id, partitionKey, cancellationToken);

        public Task<BffVersionedDocument?> ReplaceIfVersionAsync(
            string entity,
            JObject document,
            string expectedVersion,
            CancellationToken cancellationToken) =>
            OnReplaceVersion is null
                ? inner.ReplaceIfVersionAsync(entity, document, expectedVersion, cancellationToken)
                : OnReplaceVersion(entity, document, expectedVersion, cancellationToken);

        public Task DeleteAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken)
        {
            DeletedVersions.Add($"{entity}:{id}:unconditional");
            return inner.DeleteAsync(entity, id, partitionKey, cancellationToken);
        }

        public Task<bool> DeleteIfVersionAsync(
            string entity,
            string id,
            string? partitionKey,
            string expectedVersion,
            CancellationToken cancellationToken)
        {
            DeletedVersions.Add($"{entity}:{id}:{expectedVersion}");
            return inner.DeleteIfVersionAsync(entity, id, partitionKey, expectedVersion, cancellationToken);
        }
    }
}
