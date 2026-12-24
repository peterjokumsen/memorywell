using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class MemoryProcessingTests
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

    private sealed class FakeChat(Func<string, string, string> respond) : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) =>
            Task.FromResult(
                respond(
                    messages.Count > 0 ? messages[0].Content : "",
                    messages.Count > 1 ? messages[1].Content : ""
                )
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
            if (text.Contains("garden", StringComparison.OrdinalIgnoreCase))
                embedding[0] = 1;
            else if (text.Contains("bedtime", StringComparison.OrdinalIgnoreCase))
                embedding[1] = 1;
            else
                embedding[2] = 1;
            return Task.FromResult<IReadOnlyList<float>>(embedding);
        }
    }

    private sealed class WrongEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        ) => Task.FromResult<IReadOnlyList<float>>([0.1f, 0.2f]);
    }

    private sealed class FlakyMirror(int failures) : IMemoryMirror
    {
        private readonly InMemoryMemoryMirror _inner = new();
        public int Attempts { get; private set; }

        public async Task UpsertAsync(
            MemoryDocument memory,
            CancellationToken cancellationToken = default
        )
        {
            Attempts++;
            if (Attempts <= failures)
                throw new InvalidOperationException("transient mirror failure");
            await _inner.UpsertAsync(memory, cancellationToken);
        }

        public IReadOnlyCollection<MemoryDocument> GetDocuments() => _inner.GetDocuments();
    }

    private sealed class FlakyEventPublisher(int failures) : IEventPublisher
    {
        private int _attempts;
        public List<DomainEvent> Events { get; } = [];

        public Task PublishAsync(
            DomainEvent domainEvent,
            CancellationToken cancellationToken = default
        )
        {
            _attempts++;
            if (_attempts <= failures)
                throw new InvalidOperationException("transient publish failure");
            Events.Add(domainEvent);
            return Task.CompletedTask;
        }
    }

    private sealed record Harness(
        InMemoryMemoryStore Store,
        InMemoryMemoryMirror Mirror,
        InMemoryDocumentStore Documents,
        RecordingEventPublisher Events,
        MemoryRepository Repository,
        MemoryProcessingService Processor,
        GuardianProcessingService Guardian,
        DigestService Digest,
        MemoryChangeFeedProcessor ChangeFeed,
        GuardianMessageHandler GuardianHandler,
        MemoryDigestHandler DigestHandler
    );

    private static Harness CreateHarness(Func<string, string, string>? respond = null)
    {
        var store = new InMemoryMemoryStore();
        var mirror = new InMemoryMemoryMirror();
        var documents = new InMemoryDocumentStore();
        var events = new RecordingEventPublisher();
        var chat = new FakeChat(respond ?? DefaultChat);
        var embedding = new FakeEmbedding();
        var repository = new MemoryRepository(
            store,
            mirror,
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var guardian = new GuardianProcessingService(repository, documents, chat, events);
        var processor = new MemoryProcessingService(repository, chat, embedding, guardian, events);
        var digest = new DigestService(repository, documents);
        var changeFeed = new MemoryChangeFeedProcessor(embedding, guardian);
        return new Harness(
            store,
            mirror,
            documents,
            events,
            repository,
            processor,
            guardian,
            digest,
            changeFeed,
            new GuardianMessageHandler(repository, guardian),
            new MemoryDigestHandler(repository, digest)
        );
    }

    private static string DefaultChat(string system, string user)
    {
        if (system.Contains("score a family memory", StringComparison.OrdinalIgnoreCase))
        {
            return user.Contains("unsafe", StringComparison.OrdinalIgnoreCase)
                ? """{"safety":0.9,"sensitivity":0.1,"quality":1,"duplicate":0,"reasons":["safety"]}"""
                : """{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}""";
        }

        return """{"topic":"family","milestone":"first","date":"2026-01-01","aliasChangeRequested":false,"requestedAlias":null}""";
    }

    [Fact]
    public async Task ProcessingPersistsMemoryAndEmbeddingToStoreAndMirror()
    {
        var harness = CreateHarness();

        var saved = await harness.Processor.ProcessAsync(
            new MemoryWriteRequest("c1", "u1", "Nana", "A garden memory", HouseholdId: "h1")
        );

        Assert.False(string.IsNullOrWhiteSpace(saved.Id));
        Assert.Equal("family", saved.Topic);
        Assert.Equal("first", saved.Milestone);
        Assert.Equal("A garden memory", saved.Text);
        Assert.Equal("A garden memory", saved.Body);
        Assert.Equal("Nana", saved.AliasAtWriteTime);
        Assert.Equal("Nana", saved.AuthorAlias);
        Assert.NotNull(saved.Embedding);
        Assert.Equal(EmbeddingDimensions.Size, saved.Embedding!.Count);
        Assert.Equal(1, saved.Embedding[0]);

        var stored = await harness.Repository.GetAsync(saved.Id, "c1");
        Assert.NotNull(stored);
        Assert.Equal(saved.Id, stored!.Id);
        Assert.Single(harness.Mirror.GetDocuments());
        var recorded = Assert.Single(harness.Events.Events, item =>
            item.EventType == "memory.recorded"
        );
        Assert.Equal(Uuid5.Create($"memory.recorded|{saved.Id}").ToString(), recorded.Id);
    }

    [Fact]
    public async Task RepeatedProcessingUpsertsSameMemoryAndEventIdentity()
    {
        var harness = CreateHarness();
        var request = new MemoryWriteRequest("c1", "u1", "Nana", "same memory");

        var first = await harness.Processor.ProcessAsync(request);
        var second = await harness.Processor.ProcessAsync(request);

        Assert.Equal(first.Id, second.Id);
        Assert.Single(await harness.Repository.ListAsync("c1"));
        var recorded = harness
            .Events.Events.Where(item => item.EventType == "memory.recorded")
            .ToArray();
        Assert.Equal(2, recorded.Length);
        Assert.All(recorded, item =>
            Assert.Equal(Uuid5.Create($"memory.recorded|{first.Id}").ToString(), item.Id)
        );
    }

    [Fact]
    public async Task PublishFailureAfterPersistenceIsRetrySafe()
    {
        var store = new InMemoryMemoryStore();
        var mirror = new InMemoryMemoryMirror();
        var chat = new FakeChat(DefaultChat);
        var embedding = new FakeEmbedding();
        var repository = new MemoryRepository(
            store,
            mirror,
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var events = new FlakyEventPublisher(failures: 1);
        var processor = new MemoryProcessingService(
            repository,
            chat,
            embedding,
            guardian: null,
            events
        );
        var request = new MemoryWriteRequest("c1", "u1", "Nana", "retryable memory");

        await Assert.ThrowsAsync<InvalidOperationException>(() => processor.ProcessAsync(request));
        var afterFailure = Assert.Single(await repository.ListAsync("c1"));
        var retried = await processor.ProcessAsync(request);

        Assert.Equal(afterFailure.Id, retried.Id);
        Assert.Single(await repository.ListAsync("c1"));
        Assert.Single(events.Events);
    }

    [Fact]
    public async Task ProcessingServiceUsesExtractedAliasRequestWhenPresent()
    {
        var harness = CreateHarness(
            (system, user) =>
                system.Contains("score a family memory", StringComparison.OrdinalIgnoreCase)
                    ? DefaultChat(system, user)
                    : """{"topic":"family","milestone":null,"date":null,"aliasChangeRequested":true,"requestedAlias":"Nana"}"""
        );

        var saved = await harness.Processor.ProcessAsync(
            new MemoryWriteRequest("c1", "u1", "Granny", "Please call me Nana")
        );

        Assert.True(saved.AliasChangeRequested);
        Assert.Equal("Nana", saved.RequestedAlias);
        Assert.Contains(harness.Events.Events, item => item.EventType == "alias.requested");
    }

    [Fact]
    public async Task RepositoryRetriesTransientFailuresAndUpsertsIdempotently()
    {
        var store = new InMemoryMemoryStore();
        var mirror = new FlakyMirror(failures: 1);
        var repository = new MemoryRepository(
            store,
            mirror,
            attempts: 2,
            retryDelay: TimeSpan.Zero
        );
        var memory = new MemoryDocument
        {
            Id = "m1",
            ChronicleId = "c1",
            ContributorId = "u1",
            Text = "text",
            Body = "text",
            CreatedAt = DateTimeOffset.UtcNow,
        };

        await repository.SaveAsync(memory);
        await repository.SaveAsync(memory);

        Assert.Equal(3, mirror.Attempts);
        Assert.Single(mirror.GetDocuments());
        Assert.Single(await store.ListAsync("c1"));
    }

    [Fact]
    public async Task GuardianFlagPersistenceIsIdempotent()
    {
        var harness = CreateHarness();
        var saved = await harness.Processor.ProcessAsync(
            new MemoryWriteRequest("c1", "u1", "Nana", "This is unsafe content", HouseholdId: "h1")
        );
        Assert.Equal("flagged", saved.GuardianStatus);
        Assert.NotNull(saved.GuardianFlagId);

        await harness.Guardian.ProcessAsync(saved);

        var flags = await harness.Documents.ListAsync("flags");
        Assert.Single(flags);
        Assert.Equal("pending", flags[0]["status"]?.Value<string>());
        Assert.Equal("memory", flags[0]["type"]?.Value<string>());
        Assert.Equal(saved.GuardianFlagId, flags[0]["id"]?.Value<string>());
        var flaggedEvents = harness
            .Events.Events.Where(item => item.EventType == "memory.flagged")
            .ToArray();
        Assert.NotEmpty(flaggedEvents);
        Assert.All(flaggedEvents, item => Assert.Equal(saved.GuardianFlagId, item.Data["flag_id"]));
    }

    [Fact]
    public async Task ValidAliasRequestUpdatesContributorAndRecordsHistoryIdempotently()
    {
        var harness = CreateHarness();
        await harness.Documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Granny" },
            }
        );

        var saved = await harness.Processor.ProcessAsync(
            new MemoryWriteRequest(
                "c1",
                "contrib-1",
                "Granny",
                "Call me Nana",
                HouseholdId: "h1",
                AliasChangeRequested: true,
                RequestedAlias: "Nana"
            )
        );
        await harness.Processor.ProcessAsync(
            new MemoryWriteRequest(
                "c1",
                "contrib-1",
                "Granny",
                "Call me Nana",
                HouseholdId: "h1",
                Id: saved.Id,
                AliasChangeRequested: true,
                RequestedAlias: "Nana"
            )
        );

        var history = await harness.Documents.ListAsync("aliasHistory");
        Assert.Single(history);
        Assert.Equal("Granny", history[0]["previousAlias"]?.Value<string>());
        Assert.Equal("Nana", history[0]["newAlias"]?.Value<string>());
        var contributor = await harness.Documents.GetAsync("contributors", "contrib-1", "h1");
        Assert.Equal("Nana", contributor?["displayAlias"]?["c1"]?.Value<string>());
        var aliasEvents = harness
            .Events.Events.Where(item => item.EventType == "alias.updated")
            .ToArray();
        Assert.NotEmpty(aliasEvents);
        Assert.All(aliasEvents, item =>
            Assert.Equal(Uuid5.Create($"alias.updated|contrib-1|c1|Nana").ToString(), item.Id)
        );
    }

    [Fact]
    public async Task InvalidAliasRequestCreatesAliasFlagWithoutHistory()
    {
        var harness = CreateHarness();
        await harness.Documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Granny" },
            }
        );
        await harness.Documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-2",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Mum" },
            }
        );

        var saved = await harness.Processor.ProcessAsync(
            new MemoryWriteRequest(
                "c1",
                "contrib-1",
                "Granny",
                "Call me Mum",
                HouseholdId: "h1",
                AliasChangeRequested: true,
                RequestedAlias: "Mum"
            )
        );

        var flags = await harness.Documents.ListAsync("flags");
        Assert.Single(flags);
        Assert.Equal("alias", flags[0]["type"]?.Value<string>());
        Assert.Equal("Mum", flags[0]["requestedAlias"]?.Value<string>());
        Assert.Empty(await harness.Documents.ListAsync("aliasHistory"));
        Assert.Equal("alias-pending", saved.GuardianStatus);
        Assert.Contains(harness.Events.Events, item => item.EventType == "alias.requested");
        Assert.DoesNotContain(harness.Events.Events, item => item.EventType == "alias.updated");
    }

    [Fact]
    public async Task RagRetrievesRelevantMemoriesAndPromptContextUsesThem()
    {
        var harness = CreateHarness();
        await harness.Processor.ProcessAsync(
            new MemoryWriteRequest("c1", "u1", "Nana", "garden sunset")
        );
        await harness.Processor.ProcessAsync(
            new MemoryWriteRequest("c1", "u1", "Nana", "bedtime story")
        );
        var embedding = new FakeEmbedding();

        var retrieved = await Rag.RetrieveByTextAsync(
            harness.Repository,
            embedding,
            "c1",
            "u1",
            "garden"
        );
        var context = await new PromptContextService(
            new RagMemoryRetriever(harness.Repository, embedding)
        ).EnrichAsync(new PromptContext("c1", "u1", "Nana"));

        Assert.Equal("garden sunset", retrieved[0]);
        Assert.NotNull(context.Memories);
        Assert.Contains("garden sunset", context.Memories!);
    }

    [Fact]
    public async Task DigestPersistsIdempotentlyAndMessageHandlerGeneratesIt()
    {
        var harness = CreateHarness();
        var saved = await harness.Processor.ProcessAsync(
            new MemoryWriteRequest("c1", "u1", "Nana", "garden sunset")
        );
        await harness.Processor.ProcessAsync(
            new MemoryWriteRequest("c1", "u1", "Nana", "bedtime story")
        );
        var timestamp = DateTimeOffset.UtcNow;

        var first = await harness.Digest.GenerateAsync("c1", "h1", timestamp);
        await harness.Digest.GenerateAsync("c1", "h1", timestamp);
        await harness.DigestHandler.HandleAsync(
            $$"""{"memory_id":"{{saved.Id}}","chronicle_id":"c1","household_id":"h1"}"""
        );

        var digests = await harness.Documents.ListAsync("digests");
        Assert.Single(digests);
        Assert.Equal(2, digests[0]["memoryCount"]?.Value<int>());
        Assert.Equal(2, ((JArray)digests[0]["highlights"]!).Count);
        Assert.Equal(first["id"]?.Value<string>(), digests[0]["id"]?.Value<string>());
    }

    [Fact]
    public async Task ChangeFeedProcessesOnceAndSkipsAlreadyProcessedDocuments()
    {
        var harness = CreateHarness();
        var memory = new MemoryDocument
        {
            Id = "feed-1",
            ChronicleId = "c1",
            ContributorId = "u1",
            AliasAtWriteTime = "Nana",
            AuthorAlias = "Nana",
            Text = "garden memory",
            Body = "garden memory",
            CreatedAt = DateTimeOffset.UtcNow,
        };
        await harness.Repository.SaveAsync(memory);

        var first = await harness.ChangeFeed.ProcessAsync([JObject.FromObject(memory)]);
        var stored = await harness.Repository.GetAsync("feed-1", "c1");
        var second = await harness.ChangeFeed.ProcessAsync([JObject.FromObject(stored!)]);

        Assert.Equal(1, first);
        Assert.Equal(0, second);
        Assert.NotNull(stored!.Embedding);
        Assert.Equal(EmbeddingDimensions.Size, stored.Embedding!.Count);
        Assert.True(stored.ChangeFeedProcessed);
        Assert.Equal("clean", stored.GuardianStatus);
    }

    [Fact]
    public async Task ChangeFeedSkipsMalformedAndUnidentifiedDocuments()
    {
        var harness = CreateHarness();
        var processor = new MemoryChangeFeedProcessor(
            new FakeEmbedding(),
            harness.Guardian,
            new EnablingLogger<MemoryChangeFeedProcessor>()
        );

        var processed = await processor.ProcessAsync([
            new JObject { ["id"] = "" },
            new JObject { ["id"] = new JObject() },
        ]);

        Assert.Equal(0, processed);
    }

    [Fact]
    public async Task GuardianMessageHandlerProcessesKnownMemoryAndRejectsInvalidMessages()
    {
        var harness = CreateHarness();
        var memory = new MemoryDocument
        {
            Id = "msg-1",
            ChronicleId = "c1",
            ContributorId = "u1",
            AliasAtWriteTime = "Nana",
            AuthorAlias = "Nana",
            Text = "garden memory",
            Body = "garden memory",
            Embedding = Enumerable.Repeat(0.1f, EmbeddingDimensions.Size).ToList(),
            CreatedAt = DateTimeOffset.UtcNow,
        };
        await harness.Repository.SaveAsync(memory);

        await harness.GuardianHandler.HandleAsync("""{"memory_id":"msg-1","chronicle_id":"c1"}""");
        var stored = await harness.Repository.GetAsync("msg-1", "c1");

        Assert.Equal("clean", stored!.GuardianStatus);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            harness.GuardianHandler.HandleAsync("""{"chronicle_id":"c1"}""")
        );
        await Assert.ThrowsAnyAsync<System.Text.Json.JsonException>(() =>
            harness.GuardianHandler.HandleAsync("not-json")
        );
    }

    [Fact]
    public async Task EmbeddingDimensionIsValidated()
    {
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            Curator.GenerateEmbeddingAsync("text", new WrongEmbedding())
        );
    }

    [Fact]
    public void PostgresUriConnectionStringIsConvertedForNpgsql()
    {
        var normalized = PostgresConnectionString.Normalize(
            "postgresql://user:p%40ss@pg.example.com:5432/memorywell?sslmode=verify-full"
        );
        var builder = new Npgsql.NpgsqlConnectionStringBuilder(normalized);

        Assert.Equal("pg.example.com", builder.Host);
        Assert.Equal(5432, builder.Port);
        Assert.Equal("memorywell", builder.Database);
        Assert.Equal("user", builder.Username);
        Assert.Equal("p@ss", builder.Password);
        Assert.Equal(Npgsql.SslMode.VerifyFull, builder.SslMode);
        Assert.Equal(
            Npgsql.SslMode.Require,
            new Npgsql.NpgsqlConnectionStringBuilder(
                PostgresConnectionString.Normalize("postgresql://user:pass@pg.example.com/db")
            ).SslMode
        );
        Assert.Equal(
            Npgsql.SslMode.Disable,
            new Npgsql.NpgsqlConnectionStringBuilder(
                PostgresConnectionString.Normalize(
                    "postgresql://user:pass@pg.example.com/db?sslmode=disable"
                )
            ).SslMode
        );
        Assert.Equal(
            "Host=localhost;Database=memorywell",
            PostgresConnectionString.Normalize("Host=localhost;Database=memorywell")
        );
    }

    [Fact]
    public void Uuid5MatchesRfc4122KnownVector()
    {
        // Matches tools/memwell-cli/internal/ids.UUID5(NamespaceURL, "memory-1").
        Assert.Equal(Guid.Parse("3795b8da-2477-5df6-aef3-4d9aaee568b3"), Uuid5.Create("memory-1"));
    }
}
