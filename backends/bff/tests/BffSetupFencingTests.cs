using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffSetupFencingTests
{
    private static async Task<(
        InMemoryBffCosmosStore Inner,
        ScriptedStore Store
    )> PendingStoreAsync()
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
            CancellationToken.None
        );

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
                cancellationToken
            );
            if (
                !recovered
                && entity == "instance"
                && document["status"]?.Value<string>() == "initializing"
            )
            {
                recovered = true;
                var current = await inner.FindVersionedAsync(
                    "instance",
                    "owner",
                    "owner",
                    cancellationToken
                );
                Assert.NotNull(current);
                var recoveredOwner = (JObject)current!.Document.DeepClone();
                recoveredOwner["userId"] = "recovered-owner";
                recoveredOwner["status"] = "initializing";
                recoveredOwner["claimToken"] = "recovery-claim";
                recoveredOwner["claimStartedAt"] = "2026-12-24T12:00:00.000000Z";
                recoveredOwner["claimMode"] = "repair";
                Assert.NotNull(
                    await inner.ReplaceIfVersionAsync(
                        "instance",
                        recoveredOwner,
                        current.Version,
                        cancellationToken
                    )
                );
                await inner.UpsertAsync(
                    "households",
                    new JObject { ["id"] = "recovered-household", ["name"] = "Recovered" },
                    cancellationToken
                );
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
                    cancellationToken
                );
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
            CancellationToken.None
        );
        var household = Assert.Single(households);
        Assert.Equal("recovered-household", household["id"]?.Value<string>());
        var contributors = await inner.ListAsync(
            "contributors",
            new Dictionary<string, string>(),
            CancellationToken.None
        );
        Assert.Contains(contributors, item =>
            item["id"]?.Value<string>() == "recovered-contributor"
        );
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
                cancellationToken
            );
            if (entity == "instance" && document["status"]?.Value<string>() == "initializing")
                throw new TimeoutException("start response lost");
            return replaced;
        };
        var owners = new BffInstanceOwnerService(store);

        var start = await owners.TryStartInitializationAsync(
            BffTestHelpers.Principal("owner-1"),
            CancellationToken.None
        );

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
                cancellationToken
            );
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
            CancellationToken.None
        );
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
            Assert.Single(
                await inner.ListAsync(
                    "households",
                    new Dictionary<string, string>(),
                    CancellationToken.None
                )
            );
            Assert.Single(
                await inner.ListAsync(
                    "contributors",
                    new Dictionary<string, string>(),
                    CancellationToken.None
                )
            );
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
        Assert.Contains(store.DeletedVersions, entry =>
            entry.StartsWith("households:", StringComparison.Ordinal)
        );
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
        Assert.Single(
            await inner.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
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
                var current = await inner.FindVersionedAsync(
                    "households",
                    householdId,
                    householdId,
                    cancellationToken
                );
                Assert.NotNull(current);
                var edited = (JObject)current!.Document.DeepClone();
                edited["name"] = "Edited by operator";
                Assert.NotNull(
                    await inner.ReplaceIfVersionAsync(
                        "households",
                        edited,
                        current.Version,
                        cancellationToken
                    )
                );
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
            CancellationToken.None
        );
        var household = Assert.Single(households);
        Assert.Equal("Edited by operator", household["name"]?.Value<string>());
        Assert.Empty(
            await inner.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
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
                cancellationToken
            );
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
                CancellationToken.None
            )
        );

        var rollbackStore = new ScriptedStore(inner);
        await BffTestHelpers.SeedBootstrapOwnerAsync(inner, "owner-2");
        var rollbackOwners = new BffInstanceOwnerService(rollbackStore);
        var rollbackStart = await rollbackOwners.TryStartInitializationAsync(
            BffTestHelpers.Principal("owner-2"),
            CancellationToken.None
        );
        Assert.True(rollbackStart.Started);
        rollbackStore.OnReplaceVersion = async (
            entity,
            document,
            expectedVersion,
            cancellationToken
        ) =>
        {
            var replaced = await inner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken
            );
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
                CancellationToken.None
            )
        );
    }

    [Fact]
    public async Task OwnerServiceReportsUncertainAndLostStatesOnReadFailures()
    {
        var (inner, store) = await PendingStoreAsync();
        var owners = new BffInstanceOwnerService(store);
        var principal = BffTestHelpers.Principal("owner-1");
        var invalid = new OwnerInitializationStart(true);
        Assert.Equal(
            OwnerInitializationStatus.ClaimLost,
            await owners.InspectClaimAsync(principal, invalid, null, null, CancellationToken.None)
        );
        Assert.Equal(
            OwnerInitializationStatus.ClaimLost,
            await owners.TryCompleteInitializationAsync(
                principal,
                invalid,
                "h1",
                "c1",
                CancellationToken.None
            )
        );
        Assert.Equal(
            OwnerInitializationStatus.ClaimLost,
            await owners.TryRollbackInitializationAsync(
                principal,
                invalid,
                null,
                null,
                CancellationToken.None
            )
        );

        var start = await owners.TryStartInitializationAsync(principal, CancellationToken.None);
        Assert.True(start.Started);
        store.OnFindVersioned = (_, _, _, _) =>
            Task.FromException<BffVersionedDocument?>(new IOException("owner read unavailable"));
        Assert.Equal(
            OwnerInitializationStatus.Uncertain,
            await owners.InspectClaimAsync(principal, start, null, null, CancellationToken.None)
        );
        Assert.Equal(
            OwnerInitializationStatus.Uncertain,
            await owners.TryCompleteInitializationAsync(
                principal,
                start,
                "h1",
                "c1",
                CancellationToken.None
            )
        );
        Assert.Equal(
            OwnerInitializationStatus.Uncertain,
            await owners.TryRollbackInitializationAsync(
                principal,
                start,
                null,
                null,
                CancellationToken.None
            )
        );
        store.OnFindVersioned = null;

        var wrong = start with { ClaimToken = "wrong-token" };
        Assert.Equal(
            OwnerInitializationStatus.ClaimLost,
            await owners.InspectClaimAsync(principal, wrong, null, null, CancellationToken.None)
        );
        Assert.Equal(
            OwnerInitializationStatus.ClaimLost,
            await owners.TryCompleteInitializationAsync(
                principal,
                wrong,
                "h1",
                "c1",
                CancellationToken.None
            )
        );
        Assert.Equal(
            OwnerInitializationStatus.ClaimLost,
            await owners.TryRollbackInitializationAsync(
                principal,
                wrong,
                null,
                null,
                CancellationToken.None
            )
        );
        await inner.DeleteAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal(
            OwnerInitializationStatus.ClaimLost,
            await owners.InspectClaimAsync(principal, start, null, null, CancellationToken.None)
        );
    }

    [Fact]
    public async Task SetupClaimReadFailureAndContributorConflictFailClosedWithoutDeletion()
    {
        var (inner, store) = await PendingStoreAsync();
        var instanceReads = 0;
        store.OnFindVersioned = (entity, id, partitionKey, cancellationToken) =>
        {
            if (entity == "instance" && ++instanceReads == 2)
                return Task.FromException<BffVersionedDocument?>(
                    new IOException("claim read failed")
                );
            return inner.FindVersionedAsync(entity, id, partitionKey, cancellationToken);
        };
        var readFailure = await CreateHouseholdAsync(new BffCrudService(store));
        Assert.Equal(500, readFailure.StatusCode);
        Assert.Contains("operator repair", readFailure.Body, StringComparison.OrdinalIgnoreCase);
        Assert.Empty(store.DeletedVersions);
        Assert.Empty(
            await inner.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );

        var (conflictInner, conflictStore) = await PendingStoreAsync();
        conflictStore.OnUpsert = async (entity, document, cancellationToken) =>
        {
            if (entity == "contributors")
            {
                var foreign = (JObject)document.DeepClone();
                foreign["setupOperationId"] = "foreign-operation";
                await conflictInner.UpsertAsync(entity, foreign, cancellationToken);
                return;
            }
            await conflictInner.UpsertAsync(entity, document, cancellationToken);
        };
        var conflict = await CreateHouseholdAsync(new BffCrudService(conflictStore));
        Assert.Equal(409, conflict.StatusCode);
        Assert.Empty(conflictStore.DeletedVersions);
        var owner = await conflictInner.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("initializing", owner!["status"]?.Value<string>());
    }

    [Fact]
    public async Task CancellationDuringSetupRollsBackOwnedWritesAndRethrows()
    {
        var (inner, store) = await PendingStoreAsync();
        using var cancellation = new CancellationTokenSource();
        store.OnUpsert = async (entity, document, cancellationToken) =>
        {
            await inner.UpsertAsync(entity, document, cancellationToken);
            if (entity == "contributors")
                cancellation.Cancel();
        };
        var service = new BffCrudService(store);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            service.CollectionAsync(
                BffTestHelpers.Principal("owner-1"),
                "households",
                "POST",
                new Dictionary<string, string>(),
                new JObject { ["name"] = "Family" },
                cancellation.Token
            )
        );

        Assert.Contains(store.DeletedVersions, entry =>
            entry.StartsWith("contributors:", StringComparison.Ordinal)
        );
        Assert.Contains(store.DeletedVersions, entry =>
            entry.StartsWith("households:", StringComparison.Ordinal)
        );
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("pending", owner!["status"]?.Value<string>());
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
    public async Task SetupVersionLookupFailureStillCompletesAndAmbiguousCompletionPreservesRecoverableState()
    {
        var (inner, store) = await PendingStoreAsync();
        var failHouseholdRead = false;
        store.OnUpsert = async (entity, document, cancellationToken) =>
        {
            await inner.UpsertAsync(entity, document, cancellationToken);
            if (entity == "households")
                failHouseholdRead = true;
        };
        store.OnFindVersioned = async (entity, id, partitionKey, cancellationToken) =>
        {
            if (failHouseholdRead && entity == "households")
            {
                failHouseholdRead = false;
                throw new IOException("household version unavailable");
            }
            return await inner.FindVersionedAsync(entity, id, partitionKey, cancellationToken);
        };
        var completed = await CreateHouseholdAsync(new BffCrudService(store));
        Assert.Equal(201, completed.StatusCode);

        var (ambiguousInner, ambiguousStore) = await PendingStoreAsync();
        var failCompletionRead = false;
        ambiguousStore.OnReplaceVersion = async (
            entity,
            document,
            expectedVersion,
            cancellationToken
        ) =>
        {
            var replaced = await ambiguousInner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken
            );
            if (entity == "instance" && document["status"]?.Value<string>() == "claimed")
            {
                failCompletionRead = true;
                throw new TimeoutException("completion response lost");
            }
            return replaced;
        };
        ambiguousStore.OnFindVersioned = async (entity, id, partitionKey, cancellationToken) =>
        {
            if (failCompletionRead && entity == "instance")
            {
                failCompletionRead = false;
                throw new IOException("completion read unavailable");
            }
            return await ambiguousInner.FindVersionedAsync(
                entity,
                id,
                partitionKey,
                cancellationToken
            );
        };
        var ambiguous = await CreateHouseholdAsync(new BffCrudService(ambiguousStore));
        Assert.Equal(500, ambiguous.StatusCode);
        Assert.Empty(ambiguousStore.DeletedVersions);
        var ambiguousOwner = await ambiguousInner.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("claimed", ambiguousOwner!["status"]?.Value<string>());
        Assert.Single(
            await ambiguousInner.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        Assert.Single(
            await ambiguousInner.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );

        var (lostInner, lostStore) = await PendingStoreAsync();
        lostStore.OnReplaceVersion = async (entity, document, expectedVersion, cancellationToken) =>
        {
            if (entity == "instance" && document["status"]?.Value<string>() == "claimed")
            {
                var current = await lostInner.FindVersionedAsync(
                    "instance",
                    "owner",
                    "owner",
                    cancellationToken
                );
                Assert.NotNull(current);
                var changed = (JObject)current!.Document.DeepClone();
                changed["status"] = "pending";
                changed["userId"] = "other-owner";
                changed.Remove("claimToken");
                Assert.NotNull(
                    await lostInner.ReplaceIfVersionAsync(
                        "instance",
                        changed,
                        expectedVersion,
                        cancellationToken
                    )
                );
                return null;
            }
            return await lostInner.ReplaceIfVersionAsync(
                entity,
                document,
                expectedVersion,
                cancellationToken
            );
        };
        var lost = await CreateHouseholdAsync(new BffCrudService(lostStore));
        Assert.Equal(409, lost.StatusCode);
        Assert.Empty(lostStore.DeletedVersions);
        var lostOwner = await lostInner.FindAsync(
            "instance",
            "owner",
            "owner",
            CancellationToken.None
        );
        Assert.Equal("other-owner", lostOwner!["userId"]?.Value<string>());
    }

    [Fact]
    public async Task RollbackWithUnverifiedHouseholdVersionPreservesDataForRepair()
    {
        var (inner, store) = await PendingStoreAsync();
        var skipHouseholdVersion = false;
        store.OnUpsert = async (entity, document, cancellationToken) =>
        {
            if (entity == "contributors")
                throw new TimeoutException("contributor write rejected");
            await inner.UpsertAsync(entity, document, cancellationToken);
            if (entity == "households")
                skipHouseholdVersion = true;
        };
        store.OnFindVersioned = async (entity, id, partitionKey, cancellationToken) =>
        {
            if (skipHouseholdVersion && entity == "households")
            {
                skipHouseholdVersion = false;
                return null;
            }
            return await inner.FindVersionedAsync(entity, id, partitionKey, cancellationToken);
        };
        var result = await CreateHouseholdAsync(new BffCrudService(store));
        Assert.Equal(500, result.StatusCode);
        Assert.Contains("operator repair", result.Body, StringComparison.OrdinalIgnoreCase);
        Assert.Empty(store.DeletedVersions);
        var owner = await inner.FindAsync("instance", "owner", "owner", CancellationToken.None);
        Assert.Equal("pending", owner!["status"]?.Value<string>());
        Assert.Single(
            await inner.ListAsync(
                "households",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
    }

    private static async Task<string> HouseholdIdAsync(InMemoryBffCosmosStore store)
    {
        var households = await store.ListAsync(
            "households",
            new Dictionary<string, string>(),
            CancellationToken.None
        );
        return Assert.Single(households)["id"]!.Value<string>()!;
    }

    private sealed class ScriptedStore(InMemoryBffCosmosStore inner) : IBffCosmosStore
    {
        public Func<string, JObject, CancellationToken, Task>? OnUpsert { get; set; }

        public Func<
            string,
            JObject,
            string,
            CancellationToken,
            Task<BffVersionedDocument?>
        >? OnReplaceVersion { get; set; }

        public Func<
            string,
            string,
            string?,
            CancellationToken,
            Task<BffVersionedDocument?>
        >? OnFindVersioned { get; set; }

        public List<string> DeletedVersions { get; } = [];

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
        ) =>
            OnUpsert is null
                ? inner.UpsertAsync(entity, document, cancellationToken)
                : OnUpsert(entity, document, cancellationToken);

        public Task<BffVersionedDocument?> FindVersionedAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        ) =>
            OnFindVersioned is null
                ? inner.FindVersionedAsync(entity, id, partitionKey, cancellationToken)
                : OnFindVersioned(entity, id, partitionKey, cancellationToken);

        public Task<BffVersionedDocument?> ReplaceIfVersionAsync(
            string entity,
            JObject document,
            string expectedVersion,
            CancellationToken cancellationToken
        ) =>
            OnReplaceVersion is null
                ? inner.ReplaceIfVersionAsync(entity, document, expectedVersion, cancellationToken)
                : OnReplaceVersion(entity, document, expectedVersion, cancellationToken);

        public Task DeleteAsync(
            string entity,
            string id,
            string? partitionKey,
            CancellationToken cancellationToken
        )
        {
            DeletedVersions.Add($"{entity}:{id}:unconditional");
            return inner.DeleteAsync(entity, id, partitionKey, cancellationToken);
        }

        public Task<bool> DeleteIfVersionAsync(
            string entity,
            string id,
            string? partitionKey,
            string expectedVersion,
            CancellationToken cancellationToken
        )
        {
            DeletedVersions.Add($"{entity}:{id}:{expectedVersion}");
            return inner.DeleteIfVersionAsync(
                entity,
                id,
                partitionKey,
                expectedVersion,
                cancellationToken
            );
        }
    }
}
