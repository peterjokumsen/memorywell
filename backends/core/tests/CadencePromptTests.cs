using System.Text.Json;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class CadencePromptTests
{
    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) => Task.FromResult("How are you?");
    }

    private sealed class UnconfiguredChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) => throw new InvalidOperationException("Azure OpenAI not configured");
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        ) => Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private static (CadencePromptService Service, InMemoryDocumentStore Documents) Create(
        IChatCompletionClient? chat = null
    )
    {
        var documents = new InMemoryDocumentStore();
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var cadence = new CadencePromptService(
            documents,
            new RagMemoryRetriever(repository, new FakeEmbedding()),
            chat ?? new FakeChat()
        );
        return (cadence, documents);
    }

    private static JsonElement Data(string json) => JsonDocument.Parse(json).RootElement.Clone();

    [Fact]
    public async Task CheckinDueCreatesANonDuplicatePromptWhenCadenceIsDue()
    {
        var (service, documents) = Create();
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Nana" },
                ["promptCadence"] = new JObject { ["c1"] = "weekly" },
            }
        );

        var data = Data(
            """{"chronicle_id":"c1","contributor_id":"contrib-1","household_id":"h1"}"""
        );
        await service.HandleAsync(data);
        await service.HandleAsync(data);

        var prompts = await documents.ListAsync("prompts");
        Assert.Single(prompts);
        Assert.Equal("Nana", prompts[0]["alias"]?.Value<string>());
        Assert.Equal("How are you?", prompts[0]["question"]?.Value<string>());
        Assert.Equal("pending", prompts[0]["status"]?.Value<string>());
    }

    [Fact]
    public async Task CheckinDueResolvesContributorByUserIdFallback()
    {
        var (service, documents) = Create();
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["userId"] = "user-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Nana" },
                ["promptCadence"] = new JObject { ["c1"] = "weekly" },
            }
        );

        await service.HandleAsync(
            Data("""{"chronicle_id":"c1","contributor_id":"user-1","household_id":"h1"}""")
        );

        var prompt = Assert.Single(await documents.ListAsync("prompts"));
        Assert.Equal("Nana", prompt["alias"]?.Value<string>());
        Assert.Equal("h1", prompt["householdId"]?.Value<string>());
    }

    [Fact]
    public async Task CheckinDueSkipsSuppressedOrNotDueCadences()
    {
        var (service, documents) = Create();
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["promptCadence"] = new JObject { ["c1"] = "none" },
            }
        );

        await service.HandleAsync(Data("""{"chronicle_id":"c1","contributor_id":"contrib-1"}"""));

        Assert.Empty(await documents.ListAsync("prompts"));
    }

    [Fact]
    public async Task CheckinDueSkipsMissingIdentifiersAndUsesEventCadenceFallback()
    {
        var (service, documents) = Create();

        await service.HandleAsync(Data("""{"chronicle_id":"c1"}"""));
        await service.HandleAsync(
            Data(
                """{"chronicle_id":"c1","contributor_id":"unknown-contributor","household_id":"h1","cadence":"weekly","alias":"Guest"}"""
            )
        );

        var prompt = Assert.Single(await documents.ListAsync("prompts"));
        Assert.Equal("Guest", prompt["alias"]?.Value<string>());
        Assert.Equal("weekly", prompt["cadence"]?.Value<string>());
        Assert.Equal("How are you?", prompt["question"]?.Value<string>());
    }

    [Fact]
    public async Task CadencePromptSurvivesUnconfiguredChatModel()
    {
        var (service, _) = Create(new UnconfiguredChat());

        var prompt = await service.HandleAsync(
            Data("""{"chronicle_id":"c1","contributor_id":"u1","cadence":"weekly"}""")
        );

        Assert.NotNull(prompt);
        Assert.True(
            prompt!["question"]?.Type is JTokenType.Null or JTokenType.String
                && string.IsNullOrEmpty(prompt["question"]?.Value<string>())
        );
    }
}
