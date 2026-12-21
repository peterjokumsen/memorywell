using Azure.Messaging.ServiceBus;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Functions.Functions;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Functions.Tests;

public sealed class FunctionHandlerTests
{
    private sealed class EnabledLogger<T> : ILogger<T>
    {
        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;
        public bool IsEnabled(LogLevel logLevel) => true;
        public void Log<TState>(
            LogLevel logLevel,
            EventId eventId,
            TState state,
            Exception? exception,
            Func<TState, Exception?, string> formatter)
        {
        }
    }

    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default) =>
            Task.FromResult(
                messages.Count > 0 && messages[0].Content == Guardian.ScoringSystem
                    ? """{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}"""
                    : """{"topic":"family","milestone":null,"date":null,"aliasChangeRequested":false,"requestedAlias":null}""");
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default) =>
            Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private static (MemoryRepository Repository, GuardianProcessingService Guardian, MemoryChangeFeedProcessor Processor)
        Harness()
    {
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero);
        var documents = new InMemoryDocumentStore();
        var chat = new FakeChat();
        var guardian = new GuardianProcessingService(repository, documents, chat, new RecordingEventPublisher());
        var processor = new MemoryChangeFeedProcessor(new FakeEmbedding(), guardian);
        return (repository, guardian, processor);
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
        var (repository, _, processor) = Harness();
        var memory = Memory("feed-fn");
        await repository.SaveAsync(memory);
        var function = new CosmosChangeFeedFunction(
            processor,
            NullLogger<CosmosChangeFeedFunction>.Instance);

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
    public void ServiceBusTranscriptionFunctionLogsMetadataOnly()
    {
        var function = new ServiceBusTranscriptionFunction(new EnabledLogger<ServiceBusTranscriptionFunction>());
        var message = ServiceBusModelFactory.ServiceBusReceivedMessage(
            body: BinaryData.FromString("""{"memory_id":"m-transcribe","blob_url":"https://example.invalid/audio"}"""),
            messageId: "msg-1");

        var valid = Record.Exception(() => function.Run(message));
        var invalid = ServiceBusModelFactory.ServiceBusReceivedMessage(
            body: BinaryData.FromString("{bad"), messageId: "msg-2");
        var malformed = Record.Exception(() => function.Run(invalid));

        Assert.Null(valid);
        Assert.Null(malformed);
    }

    [Fact]
    public async Task ServiceBusGuardianFunctionProcessesQueuedMessage()
    {
        var (repository, guardian, _) = Harness();
        var memory = Memory("bus-fn");
        memory.Embedding = Enumerable.Repeat(0.1f, EmbeddingDimensions.Size).ToList();
        await repository.SaveAsync(memory);
        var handler = new GuardianMessageHandler(repository, guardian);
        var function = new ServiceBusGuardianFunction(handler, NullLogger<ServiceBusGuardianFunction>.Instance);
        var message = ServiceBusModelFactory.ServiceBusReceivedMessage(
            body: BinaryData.FromString("""{"memory_id":"bus-fn","chronicle_id":"c1"}"""));

        await function.Run(message, CancellationToken.None);

        var stored = await repository.GetAsync("bus-fn", "c1");
        Assert.Equal("clean", stored!.GuardianStatus);
    }
}
