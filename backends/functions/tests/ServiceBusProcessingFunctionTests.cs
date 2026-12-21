using Azure.Messaging.ServiceBus;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Functions.Functions;
using Microsoft.Extensions.Logging.Abstractions;

namespace MemoryWell.Functions.Tests;

public sealed class ServiceBusProcessingFunctionTests
{
    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(IReadOnlyList<ChatMessage> m, bool json, CancellationToken ct = default) =>
            Task.FromResult(m[0].Content == Guardian.ScoringSystem ? """{"safety":0}""" : """{"topic":"family"}""");
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(string text, CancellationToken ct = default) =>
            Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private sealed class Harness
    {
        public InMemoryMemoryStore Store { get; } = new();
        public InMemoryDocumentStore Documents { get; } = new();
        public MemoryRepository Repository { get; }

        public Harness()
        {
            Repository = new MemoryRepository(Store, new InMemoryMemoryMirror(), attempts: 1, retryDelay: TimeSpan.Zero);
        }
    }

    private static ServiceBusReceivedMessage Message(string body) =>
        ServiceBusModelFactory.ServiceBusReceivedMessage(body: BinaryData.FromString(body));

    [Fact]
    public async Task ServiceBusProcessingFunctionsInvokeEachHandler()
    {
        var harness = new Harness();
        var memory = new MemoryDocument
        {
            Id = "m-fn",
            HouseholdId = "h1",
            ChronicleId = "c1",
            ContributorId = "contrib-1",
            AliasAtWriteTime = "Granny",
            AuthorAlias = "Granny",
            Text = "Which alias?",
            Body = "Which alias?",
            CreatedAt = DateTimeOffset.UtcNow,
        };
        await harness.Repository.SaveAsync(memory);
        await harness.Documents.UpsertAsync(
            "contributors",
            new Newtonsoft.Json.Linq.JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new Newtonsoft.Json.Linq.JObject { ["c1"] = "Granny" },
            });
        var chat = new FakeChat();
        var guardian = new GuardianProcessingService(
            harness.Repository,
            harness.Documents,
            chat,
            new RecordingEventPublisher());
        var digest = new DigestService(harness.Repository, harness.Documents);
        var functions = new ServiceBusProcessingFunctions(
            new MemoryWriterHandler(harness.Repository, new FakeEmbedding()),
            new MemoryDigestHandler(harness.Repository, digest),
            new OwnerReviewMessageHandler(harness.Documents),
            new AliasRequestedMessageHandler(harness.Repository, guardian),
            new AliasUpdatedMessageHandler(harness.Documents),
            NullLogger<ServiceBusProcessingFunctions>.Instance);

        await functions.MemoryWriter(
            Message("""{"memory_id":"m-fn","chronicle_id":"c1"}"""),
            CancellationToken.None);
        await functions.MemoryDigest(
            Message("""{"memory_id":"m-fn","chronicle_id":"c1"}"""),
            CancellationToken.None);
        await functions.OwnerReview(
            Message("""{"memory_id":"m-fn","chronicle_id":"c1","reason":"safety","score":0.9}"""),
            CancellationToken.None);
        await functions.AliasRequested(
            Message("""{"memory_id":"m-fn","chronicle_id":"c1","requested_alias":"Nana"}"""),
            CancellationToken.None);
        await functions.AliasUpdated(
            Message("""{"contributor_id":"contrib-1","chronicle_id":"c1","household_id":"h1","previous_alias":"Granny","display_alias":"Nana"}"""),
            CancellationToken.None);

        var saved = await harness.Repository.GetAsync("m-fn", "c1");
        Assert.NotNull(saved?.Embedding);
        Assert.Single(await harness.Documents.ListAsync("digests"));
        Assert.Single(await harness.Documents.ListAsync("flags"));
        Assert.Single(await harness.Documents.ListAsync("aliasHistory"));
    }
}
