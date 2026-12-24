using System.Text.Json;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Workers.Functions;
using Microsoft.Extensions.Logging.Abstractions;

namespace MemoryWell.Workers.Tests;

public sealed class StorageQueueProcessingFunctionTests
{
    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> m,
            bool json,
            CancellationToken ct = default
        ) =>
            Task.FromResult(
                m[0].Content == Guardian.ScoringSystem
                    ? """{"safety":0}"""
                    : """{"topic":"family"}"""
            );
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken ct = default
        ) => Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private sealed class Harness
    {
        public InMemoryMemoryStore Store { get; } = new();
        public InMemoryDocumentStore Documents { get; } = new();
        public MemoryRepository Repository { get; }
        public ConsumerEventLedger Ledger { get; }

        public Harness()
        {
            Repository = new MemoryRepository(
                Store,
                new InMemoryMemoryMirror(),
                attempts: 1,
                retryDelay: TimeSpan.Zero
            );
            Ledger = new ConsumerEventLedger(Documents, TimeProvider.System);
        }
    }

    private static string EventJson(string id, string eventType, object data) =>
        JsonSerializer.Serialize(
            new
            {
                id,
                eventType,
                subject = "test/subject",
                data,
            }
        );

    [Fact]
    public async Task AllQueueConsumersProcessTheirOwnedEventsAndSkipDuplicates()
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
                ["promptCadence"] = new Newtonsoft.Json.Linq.JObject { ["c1"] = "weekly" },
            }
        );
        var chat = new FakeChat();
        var guardian = new GuardianProcessingService(
            harness.Repository,
            harness.Documents,
            chat,
            new RecordingEventPublisher()
        );
        var cadence = new CadencePromptService(
            harness.Documents,
            new RagMemoryRetriever(harness.Repository, new FakeEmbedding()),
            chat
        );
        var digest = new DigestService(harness.Repository, harness.Documents);
        var writer = new QueueMemoryWriterFunction(
            new MemoryWriterHandler(harness.Repository, new FakeEmbedding()),
            harness.Ledger,
            NullLogger<QueueMemoryWriterFunction>.Instance
        );
        var digestFunction = new QueueMemoryDigestFunction(
            new MemoryDigestHandler(harness.Repository, digest),
            harness.Ledger,
            NullLogger<QueueMemoryDigestFunction>.Instance
        );
        var guardianFunction = new QueueGuardianReviewFunction(
            new GuardianMessageHandler(harness.Repository, guardian),
            harness.Ledger,
            NullLogger<QueueGuardianReviewFunction>.Instance
        );
        var ownerReview = new QueueOwnerReviewFunction(
            new OwnerReviewMessageHandler(harness.Documents),
            harness.Ledger,
            NullLogger<QueueOwnerReviewFunction>.Instance
        );
        var aliasRequested = new QueueAliasRequestedFunction(
            new AliasRequestedMessageHandler(harness.Repository, guardian),
            harness.Ledger,
            NullLogger<QueueAliasRequestedFunction>.Instance
        );
        var aliasUpdated = new QueueAliasUpdatedFunction(
            new AliasUpdatedMessageHandler(harness.Documents),
            harness.Ledger,
            NullLogger<QueueAliasUpdatedFunction>.Instance
        );
        var cadenceFunction = new QueueCadenceFunction(
            cadence,
            harness.Ledger,
            NullLogger<QueueCadenceFunction>.Instance
        );
        var transcription = new QueueTranscriptionFunction(
            harness.Ledger,
            NullLogger<QueueTranscriptionFunction>.Instance
        );

        var recorded = EventJson(
            "evt-recorded",
            "memory.recorded",
            new
            {
                memory_id = "m-fn",
                chronicle_id = "c1",
                contributor_id = "contrib-1",
                household_id = "h1",
            }
        );
        await writer.Run(recorded, CancellationToken.None);
        await digestFunction.Run(recorded, CancellationToken.None);
        await guardianFunction.Run(recorded, CancellationToken.None);
        await writer.Run(recorded, CancellationToken.None);
        await ownerReview.Run(
            EventJson(
                "evt-flagged",
                "memory.flagged",
                new
                {
                    memory_id = "m-fn",
                    chronicle_id = "c1",
                    reason = "safety",
                    score = 0.9,
                }
            ),
            CancellationToken.None
        );
        await aliasRequested.Run(
            EventJson(
                "evt-alias-requested",
                "alias.requested",
                new
                {
                    memory_id = "m-fn",
                    chronicle_id = "c1",
                    requested_alias = "Nana",
                }
            ),
            CancellationToken.None
        );
        await aliasUpdated.Run(
            EventJson(
                "evt-alias-updated",
                "alias.updated",
                new
                {
                    contributor_id = "contrib-1",
                    chronicle_id = "c1",
                    household_id = "h1",
                    previous_alias = "Granny",
                    display_alias = "Nana",
                }
            ),
            CancellationToken.None
        );
        await cadenceFunction.Run(
            EventJson(
                "evt-cadence",
                "checkin.due",
                new
                {
                    chronicle_id = "c1",
                    contributor_id = "contrib-1",
                    household_id = "h1",
                }
            ),
            CancellationToken.None
        );
        await transcription.Run(
            EventJson(
                "evt-voice",
                "voice.received",
                new { memory_id = "m-fn", blob_url = "https://example.invalid/voice" }
            ),
            CancellationToken.None
        );

        var saved = await harness.Repository.GetAsync("m-fn", "c1");
        Assert.NotNull(saved?.Embedding);
        Assert.Single(await harness.Documents.ListAsync("digests"));
        Assert.Single(await harness.Documents.ListAsync("flags"));
        Assert.Single(await harness.Documents.ListAsync("prompts"));
        Assert.Single(await harness.Documents.ListAsync("aliasHistory"));
        Assert.Equal(
            8,
            (await harness.Documents.ListAsync(DocumentContainers.ConsumerEventsContainer)).Count
        );
    }

    [Fact]
    public async Task DuplicateReplayDoesNotRepeatBusinessSideEffects()
    {
        var harness = new Harness();
        var memory = new MemoryDocument
        {
            Id = "m-dup",
            HouseholdId = "h1",
            ChronicleId = "c1",
            ContributorId = "contrib-1",
            AliasAtWriteTime = "Granny",
            AuthorAlias = "Granny",
            Text = "Replay safety",
            Body = "Replay safety",
            CreatedAt = DateTimeOffset.UtcNow,
        };
        await harness.Repository.SaveAsync(memory);
        var writer = new QueueMemoryWriterFunction(
            new MemoryWriterHandler(harness.Repository, new FakeEmbedding()),
            harness.Ledger,
            NullLogger<QueueMemoryWriterFunction>.Instance
        );
        var message = EventJson(
            "evt-dup",
            "memory.recorded",
            new { memory_id = "m-dup", chronicle_id = "c1" }
        );

        await writer.Run(message, CancellationToken.None);
        await writer.Run(message, CancellationToken.None);

        Assert.Single(
            await harness.Documents.ListAsync(DocumentContainers.ConsumerEventsContainer)
        );
    }

    [Fact]
    public async Task DefaultConsumerRejectsMalformedOversizedAndMismatchedMessagesBeforeSideEffects()
    {
        var documents = new InMemoryDocumentStore();
        var ledger = new ConsumerEventLedger(documents, TimeProvider.System);
        var function = new QueueTranscriptionFunction(
            ledger,
            NullLogger<QueueTranscriptionFunction>.Instance
        );

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            function.Run("{bad", CancellationToken.None)
        );
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            function.Run(
                EventJson("evt-wrong", "memory.recorded", new { memory_id = "m1" }),
                CancellationToken.None
            )
        );
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            function.Run(
                EventJson(
                    "evt-big",
                    "voice.received",
                    new
                    {
                        memory_id = "m1",
                        blob = new string('x', EventGridEnvelopeAdapter.MaxMessageBytes),
                    }
                ),
                CancellationToken.None
            )
        );
        Assert.Empty(await documents.ListAsync(DocumentContainers.ConsumerEventsContainer));
    }
}
