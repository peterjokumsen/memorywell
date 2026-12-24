using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class MessageHandlerTests
{
    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> m,
            bool json,
            CancellationToken ct = default
        ) =>
            Task.FromResult(
                m[0].Content.Contains("score", StringComparison.OrdinalIgnoreCase)
                    ? """{"safety":0}"""
                    : """{"topic":"family"}"""
            );
    }

    private sealed class CountingEmbedding : IEmbeddingClient
    {
        public int Calls { get; private set; }

        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken ct = default
        )
        {
            Calls++;
            return Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
        }
    }

    private static MemoryDocument Memory(string id = "m1") =>
        new()
        {
            Id = id,
            HouseholdId = "h1",
            ChronicleId = "c1",
            ContributorId = "contrib-1",
            AliasAtWriteTime = "Granny",
            AuthorAlias = "Granny",
            Text = "Which alias?",
            Body = "Which alias?",
            CreatedAt = DateTimeOffset.UtcNow,
        };

    private static Task SeedContributorAsync(InMemoryDocumentStore documents) =>
        documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Granny" },
            }
        );

    private static (
        MemoryRepository Repository,
        InMemoryDocumentStore Documents,
        RecordingEventPublisher Events,
        GuardianProcessingService Guardian
    ) CreateGuardianHarness()
    {
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var documents = new InMemoryDocumentStore();
        var events = new RecordingEventPublisher();
        return (
            repository,
            documents,
            events,
            new GuardianProcessingService(repository, documents, new FakeChat(), events)
        );
    }

    private static async Task AssertAliasHistoryAsync(
        InMemoryDocumentStore documents,
        string previousAlias,
        string newAlias
    )
    {
        var history = await documents.ListAsync("aliasHistory");
        Assert.Single(history);
        Assert.Equal(previousAlias, history[0]["previousAlias"]?.Value<string>());
        Assert.Equal(newAlias, history[0]["newAlias"]?.Value<string>());
        var contributor = await documents.GetAsync("contributors", "contrib-1", "h1");
        Assert.Equal(newAlias, contributor?["displayAlias"]?["c1"]?.Value<string>());
    }

    [Fact]
    public async Task MemoryWriterGeneratesMissingEmbeddingOnce()
    {
        var store = new InMemoryMemoryStore();
        var mirror = new InMemoryMemoryMirror();
        var repository = new MemoryRepository(
            store,
            mirror,
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        await repository.SaveAsync(Memory());
        var embedding = new CountingEmbedding();
        var handler = new MemoryWriterHandler(repository, embedding);

        await handler.HandleAsync("""{"memory_id":"m1","chronicle_id":"c1"}""");
        await handler.HandleAsync("""{"memory_id":"m1","chronicle_id":"c1"}""");

        var saved = await repository.GetAsync("m1", "c1");
        Assert.Equal(1, embedding.Calls);
        Assert.Equal(EmbeddingDimensions.Size, saved!.Embedding!.Count);
        Assert.Single(mirror.GetDocuments());
    }

    [Fact]
    public async Task OwnerReviewHandlerPersistsIdempotentFlag()
    {
        var documents = new InMemoryDocumentStore();
        var handler = new OwnerReviewMessageHandler(documents);
        const string body = """
            {"event_id":"evt-1","memory_id":"m1","flag_id":"flag-1","chronicle_id":"c1",
             "household_id":"h1","contributor_id":"u1","reason":"safety","score":0.9,"status":"pending"}
            """;

        await handler.HandleAsync(body);
        await handler.HandleAsync(body);

        var flags = await documents.ListAsync("flags");
        Assert.Single(flags);
        Assert.Equal("flag-1", flags[0]["id"]?.Value<string>());
        Assert.Equal("m1", flags[0]["memoryId"]?.Value<string>());
        Assert.Equal(0.9, flags[0]["score"]?.Value<double>());
    }

    [Fact]
    public async Task AliasRequestedHandlerValidatesAndRecordsAliasIdempotently()
    {
        var (repository, documents, events, guardian) = CreateGuardianHarness();
        await repository.SaveAsync(Memory());
        await SeedContributorAsync(documents);
        var handler = new AliasRequestedMessageHandler(repository, guardian);
        const string body = """
            {"memory_id":"m1","chronicle_id":"c1","contributor_id":"contrib-1","requested_alias":"Nana"}
            """;

        await handler.HandleAsync(body);
        await handler.HandleAsync(body);

        var history = await documents.ListAsync("aliasHistory");
        Assert.Single(history);
        Assert.Equal("Nana", history[0]["newAlias"]?.Value<string>());
        var contributor = await documents.GetAsync("contributors", "contrib-1", "h1");
        Assert.Equal("Nana", contributor?["displayAlias"]?["c1"]?.Value<string>());
        Assert.Contains(events.Events, item => item.EventType == "alias.updated");
    }

    [Fact]
    public async Task AliasUpdatedHandlerUpdatesContributorAndHistoryIdempotently()
    {
        var documents = new InMemoryDocumentStore();
        await SeedContributorAsync(documents);
        var handler = new AliasUpdatedMessageHandler(documents);
        const string body = """
            {"contributor_id":"contrib-1","chronicle_id":"c1","household_id":"h1",
             "previous_alias":"Granny","display_alias":"Nana","memory_id":"m1"}
            """;

        await handler.HandleAsync(body);
        await handler.HandleAsync(body);

        await AssertAliasHistoryAsync(documents, "Granny", "Nana");
    }

    [Fact]
    public async Task UnknownMemoryMessagesAreIgnoredAndEmptyPayloadsRejected()
    {
        var (repository, documents, _, guardian) = CreateGuardianHarness();
        var writer = new MemoryWriterHandler(
            repository,
            new CountingEmbedding(),
            Microsoft.Extensions.Logging.Abstractions.NullLogger<MemoryWriterHandler>.Instance
        );
        var aliasRequested = new AliasRequestedMessageHandler(
            repository,
            guardian,
            Microsoft
                .Extensions
                .Logging
                .Abstractions
                .NullLogger<AliasRequestedMessageHandler>
                .Instance
        );

        await writer.HandleAsync("""{"memory_id":"missing","chronicle_id":"c1"}""");
        await aliasRequested.HandleAsync("""{"memory_id":"missing","chronicle_id":"c1"}""");
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new MemoryWriterHandler(repository, new CountingEmbedding()).HandleAsync("")
        );

        await new OwnerReviewMessageHandler(documents).HandleAsync("""{"event_id":"evt-only"}""");
        Assert.NotNull(await documents.GetAsync("flags", "evt-only", null));

        await new AliasUpdatedMessageHandler(documents).HandleAsync(
            """{"contributor_id":"missing-contributor","chronicle_id":"c1","previous_alias":"Granny","display_alias":"Nana"}"""
        );
        var history = await documents.ListAsync("aliasHistory");
        Assert.Contains(history, item =>
            item["contributorId"]?.Value<string>() == "missing-contributor"
        );
    }

    [Fact]
    public async Task MessageHandlersRejectMissingRequiredIdentifiers()
    {
        var (repository, documents, _, guardian) = CreateGuardianHarness();

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new MemoryWriterHandler(repository, new CountingEmbedding()).HandleAsync(
                """{"chronicle_id":"c1"}"""
            )
        );
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new AliasRequestedMessageHandler(repository, guardian).HandleAsync(
                """{"chronicle_id":"c1"}"""
            )
        );
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new AliasUpdatedMessageHandler(documents).HandleAsync("""{"contributor_id":"u1"}""")
        );
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new OwnerReviewMessageHandler(documents).HandleAsync(" ")
        );
    }
}
