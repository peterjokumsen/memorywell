using System.Globalization;
using MemoryWell.Core.Events;
using MemoryWell.Core.Invites;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class InviteClaimServiceTests
{
    private const string HouseholdId = "h1";
    private const string InviteId = "invite-1";
    private const string Token = "family-token-123";
    private static readonly DateTimeOffset Now = new(2026, 12, 22, 12, 0, 0, TimeSpan.Zero);

    private sealed class FixedTimeProvider(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
    }

    private sealed class RecordingLogger<T> : ILogger<T>
    {
        public List<string> Messages { get; } = [];

        public IDisposable? BeginScope<TState>(TState state)
            where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(
            LogLevel logLevel,
            EventId eventId,
            TState state,
            Exception? exception,
            Func<TState, Exception?, string> formatter
        )
        {
            Messages.Add(formatter(state, exception));
            if (exception is not null)
                Messages.Add(exception.ToString());
        }
    }

    private sealed class HookStore(InMemoryDocumentStore inner) : IDocumentStore
    {
        public Func<string, JObject, Task>? OnUpsert { get; init; }
        public Func<string, JObject, Exception?>? UpsertFailure { get; init; }

        public bool IsConfigured => inner.IsConfigured;

        public Task<JObject?> GetAsync(
            string containerName,
            string id,
            string? partitionKey = null,
            CancellationToken cancellationToken = default
        ) => inner.GetAsync(containerName, id, partitionKey, cancellationToken);

        public Task<IReadOnlyList<JObject>> ListAsync(
            string containerName,
            IReadOnlyDictionary<string, string>? filters = null,
            CancellationToken cancellationToken = default
        ) => inner.ListAsync(containerName, filters, cancellationToken);

        public async Task UpsertAsync(
            string containerName,
            JObject document,
            CancellationToken cancellationToken = default
        )
        {
            if (OnUpsert is not null)
                await OnUpsert(containerName, document);
            var failure = UpsertFailure?.Invoke(containerName, document);
            if (failure is not null)
                throw failure;
            await inner.UpsertAsync(containerName, document, cancellationToken);
        }

        public Task DeleteAsync(
            string containerName,
            string id,
            string? partitionKey = null,
            CancellationToken cancellationToken = default
        ) => inner.DeleteAsync(containerName, id, partitionKey, cancellationToken);
    }

    private static AuthenticatedPrincipal Claimer() =>
        new("user-invitee", "invitee@example.com", "aad");

    private static JObject Invite(
        string token = Token,
        string status = "pending",
        string? expiresAt = "2027-01-01",
        string? role = "Full Contributor",
        bool useHash = true
    )
    {
        var invite = new JObject
        {
            ["id"] = InviteId,
            ["householdId"] = HouseholdId,
            ["role"] = role,
            ["canonicalRelation"] = "Cousin",
            ["status"] = status,
            ["displayAlias"] = "Cousin Bea",
        };
        if (useHash)
            invite[InviteToken.TokenHashField] = InviteToken.Hash(token);
        else
            invite["code"] = token;
        if (expiresAt is not null)
            invite["expiresAt"] = expiresAt;
        return invite;
    }

    private static async Task<InMemoryDocumentStore> SeedAsync(
        JObject? invite = null,
        params JObject[] contributors
    )
    {
        var documents = new InMemoryDocumentStore();
        await documents.UpsertAsync("invites", invite ?? Invite());
        await documents.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c1",
                ["householdId"] = HouseholdId,
                ["name"] = "Mila",
            }
        );
        foreach (var contributor in contributors)
            await documents.UpsertAsync("contributors", contributor);
        return documents;
    }

    private static InviteClaimService Service(
        IDocumentStore documents,
        RecordingEventPublisher events,
        ILogger<InviteClaimService>? logger = null,
        InviteClaimRateLimiter? limiter = null
    ) =>
        new(
            documents,
            events,
            limiter ?? new InviteClaimRateLimiter(),
            logger,
            new FixedTimeProvider(Now)
        );

    [Fact]
    public async Task ValidTokenClaimsInviteCreatesContributorAndRecordsHistory()
    {
        var documents = await SeedAsync();
        var events = new RecordingEventPublisher();
        var service = Service(documents, events);

        var result = await service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None);

        Assert.True(result.Succeeded);
        Assert.Equal(200, result.StatusCode);
        var response = result.Document!;
        Assert.Equal("claimed", response["status"]?.Value<string>());
        Assert.Equal("Nana", response["displayAlias"]?.Value<string>());
        Assert.Null(response[InviteToken.TokenHashField]);
        Assert.Null(response["token"]);
        Assert.False(response.ToString().Contains(Token, StringComparison.Ordinal));

        var storedInvite = await documents.GetAsync("invites", InviteId);
        Assert.Equal("claimed", storedInvite!["status"]?.Value<string>());
        Assert.Equal("user-invitee", storedInvite["claimedBy"]?.Value<string>());
        Assert.Null(storedInvite["code"]);
        Assert.Null(storedInvite["token"]);
        Assert.Equal(
            InviteToken.Hash(Token),
            storedInvite[InviteToken.TokenHashField]?.Value<string>()
        );
        Assert.False(string.IsNullOrWhiteSpace(response["contributorId"]?.Value<string>()));
        Assert.Equal(
            storedInvite["contributorId"]?.Value<string>(),
            response["contributorId"]?.Value<string>()
        );

        var contributor = Assert.Single(
            await documents.ListAsync(
                "contributors",
                new Dictionary<string, string> { ["householdId"] = HouseholdId }
            )
        );
        Assert.Equal("user-invitee", contributor["userId"]?.Value<string>());
        Assert.Equal("Full Contributor", contributor["role"]?.Value<string>());
        Assert.Equal("Cousin", contributor["canonicalRelation"]?.Value<string>());
        Assert.Equal("Nana", contributor["displayAlias"]?["c1"]?.Value<string>());
        Assert.Equal("Nana", contributor["displayAlias"]?["*"]?.Value<string>());
        Assert.Equal("monthly", contributor["promptCadence"]?["c1"]?.Value<string>());

        var history = Assert.Single(await documents.ListAsync("aliasHistory"));
        Assert.Equal(InviteId, history["sourceInviteId"]?.Value<string>());
        Assert.Equal("Nana", history["newAlias"]?.Value<string>());
        Assert.Equal("c1", history["chronicleId"]?.Value<string>());
        Assert.Equal(contributor["id"]?.Value<string>(), history["contributorId"]?.Value<string>());

        Assert.Contains(events.Events, item => item.EventType == "invite.claimed");
        Assert.Contains(events.Events, item => item.EventType == "alias.updated");
        Assert.DoesNotContain(events.Events, item =>
            item.Data.Values.Any(value =>
                value?.ToString()?.Contains(Token, StringComparison.Ordinal) == true
            )
        );
    }

    [Fact]
    public async Task UpdatingExistingContributorPreservesOtherAliasesAndUsesCanonicalMap()
    {
        var existing = new JObject
        {
            ["id"] = "contrib-existing",
            ["householdId"] = HouseholdId,
            ["userId"] = "user-invitee",
            ["name"] = "Existing Name",
            ["role"] = "Observer",
            ["displayAlias"] = new JObject { ["other"] = "Auntie", ["c1"] = "Old Nana" },
            ["promptCadence"] = new JObject { ["c1"] = "weekly" },
        };
        var documents = await SeedAsync(invite: Invite(), contributors: existing);
        var events = new RecordingEventPublisher();
        var service = Service(documents, events);

        var result = await service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None);

        Assert.True(result.Succeeded);
        var contributors = await documents.ListAsync("contributors");
        var contributor = Assert.Single(contributors);
        Assert.Equal("contrib-existing", contributor["id"]?.Value<string>());
        Assert.Equal("Full Contributor", contributor["role"]?.Value<string>());
        Assert.Equal("Nana", contributor["displayAlias"]?["c1"]?.Value<string>());
        Assert.Equal("Nana", contributor["displayAlias"]?["*"]?.Value<string>());
        Assert.Equal("Auntie", contributor["displayAlias"]?["other"]?.Value<string>());
        Assert.Equal("weekly", contributor["promptCadence"]?["c1"]?.Value<string>());
        var history = Assert.Single(await documents.ListAsync("aliasHistory"));
        Assert.Equal("Old Nana", history["previousAlias"]?.Value<string>());
    }

    [Fact]
    public async Task LegacyPlaintextCodeIsAcceptedUpgradedAndRemoved()
    {
        var documents = await SeedAsync(invite: Invite(useHash: false));
        var service = Service(documents, new RecordingEventPublisher());

        var result = await service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None);

        Assert.True(result.Succeeded);
        var storedInvite = await documents.GetAsync("invites", InviteId);
        Assert.Null(storedInvite!["code"]);
        Assert.Equal(
            InviteToken.Hash(Token),
            storedInvite[InviteToken.TokenHashField]?.Value<string>()
        );
    }

    [Theory]
    [InlineData("pending", "2026-12-21", 410)]
    [InlineData("revoked", "2027-01-01", 410)]
    [InlineData("claimed", "2027-01-01", 409)]
    [InlineData("pending", "not-a-date", 400)]
    public async Task InvalidLifecycleTokensAreRejectedWithoutLeakingToken(
        string status,
        string expiresAt,
        int expectedStatus
    )
    {
        var documents = await SeedAsync(invite: Invite(status: status, expiresAt: expiresAt));
        var logger = new RecordingLogger<InviteClaimService>();
        var service = Service(documents, new RecordingEventPublisher(), logger);

        var result = await service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None);

        Assert.Equal(expectedStatus, result.StatusCode);
        Assert.Null(result.Document);
        Assert.DoesNotContain(Token, result.Error ?? "", StringComparison.Ordinal);
        Assert.DoesNotContain(logger.Messages, message =>
            message.Contains(Token, StringComparison.Ordinal)
        );
        Assert.Empty(await documents.ListAsync("contributors"));
    }

    [Fact]
    public async Task UnknownTokenIsRejectedSafely()
    {
        var documents = await SeedAsync();
        var service = Service(documents, new RecordingEventPublisher());

        var result = await service.ClaimAsync(
            Claimer(),
            "wrong-token",
            "Nana",
            CancellationToken.None
        );

        Assert.Equal(400, result.StatusCode);
        Assert.DoesNotContain("wrong-token", result.Error ?? "", StringComparison.Ordinal);
        Assert.Equal(
            "pending",
            (await documents.GetAsync("invites", InviteId))!["status"]?.Value<string>()
        );
    }

    [Fact]
    public async Task DuplicateAliasAndMissingAliasAreRejected()
    {
        var existing = new JObject
        {
            ["id"] = "contrib-existing",
            ["householdId"] = HouseholdId,
            ["name"] = "Other",
            ["displayAlias"] = new JObject { ["c1"] = "Nana" },
        };
        var documents = await SeedAsync(invite: Invite(), contributors: existing);
        var service = Service(documents, new RecordingEventPublisher());

        var conflict = await service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None);
        var missing = await service.ClaimAsync(Claimer(), Token, " ", CancellationToken.None);

        Assert.Equal(409, conflict.StatusCode);
        Assert.Equal(400, missing.StatusCode);
        Assert.Single(await documents.ListAsync("contributors"));
    }

    [Fact]
    public async Task ConcurrentClaimsSucceedOnceAndDoNotDuplicateContributors()
    {
        var inner = await SeedAsync();
        var store = new HookStore(inner)
        {
            OnUpsert = async (entity, _) =>
            {
                if (entity == "invites")
                    await Task.Delay(25);
            },
        };
        var service = Service(store, new RecordingEventPublisher());

        var results = await Task.WhenAll(
            service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None),
            service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None)
        );

        Assert.Equal(1, results.Count(result => result.Succeeded));
        Assert.Equal(1, results.Count(result => result.StatusCode == 409));
        var contributors = await inner.ListAsync("contributors");
        Assert.Single(contributors);
        Assert.Single(await inner.ListAsync("aliasHistory"));
    }

    [Fact]
    public async Task RateLimiterRejectsExcessAttempts()
    {
        var documents = await SeedAsync();
        var limiter = new InviteClaimRateLimiter(
            2,
            TimeSpan.FromMinutes(1),
            new FixedTimeProvider(Now)
        );
        var service = Service(documents, new RecordingEventPublisher(), limiter: limiter);

        var first = await service.ClaimAsync(Claimer(), "bad-1", "Nana", CancellationToken.None);
        var second = await service.ClaimAsync(Claimer(), "bad-2", "Nana", CancellationToken.None);
        var third = await service.ClaimAsync(Claimer(), "bad-3", "Nana", CancellationToken.None);

        Assert.Equal(400, first.StatusCode);
        Assert.Equal(400, second.StatusCode);
        Assert.Equal(429, third.StatusCode);
        Assert.True(third.RetryAfterSeconds > 0);
    }

    [Fact]
    public async Task ContributorWriteFailureRollsBackInvite()
    {
        var inner = await SeedAsync();
        var failedOnce = false;
        var store = new HookStore(inner)
        {
            UpsertFailure = (entity, _) =>
            {
                if (entity != "contributors" || failedOnce)
                    return null;
                failedOnce = true;
                return new InvalidOperationException("write failed");
            },
        };
        var service = Service(store, new RecordingEventPublisher());

        var result = await service.ClaimAsync(Claimer(), Token, "Nana", CancellationToken.None);

        Assert.Equal(500, result.StatusCode);
        var invite = await inner.GetAsync("invites", InviteId);
        Assert.Equal("pending", invite!["status"]?.Value<string>());
        Assert.Null(invite["claimedBy"]);
        Assert.Empty(await inner.ListAsync("contributors"));
        Assert.Empty(await inner.ListAsync("aliasHistory"));
    }

    [Fact]
    public void TokenHelpersHashAndParseExpiries()
    {
        var token = InviteToken.Generate();
        Assert.True(token.Length >= 32);
        Assert.Equal(InviteToken.Hash(token), InviteToken.Hash($" {token} "));
        Assert.True(InviteToken.Matches(token, InviteToken.Hash(token)));
        Assert.False(InviteToken.Matches("other", InviteToken.Hash(token)));
        Assert.Equal("token", InviteToken.Normalize(" token "));
        Assert.Null(InviteToken.Normalize(new string('x', InviteToken.MaxLength + 1)));

        Assert.True(
            InviteToken.TryResolveExpiry("2027-01-01", Now, out var endOfDay, out var normalized)
        );
        Assert.Equal("2027-01-01", normalized);
        Assert.Equal(
            DateTimeOffset.Parse("2027-01-01T23:59:59.999Z", CultureInfo.InvariantCulture),
            endOfDay
        );
        Assert.True(InviteToken.TryResolveExpiry(null, Now, out _, out var defaultExpiry));
        Assert.Equal("2027-01-05", defaultExpiry);
        Assert.False(InviteToken.TryResolveExpiry("nope", Now, out _, out _));
    }
}
