using MemoryWell.Bff.Services;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffOwnerBootstrapCasTests
{
    private static async Task<InMemoryBffCosmosStore> PendingOwnerStoreAsync()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(store, "owner-1");
        return store;
    }

    [Fact]
    public async Task PendingIdentityChangeBetweenReadAndClaimPreventsStaleInitialization()
    {
        var inner = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedBootstrapOwnerAsync(inner, "owner-1");
        var mutated = false;
        var store = new InterleavingStore(inner, async () =>
        {
            if (mutated)
                return;
            mutated = true;
            var current = await inner.FindVersionedAsync(
                "instance",
                "owner",
                "owner",
                CancellationToken.None
            );
            Assert.NotNull(current);
            var changed = (JObject)current!.Document.DeepClone();
            changed["userId"] = "replacement-owner";
            var replaced = await inner.ReplaceIfVersionAsync(
                "instance",
                changed,
                current.Version,
                CancellationToken.None
            );
            Assert.NotNull(replaced);
        });
        var owners = new BffInstanceOwnerService(store);

        var start = await owners.TryStartInitializationAsync(
            BffTestHelpers.Principal("owner-1"),
            CancellationToken.None
        );

        Assert.False(start.Started);
        Assert.Equal(409, start.StatusCode);
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("replacement-owner", owner!["userId"]?.Value<string>());
        Assert.Equal("pending", owner["status"]?.Value<string>());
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
    }

    [Fact]
    public async Task StaleCompletionAndRollbackCannotOverwriteChangedOwnerRecord()
    {
        var store = await PendingOwnerStoreAsync();
        var owners = new BffInstanceOwnerService(store);
        var principal = BffTestHelpers.Principal("owner-1");
        var start = await owners.TryStartInitializationAsync(principal, CancellationToken.None);
        Assert.True(start.Started);
        Assert.NotNull(start.OwnerVersion);
        Assert.NotNull(start.ClaimToken);
        var initializing = await store.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("setup", initializing!["claimMode"]?.Value<string>());
        Assert.False(string.IsNullOrWhiteSpace(initializing["claimStartedAt"]?.Value<string>()));

        var current = await store.FindVersionedAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        var changed = (JObject)current!.Document.DeepClone();
        changed["userId"] = "other-owner";
        var replaced = await store.ReplaceIfVersionAsync(
            "instance",
            changed,
            current.Version,
            CancellationToken.None
        );
        Assert.NotNull(replaced);

        var completed = await owners.CompleteInitializationAsync(
            principal,
            start,
            "h1",
            "c1",
            CancellationToken.None
        );
        var rolledBack = await owners.RollbackInitializationAsync(
            principal,
            start,
            CancellationToken.None
        );

        Assert.False(completed);
        Assert.False(rolledBack);
        var owner = await store.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("other-owner", owner!["userId"]?.Value<string>());
        Assert.Equal("initializing", owner["status"]?.Value<string>());
        Assert.Null(owner["householdId"]);
    }

    [Fact]
    public async Task WrongClaimTokenOrVersionCannotCompleteOrRollback()
    {
        var store = await PendingOwnerStoreAsync();
        var owners = new BffInstanceOwnerService(store);
        var principal = BffTestHelpers.Principal("owner-1");
        var start = await owners.TryStartInitializationAsync(principal, CancellationToken.None);
        Assert.True(start.Started);

        var wrongToken = start with { ClaimToken = "wrong-token" };
        var wrongVersion = start with { OwnerVersion = "wrong-version" };
        Assert.False(
            await owners.CompleteInitializationAsync(
                principal,
                wrongToken,
                "h1",
                "c1",
                CancellationToken.None
            )
        );
        Assert.False(
            await owners.RollbackInitializationAsync(principal, wrongToken, CancellationToken.None)
        );
        Assert.False(
            await owners.CompleteInitializationAsync(
                principal,
                wrongVersion,
                "h1",
                "c1",
                CancellationToken.None
            )
        );
        var stillInitializing = await store.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("initializing", stillInitializing!["status"]?.Value<string>());
        Assert.Equal("setup", stillInitializing["claimMode"]?.Value<string>());

        Assert.True(
            await owners.RollbackInitializationAsync(principal, start, CancellationToken.None)
        );
        var pending = await store.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("pending", pending!["status"]?.Value<string>());
        Assert.Null(pending["claimMode"]);
        Assert.Null(pending["claimStartedAt"]);
        Assert.False(
            await owners.CompleteInitializationAsync(
                principal,
                start,
                "h1",
                "c1",
                CancellationToken.None
            )
        );
    }

    [Fact]
    public async Task SuccessfulCompletionRequiresCurrentClaimAndPersistsHouseholdLink()
    {
        var store = await PendingOwnerStoreAsync();
        var owners = new BffInstanceOwnerService(store);
        var principal = BffTestHelpers.Principal("owner-1");
        var start = await owners.TryStartInitializationAsync(principal, CancellationToken.None);
        Assert.True(start.Started);

        Assert.True(
            await owners.CompleteInitializationAsync(
                principal,
                start,
                "h1",
                "c1",
                CancellationToken.None
            )
        );

        var owner = await store.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("claimed", owner!["status"]?.Value<string>());
        Assert.Equal("h1", owner["householdId"]?.Value<string>());
        Assert.Equal("c1", owner["contributorId"]?.Value<string>());
        Assert.Null(owner["claimToken"]);
        Assert.Null(owner["claimMode"]);
        Assert.Null(owner["claimStartedAt"]);
        Assert.False(
            await owners.CompleteInitializationAsync(
                principal,
                start,
                "h2",
                "c2",
                CancellationToken.None
            )
        );
        Assert.False(
            await owners.RollbackInitializationAsync(principal, start, CancellationToken.None)
        );
    }

    [Fact]
    public async Task VersionedStoreCasRejectsStaleSnapshotsAndAdvancesOnWrites()
    {
        var store = await PendingOwnerStoreAsync();
        var first = await store.FindVersionedAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.NotNull(first);
        Assert.False(string.IsNullOrWhiteSpace(first!.Version));

        var updated = (JObject)first.Document.DeepClone();
        updated["userId"] = "owner-2";
        var replaced = await store.ReplaceIfVersionAsync(
            "instance",
            updated,
            first.Version,
            CancellationToken.None
        );
        Assert.NotNull(replaced);
        Assert.NotEqual(first.Version, replaced!.Version);

        var stale = await store.ReplaceIfVersionAsync(
            "instance",
            (JObject)first.Document.DeepClone(),
            first.Version,
            CancellationToken.None
        );
        Assert.Null(stale);
        var owner = await store.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("owner-2", owner!["userId"]?.Value<string>());

        var notFound = await store.ReplaceIfVersionAsync(
            "instance",
            new JObject { ["id"] = "missing" },
            "1",
            CancellationToken.None
        );
        Assert.Null(notFound);

        var missingVersion = await store.FindVersionedAsync(
            "instance",
            "missing",
            "missing",
            CancellationToken.None
        );
        Assert.Null(missingVersion);
    }

    private sealed class InterleavingStore(IBffCosmosStore inner, Func<Task> afterFindVersioned)
        : IBffCosmosStore
    {
        private bool _ran;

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
        ) => inner.UpsertAsync(entity, document, cancellationToken);

        public async Task<BffVersionedDocument?> FindVersionedAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        )
        {
            var result = await inner.FindVersionedAsync(
                entity,
                id,
                partitionKey,
                cancellationToken
            );
            if (!_ran && entity == "instance" && id == "owner")
            {
                _ran = true;
                await afterFindVersioned();
            }
            return result;
        }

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
