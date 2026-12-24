using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class MessagingIdempotencyTests
{
    private sealed class EnablingLogger<T> : ILogger<T>
    {
        public IDisposable? BeginScope<TState>(TState state)
            where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(
            LogLevel logLevel,
            EventId eventId,
            TState state,
            Exception? exception,
            Func<TState, Exception?, string> formatter
        ) { }
    }

    private sealed class CountingChat : IChatCompletionClient
    {
        public int Calls { get; private set; }

        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        )
        {
            Calls++;
            return Task.FromResult(
                """{"safety":0.9,"sensitivity":0.1,"quality":1,"duplicate":0,"reasons":["safety"]}"""
            );
        }
    }

    private sealed class NoopEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        ) => Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private sealed class RecordingPublisher : IEventPublisher
    {
        public List<DomainEvent> Events { get; } = [];

        public Task PublishAsync(
            DomainEvent domainEvent,
            CancellationToken cancellationToken = default
        )
        {
            Events.Add(domainEvent);
            return Task.CompletedTask;
        }
    }

    private sealed record Harness(
        MemoryRepository Repository,
        InMemoryDocumentStore Documents,
        CountingChat Chat,
        RecordingPublisher Events,
        GuardianProcessingService Guardian
    );

    private static Harness CreateHarness()
    {
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var documents = new InMemoryDocumentStore();
        var chat = new CountingChat();
        var events = new RecordingPublisher();
        var guardian = new GuardianProcessingService(repository, documents, chat, events);
        return new Harness(repository, documents, chat, events, guardian);
    }

    private static async Task<MemoryDocument> SaveMemoryAsync(
        Harness harness,
        string id = "m1",
        string? requestedAlias = null,
        bool aliasChangeRequested = false
    )
    {
        var memory = new MemoryDocument
        {
            Id = id,
            HouseholdId = "h1",
            ChronicleId = "c1",
            ContributorId = "contrib-1",
            AliasAtWriteTime = "Granny",
            AuthorAlias = "Granny",
            Text = "A family memory",
            Body = "A family memory",
            AliasChangeRequested = aliasChangeRequested,
            RequestedAlias = requestedAlias,
            CreatedAt = DateTimeOffset.UtcNow,
        };
        return await harness.Repository.SaveAsync(memory);
    }

    private static async Task SeedContributorAsync(Harness harness)
    {
        await harness.Documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Granny" },
            }
        );
    }

    [Fact]
    public async Task DuplicateGuardianMessageDeliveryDoesNotRepeatAiOrFlags()
    {
        var harness = CreateHarness();
        await SaveMemoryAsync(harness);
        var handler = new GuardianMessageHandler(
            harness.Repository,
            harness.Guardian,
            new EnablingLogger<GuardianMessageHandler>()
        );
        var body = """{"memory_id":"m1","chronicle_id":"c1"}""";

        await handler.HandleAsync(body);
        await handler.HandleAsync(body);

        Assert.Equal(1, harness.Chat.Calls);
        Assert.Single(await harness.Documents.ListAsync("flags"));
        Assert.Single(harness.Events.Events, item => item.EventType == "memory.flagged");
    }

    [Fact]
    public async Task DuplicateAliasRequestedDeliveryDoesNotRepeatAiOrHistory()
    {
        var harness = CreateHarness();
        await SeedContributorAsync(harness);
        await SaveMemoryAsync(harness, requestedAlias: "Nana", aliasChangeRequested: true);
        var handler = new AliasRequestedMessageHandler(
            harness.Repository,
            harness.Guardian,
            new EnablingLogger<AliasRequestedMessageHandler>()
        );
        var body = """{"memory_id":"m1","chronicle_id":"c1","requested_alias":"Nana"}""";

        await handler.HandleAsync(body);
        await handler.HandleAsync(body);
        await handler.HandleAsync("""{"memory_id":"m1","chronicle_id":"c1"}""");

        Assert.Equal(1, harness.Chat.Calls);
        Assert.Single(await harness.Documents.ListAsync("aliasHistory"));
        Assert.Single(harness.Events.Events, item => item.EventType == "alias.requested");
        Assert.Single(harness.Events.Events, item => item.EventType == "alias.updated");
        var contributor = await harness.Documents.GetAsync("contributors", "contrib-1", "h1");
        Assert.Equal("Nana", contributor?["displayAlias"]?["c1"]?.Value<string>());
    }

    [Fact]
    public async Task DuplicateReviewAndAliasUpdatedSurviveWorkerRestart()
    {
        var harness = CreateHarness();
        await SeedContributorAsync(harness);
        var reviewBody = """{"memory_id":"m1","chronicle_id":"c1","reason":"safety","score":0.9}""";
        await new OwnerReviewMessageHandler(harness.Documents).HandleAsync(reviewBody);
        await new OwnerReviewMessageHandler(harness.Documents).HandleAsync(reviewBody);

        var aliasBody =
            """{"contributor_id":"contrib-1","chronicle_id":"c1","household_id":"h1","previous_alias":"Granny","display_alias":"Nana"}""";
        await new AliasUpdatedMessageHandler(harness.Documents).HandleAsync(aliasBody);
        await new AliasUpdatedMessageHandler(harness.Documents).HandleAsync(aliasBody);

        Assert.Single(await harness.Documents.ListAsync("flags"));
        Assert.Single(await harness.Documents.ListAsync("aliasHistory"));
        var contributor = await harness.Documents.GetAsync("contributors", "contrib-1", "h1");
        Assert.Equal("Nana", contributor?["displayAlias"]?["c1"]?.Value<string>());
        Assert.Equal(0, harness.Chat.Calls);
    }

    [Fact]
    public async Task OutOfOrderAliasUpdatedThenRequestedPreservesAliasAndSingleHistory()
    {
        var harness = CreateHarness();
        await SeedContributorAsync(harness);
        await SaveMemoryAsync(harness, requestedAlias: "Nana", aliasChangeRequested: true);

        var aliasUpdated =
            """{"contributor_id":"contrib-1","chronicle_id":"c1","household_id":"h1","previous_alias":"Granny","display_alias":"Nana"}""";
        await new AliasUpdatedMessageHandler(harness.Documents).HandleAsync(aliasUpdated);
        var aliasRequested = """{"memory_id":"m1","chronicle_id":"c1","requested_alias":"Nana"}""";
        await new AliasRequestedMessageHandler(harness.Repository, harness.Guardian).HandleAsync(
            aliasRequested
        );

        Assert.Equal(1, harness.Chat.Calls);
        var history = await harness.Documents.ListAsync("aliasHistory");
        Assert.Single(history);
        Assert.Equal("Nana", history[0]["newAlias"]?.Value<string>());
        var contributor = await harness.Documents.GetAsync("contributors", "contrib-1", "h1");
        Assert.Equal("Nana", contributor?["displayAlias"]?["c1"]?.Value<string>());
    }
}
