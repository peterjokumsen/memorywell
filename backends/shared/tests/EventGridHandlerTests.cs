using System.Text.Json;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class EventGridHandlerTests
{
    private sealed class RecordingBus : IServiceBusPublisher
    {
        public List<(string Entity, IReadOnlyDictionary<string, object?> Payload, string? MessageId)> Sent { get; } = [];

        public Task PublishAsync(
            string entity,
            IReadOnlyDictionary<string, object?> payload,
            string? messageId = null,
            CancellationToken cancellationToken = default)
        {
            Sent.Add((entity, payload, messageId));
            return Task.CompletedTask;
        }
    }

    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default) =>
            Task.FromResult("How are you?");
    }

    private sealed class UnconfiguredChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default) =>
            throw new InvalidOperationException("Azure OpenAI not configured");
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default) =>
            Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private static (EventGridHandlerService Service, RecordingBus Bus, InMemoryDocumentStore Documents) Create()
    {
        var bus = new RecordingBus();
        var documents = new InMemoryDocumentStore();
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero);
        var cadence = new CadencePromptService(
            documents,
            new RagMemoryRetriever(repository, new FakeEmbedding()),
            new FakeChat());
        return (new EventGridHandlerService(bus, documents, cadence), bus, documents);
    }

    private static JsonElement Event(string eventType, object data)
    {
        var json = JsonSerializer.Serialize(new
        {
            id = "evt-1",
            eventType,
            subject = "test/subject",
            data,
        });
        return JsonElement.Parse(json);
    }

    [Fact]
    public async Task CheckinDueCreatesANonDuplicatePromptWhenCadenceIsDue()
    {
        var (service, _, documents) = Create();
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Nana" },
                ["promptCadence"] = new JObject { ["c1"] = "weekly" },
            });

        var eventElement = Event("checkin.due", new
        {
            chronicle_id = "c1",
            contributor_id = "contrib-1",
            household_id = "h1",
        });
        await service.HandleAsync("checkin-due", eventElement);
        await service.HandleAsync("checkin-due", eventElement);

        var prompts = await documents.ListAsync("prompts");
        Assert.Single(prompts);
        Assert.Equal("Nana", prompts[0]["alias"]?.Value<string>());
        Assert.Equal("How are you?", prompts[0]["question"]?.Value<string>());
        Assert.Equal("pending", prompts[0]["status"]?.Value<string>());
    }

    [Fact]
    public async Task CheckinDueResolvesContributorByUserIdFallback()
    {
        var (service, _, documents) = Create();
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["userId"] = "user-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Nana" },
                ["promptCadence"] = new JObject { ["c1"] = "weekly" },
            });

        await service.HandleAsync(
            "checkin-due",
            Event("checkin.due", new
            {
                chronicle_id = "c1",
                contributor_id = "user-1",
                household_id = "h1",
            }));

        var prompts = await documents.ListAsync("prompts");
        var prompt = Assert.Single(prompts);
        Assert.Equal("Nana", prompt["alias"]?.Value<string>());
        Assert.Equal("h1", prompt["householdId"]?.Value<string>());
    }

    [Fact]
    public async Task CheckinDueSkipsSuppressedOrNotDueCadences()
    {
        var (service, _, documents) = Create();
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["promptCadence"] = new JObject { ["c1"] = "none" },
            });

        await service.HandleAsync(
            "checkin-due",
            Event("checkin.due", new { chronicle_id = "c1", contributor_id = "contrib-1" }));

        Assert.Empty(await documents.ListAsync("prompts"));
    }

    [Fact]
    public async Task BridgeHandlersPublishToTheExpectedServiceBusEntities()
    {
        var (service, bus, _) = Create();
        var voice = Event("voice.received", new { memory_id = "m1", blob_url = "https://blob/voice" });

        await service.HandleAsync("voice-received", voice);
        await service.HandleAsync("memory-recorded", Event("memory.recorded", new { memory_id = "m1" }));
        await service.HandleAsync("alias-requested", Event("alias.requested", new { contributor_id = "u1" }));
        await service.HandleAsync("alias-updated", Event("alias.updated", new { contributor_id = "u1" }));

        Assert.Equal(
            ["transcription", "memory.recorded", "alias.requested", "alias.updated"],
            bus.Sent.Select(item => item.Entity).ToArray());
        Assert.Equal("m1", bus.Sent[0].Payload["memory_id"]);
        Assert.Equal("https://blob/voice", bus.Sent[0].Payload["blob_url"]);
        Assert.Equal("evt-1", bus.Sent[0].MessageId);
        Assert.Equal("evt-1", bus.Sent[0].Payload["event_id"]);
    }

    [Fact]
    public async Task MemoryFlaggedHandlerPersistsIdempotentReviewFlag()
    {
        var (service, _, documents) = Create();
        var flagged = Event("memory.flagged", new
        {
            memory_id = "m1",
            flag_id = "flag-1",
            chronicle_id = "c1",
            contributor_id = "u1",
            reason = "safety",
            score = 0.9,
            author_alias = "Nana",
            content_preview = "preview",
        });

        await service.HandleAsync("memory-flagged", flagged);
        await service.HandleAsync("memory-flagged", flagged);

        var flags = await documents.ListAsync("flags");
        Assert.Single(flags);
        Assert.Equal("flag-1", flags[0]["id"]?.Value<string>());
        Assert.Equal("m1", flags[0]["memoryId"]?.Value<string>());
        Assert.Equal("pending", flags[0]["status"]?.Value<string>());
        Assert.Equal(0.9, flags[0]["score"]?.Value<double>());
    }

    [Fact]
    public async Task MemoryFlaggedHandlerDoesNotOverwriteResolvedReviewState()
    {
        var (service, _, documents) = Create();
        var flagged = Event("memory.flagged", new
        {
            memory_id = "m1",
            chronicle_id = "c1",
            reason = "safety",
            score = 0.9,
        });
        await service.HandleAsync("memory-flagged", flagged);
        var stored = await documents.GetAsync("flags", Uuid5.Create("flag|memory|m1").ToString(), "c1");
        Assert.NotNull(stored);
        stored!["status"] = "approved";
        await documents.UpsertAsync("flags", stored);

        await service.HandleAsync("memory-flagged", flagged);

        var reloaded = await documents.GetAsync("flags", Uuid5.Create("flag|memory|m1").ToString(), "c1");
        Assert.Equal("approved", reloaded?["status"]?.Value<string>());
        Assert.Equal("safety", reloaded?["reason"]?.Value<string>());
    }

    [Fact]
    public async Task MemoryFlaggedUsesGuardianDeterministicIdWhenFlagIdAbsent()
    {
        var (service, _, documents) = Create();

        await service.HandleAsync(
            "memory-flagged",
            Event("memory.flagged", new { memory_id = "m2", chronicle_id = "c1" }));

        var flags = await documents.ListAsync("flags");
        Assert.Single(flags);
        Assert.Equal(Uuid5.Create("flag|memory|m2").ToString(), flags[0]["id"]?.Value<string>());
    }

    [Fact]
    public async Task BridgePayloadConvertsNestedJsonValues()
    {
        var (service, bus, _) = Create();
        var data = new Dictionary<string, object?>
        {
            ["memory_id"] = "m-rich",
            ["count"] = 42L,
            ["ratio"] = 0.5,
            ["active"] = true,
            ["disabled"] = false,
            ["empty"] = null,
            ["tags"] = new[] { "a", "b" },
            ["nested"] = new Dictionary<string, object?> { ["kind"] = "value" },
        };

        await service.HandleAsync("memory-recorded", Event("memory.recorded", data));

        var payload = Assert.Single(bus.Sent).Payload;
        Assert.Equal(42L, payload["count"]);
        Assert.Equal(0.5, payload["ratio"]);
        Assert.True((bool)payload["active"]!);
        Assert.False((bool)payload["disabled"]!);
        Assert.Null(payload["empty"]);
        Assert.Equal(["a", "b"], (object?[])payload["tags"]!);
        Assert.Equal("value", ((Dictionary<string, object?>)payload["nested"]!)["kind"]);
    }

    [Fact]
    public async Task CheckinDueSkipsMissingIdentifiersAndUsesEventCadenceFallback()
    {
        var (service, _, documents) = Create();

        await service.HandleAsync("checkin-due", Event("checkin.due", new { chronicle_id = "c1" }));
        await service.HandleAsync(
            "checkin-due",
            Event("checkin.due", new
            {
                chronicle_id = "c1",
                contributor_id = "unknown-contributor",
                household_id = "h1",
                cadence = "weekly",
                alias = "Guest",
            }));

        var prompts = await documents.ListAsync("prompts");
        Assert.Single(prompts);
        Assert.Equal("Guest", prompts[0]["alias"]?.Value<string>());
        Assert.Equal("weekly", prompts[0]["cadence"]?.Value<string>());
        Assert.Equal("How are you?", prompts[0]["question"]?.Value<string>());
    }

    [Fact]
    public async Task CadencePromptSurvivesUnconfiguredChatModel()
    {
        var documents = new InMemoryDocumentStore();
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero);
        var cadence = new CadencePromptService(
            documents,
            new RagMemoryRetriever(repository, new FakeEmbedding()),
            new UnconfiguredChat());
        var data = JsonElement.Parse("""{"chronicle_id":"c1","contributor_id":"u1","cadence":"weekly"}""");

        var prompt = await cadence.HandleAsync(data);

        Assert.NotNull(prompt);
        Assert.True(prompt!["question"]?.Type is JTokenType.Null or JTokenType.String && string.IsNullOrEmpty(prompt["question"]?.Value<string>()));
    }

    [Fact]
    public async Task UnknownHandlerIsRejected()
    {
        var (service, _, _) = Create();

        Assert.True(EventGridHandlerService.IsKnownHandler("memory-recorded"));
        Assert.False(EventGridHandlerService.IsKnownHandler("unknown"));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(
            () => service.HandleAsync("unknown", Event("memory.recorded", new { })));
    }
}
