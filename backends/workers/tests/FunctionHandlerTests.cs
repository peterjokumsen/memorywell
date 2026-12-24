using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Workers.Functions;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Workers.Tests;

public sealed class FunctionHandlerTests
{
    private sealed class EnabledLogger<T> : ILogger<T>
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

    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) =>
            Task.FromResult(
                messages.Count > 0 && messages[0].Content == Guardian.ScoringSystem
                    ? """{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}"""
                    : """{"topic":"family","milestone":null,"date":null,"aliasChangeRequested":false,"requestedAlias":null}"""
            );
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        ) => Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private static (
        MemoryRepository Repository,
        InMemoryDocumentStore Documents,
        GuardianProcessingService Guardian,
        MemoryChangeFeedProcessor Processor
    ) Harness()
    {
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var documents = new InMemoryDocumentStore();
        var chat = new FakeChat();
        var guardian = new GuardianProcessingService(
            repository,
            documents,
            chat,
            new RecordingEventPublisher()
        );
        var processor = new MemoryChangeFeedProcessor(new FakeEmbedding(), guardian);
        return (repository, documents, guardian, processor);
    }

    private static MemoryDocument Memory(string id) =>
        new()
        {
            Id = id,
            HouseholdId = "h1",
            ChronicleId = "c1",
            ContributorId = "u1",
            AliasAtWriteTime = "Nana",
            AuthorAlias = "Nana",
            Text = "garden memory",
            Body = "garden memory",
            CreatedAt = DateTimeOffset.UtcNow,
        };

    [Fact]
    public async Task CosmosChangeFeedFunctionProcessesDocuments()
    {
        var (repository, _, _, processor) = Harness();
        var memory = Memory("feed-fn");
        await repository.SaveAsync(memory);
        var function = new CosmosChangeFeedFunction(
            processor,
            NullLogger<CosmosChangeFeedFunction>.Instance
        );

        await function.Run([], CancellationToken.None);
        var before = await repository.GetAsync("feed-fn", "c1");
        await function.Run([JObject.FromObject(memory)], CancellationToken.None);

        var stored = await repository.GetAsync("feed-fn", "c1");
        Assert.Null(before?.Embedding);
        Assert.NotNull(stored?.Embedding);
        Assert.Equal(EmbeddingDimensions.Size, stored!.Embedding!.Count);
        Assert.True(stored.ChangeFeedProcessed);
    }

    [Fact]
    public async Task QueueTranscriptionFunctionLogsMetadataOnlyAndRejectsMalformedPayloads()
    {
        var documents = new InMemoryDocumentStore();
        var ledger = new ConsumerEventLedger(documents, TimeProvider.System);
        var function = new QueueTranscriptionFunction(
            ledger,
            new EnabledLogger<QueueTranscriptionFunction>()
        );
        var valid =
            """{"id":"evt-1","eventType":"voice.received","subject":"uploads/m1","data":{"memory_id":"m-transcribe","blob_url":"https://example.invalid/audio"}}""";

        await function.Run(valid, CancellationToken.None);
        var malformed = await Assert.ThrowsAsync<InvalidOperationException>(() =>
            function.Run("{bad", CancellationToken.None)
        );

        Assert.Contains("Malformed", malformed.Message, StringComparison.OrdinalIgnoreCase);
        Assert.Single(await documents.ListAsync(DocumentContainers.ConsumerEventsContainer));
    }

    [Fact]
    public async Task QueueGuardianReviewProcessesQueuedMessage()
    {
        var (repository, documents, guardian, _) = Harness();
        var memory = Memory("queue-guardian");
        memory.Embedding = Enumerable.Repeat(0.1f, EmbeddingDimensions.Size).ToList();
        await repository.SaveAsync(memory);
        var ledger = new ConsumerEventLedger(documents, TimeProvider.System);
        var function = new QueueGuardianReviewFunction(
            new GuardianMessageHandler(repository, guardian),
            ledger,
            NullLogger<QueueGuardianReviewFunction>.Instance
        );
        var message =
            """{"id":"evt-g","eventType":"memory.recorded","subject":"memories/queue-guardian","data":{"memory_id":"queue-guardian","chronicle_id":"c1"}}""";

        await function.Run(message, CancellationToken.None);

        var stored = await repository.GetAsync("queue-guardian", "c1");
        Assert.Equal("clean", stored!.GuardianStatus);
        Assert.Single(await documents.ListAsync(DocumentContainers.ConsumerEventsContainer));
    }
}
