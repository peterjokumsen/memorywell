using MemoryWell.Bff.Services;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffMemoryProcessingTests
{
    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) =>
            Task.FromResult(
                messages.Count > 0
                && messages[0]
                    .Content.Contains("score a family memory", StringComparison.OrdinalIgnoreCase)
                    ? """{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}"""
                    : """{"topic":"family","milestone":"first","date":"2026-12-21","aliasChangeRequested":false,"requestedAlias":null}"""
            );
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        )
        {
            var embedding = new float[EmbeddingDimensions.Size];
            embedding[0] = 1;
            return Task.FromResult<IReadOnlyList<float>>(embedding);
        }
    }

    private static AuthenticatedPrincipal Owner() => BffTestHelpers.Principal();

    [Fact]
    public async Task WebMemoryCreateRoutesThroughProcessingAndIsReadableThroughTheBffStore()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedMembershipAsync(store, "h1", "user-1", "Owner");
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c1",
                ["householdId"] = "h1",
                ["name"] = "Mila",
            },
            CancellationToken.None
        );
        var documents = new BffDocumentStore(store);
        var events = new RecordingEventPublisher();
        var repository = new MemoryRepository(
            new BffMemoryStore(store),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var chat = new FakeChat();
        var guardian = new GuardianProcessingService(repository, documents, chat, events);
        var processor = new MemoryProcessingService(
            repository,
            chat,
            new FakeEmbedding(),
            guardian,
            events
        );
        var service = new BffCrudService(store, new BffAuthorizationService(store), processor);

        var created = await service.CollectionAsync(
            Owner(),
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["id"] = "caller-id",
                ["createdAt"] = "caller-time",
                ["chronicleId"] = "c1",
                ["contributorId"] = "user-1",
                ["alias"] = "Nana",
                ["text"] = "A garden memory",
            },
            CancellationToken.None
        );
        var listed = await service.CollectionAsync(
            Owner(),
            "memories",
            "GET",
            new Dictionary<string, string> { ["chronicleId"] = "c1" },
            null,
            CancellationToken.None
        );

        Assert.Equal(201, created.StatusCode);
        var createdDocument = JObject.Parse(created.Body);
        Assert.NotEqual("caller-id", createdDocument["id"]?.Value<string>());
        Assert.Equal("A garden memory", createdDocument["text"]?.Value<string>());
        Assert.Equal("A garden memory", createdDocument["body"]?.Value<string>());
        Assert.Equal("family", createdDocument["topic"]?.Value<string>());
        Assert.Equal(1536, ((JArray)createdDocument["embedding"]!).Count);
        Assert.Contains(events.Events, item => item.EventType == "memory.recorded");

        var memories = JArray.Parse(listed.Body);
        Assert.Single(memories);
        Assert.Equal("A garden memory", memories[0]["text"]?.Value<string>());
    }

    [Fact]
    public async Task WebMemoryCreateRequiresChronicleId()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedMembershipAsync(store, "h1", "user-1", "Owner");
        var documents = new BffDocumentStore(store);
        var events = new RecordingEventPublisher();
        var repository = new MemoryRepository(
            new BffMemoryStore(store),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var chat = new FakeChat();
        var processor = new MemoryProcessingService(
            repository,
            chat,
            new FakeEmbedding(),
            new GuardianProcessingService(repository, documents, chat, events),
            events
        );
        var service = new BffCrudService(store, new BffAuthorizationService(store), processor);

        var result = await service.CollectionAsync(
            Owner(),
            "memories",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["text"] = "No chronicle" },
            CancellationToken.None
        );

        Assert.Equal(400, result.StatusCode);
    }
}
