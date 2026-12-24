using System.Net;
using System.Net.Http;
using System.Text.Json;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Services;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Primitives;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class AiUsageTests
{
    private sealed class StubConfiguration(Dictionary<string, string?> values) : IConfiguration
    {
        public string? this[string key]
        {
            get => values.GetValueOrDefault(key);
            set => values[key] = value;
        }

        public IEnumerable<IConfigurationSection> GetChildren() => [];

        public IChangeToken GetReloadToken() => new CancellationChangeToken(CancellationToken.None);

        public IConfigurationSection GetSection(string key) => throw new NotSupportedException();
    }

    private sealed class JsonHttpHandler(Func<HttpRequestMessage, string> respond)
        : HttpMessageHandler
    {
        public int Calls { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken
        )
        {
            Calls++;
            return Task.FromResult(
                new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = new StringContent(respond(request)),
                }
            );
        }
    }

    private sealed class StubChat(Func<string, string, string> respond) : IChatCompletionClient
    {
        public int Calls { get; private set; }

        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        )
        {
            Calls++;
            return Task.FromResult(respond(messages[0].Content, messages[^1].Content));
        }
    }

    private sealed class StubEmbedding(Func<string, int, IReadOnlyList<float>> respond)
        : IEmbeddingClient
    {
        public int Calls { get; private set; }

        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        )
        {
            Calls++;
            return Task.FromResult(respond(text, Calls));
        }
    }

    private sealed class ThrowingChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) => throw new AiQuotaExceededException("hh-test", "guardian", "household-cost");
    }

    private sealed class ThrowingEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        ) => throw new AiQuotaExceededException("hh-test", "embedding", "household-cost");
    }

    private sealed class QuotaForTextEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        )
        {
            if (text.Contains("quota", StringComparison.Ordinal))
                throw new AiQuotaExceededException("hh-test", "embedding", "household-cost");
            return Task.FromResult<IReadOnlyList<float>>(
                Enumerable.Repeat(0.1f, EmbeddingDimensions.Size).ToArray()
            );
        }
    }

    private sealed class DelegateEmbedding(
        Func<string, CancellationToken, Task<IReadOnlyList<float>>> run
    ) : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        ) => run(text, cancellationToken);
    }

    private sealed class EnabledLogger : ILogger<AiUsageTracker>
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

    private sealed class FixedRetriever : IMemoryRetriever
    {
        public Task<IReadOnlyList<string>> RetrieveAsync(
            string chronicleId,
            string contributorId,
            string query,
            int topK = 5,
            string? householdId = null,
            CancellationToken cancellationToken = default
        ) => Task.FromResult<IReadOnlyList<string>>([]);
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

    private static StubConfiguration Configured()
    {
        return new StubConfiguration(
            new Dictionary<string, string?>
            {
                ["AZURE_OPENAI_ENDPOINT"] = "https://example.openai.azure.com/",
                ["AZURE_OPENAI_API_KEY"] = "test-key",
                ["AZURE_OPENAI_DEPLOYMENT"] = "gpt-4o-mini",
                ["AZURE_OPENAI_EMBEDDING_DEPLOYMENT"] = "text-embedding-3-small",
            }
        );
    }

    [Fact]
    public void PricingUsesVersionedCostEstimates()
    {
        Assert.Equal("2026-12", AiPricing.Version);
        Assert.Equal(0.00015m + 0.0003m, AiPricing.EstimateChat("gpt-4o-mini", 1000, 500));
        Assert.Equal(0.00002m, AiPricing.EstimateEmbedding("text-embedding-3-small", 1000));
        Assert.Equal(0.0001m, AiPricing.EstimateAudio("whisper-1", 1));
        Assert.Equal(0.15m, AiPricing.EstimateChat("gpt-4o-mini", 1_000_000, 0));
    }

    [Fact]
    public void TrackerRecordsPseudonymousHouseholdAndAgentOnly()
    {
        var tracker = new AiUsageTracker(new AiQuotaOptions());
        using (AiCallContext.Begin("family-123", "curator"))
        {
            using var lease = tracker.BeginCall("family-123", "curator", AiUsageKind.Chat);
            lease.Complete("gpt-4o-mini", 1000, 500);
        }

        var record = Assert.Single(tracker.GetRecords());
        Assert.Equal(AiPricing.Version, record.PricingVersion);
        Assert.Equal(AiPseudonym.For("family-123"), record.HouseholdHash);
        Assert.Equal("curator", record.Agent);
        Assert.Equal(1000, record.PromptTokens);
        Assert.Equal(500, record.CompletionTokens);
        Assert.Equal(1500, record.TotalTokens);
        Assert.Equal(1, record.Requests);
        Assert.True(record.EstimatedCost > 0);
        Assert.DoesNotContain("family-123", record.HouseholdHash);
        Assert.DoesNotContain("family-123", record.Agent);
    }

    [Fact]
    public void QuotaEnforcesHouseholdAndAgentLimitsAndResetsDaily()
    {
        var now = new DateTimeOffset(2026, 12, 21, 10, 0, 0, TimeSpan.Zero);
        var tracker = new AiUsageTracker(
            new AiQuotaOptions
            {
                DailyCostLimitPerHousehold = 10m,
                DailyRequestLimitPerHousehold = 2,
                DefaultAgentDailyCostLimit = 10m,
                DefaultAgentDailyRequestLimit = 10,
            },
            now: () => now
        );

        using (var first = tracker.BeginCall("h1", "curator", AiUsageKind.Chat))
            first.Complete("gpt-4o-mini", 10, 10);
        using (var second = tracker.BeginCall("h1", "curator", AiUsageKind.Chat))
            second.Complete("gpt-4o-mini", 10, 10);
        var exceeded = Assert.Throws<AiQuotaExceededException>(() =>
            tracker.BeginCall("h1", "curator", AiUsageKind.Chat)
        );
        Assert.Equal("household-requests", exceeded.LimitKind);
        using (var otherHousehold = tracker.BeginCall("h2", "curator", AiUsageKind.Chat))
            otherHousehold.Complete("gpt-4o-mini", 10, 10);

        now = now.AddDays(1);
        using var reset = tracker.BeginCall("h1", "curator", AiUsageKind.Chat);
        reset.Complete("gpt-4o-mini", 10, 10);
    }

    [Fact]
    public void QuotaEnforcesCostAndPerAgentLimits()
    {
        var tracker = new AiUsageTracker(
            new AiQuotaOptions
            {
                DailyCostLimitPerHousehold = 0.01m,
                DailyRequestLimitPerHousehold = 100,
                DefaultAgentDailyCostLimit = 0.01m,
                DefaultAgentDailyRequestLimit = 100,
                EstimatedCallCost = 0.01m,
            }
        );
        using (var lease = tracker.BeginCall("h1", "curator", AiUsageKind.Chat))
            lease.Complete("gpt-4o-mini", 1000, 1000);
        var costExceeded = Assert.Throws<AiQuotaExceededException>(() =>
            tracker.BeginCall("h1", "curator", AiUsageKind.Chat)
        );
        Assert.Equal("household-cost", costExceeded.LimitKind);

        var agentTracker = new AiUsageTracker(
            new AiQuotaOptions
            {
                DailyCostLimitPerHousehold = 100m,
                DailyRequestLimitPerHousehold = 100,
                DefaultAgentDailyCostLimit = 100m,
                DefaultAgentDailyRequestLimit = 1,
                EstimatedCallCost = 0.01m,
                AgentLimits = new Dictionary<string, AgentQuota> { ["guardian"] = new(100m, 2) },
            }
        );
        using (var curator = agentTracker.BeginCall("h1", "curator", AiUsageKind.Chat))
            curator.Complete("gpt-4o-mini", 10, 10);
        var agentExceeded = Assert.Throws<AiQuotaExceededException>(() =>
            agentTracker.BeginCall("h1", "curator", AiUsageKind.Chat)
        );
        Assert.Equal("agent-requests", agentExceeded.LimitKind);
        using (var guardian = agentTracker.BeginCall("h1", "guardian", AiUsageKind.Chat))
            guardian.Complete("gpt-4o-mini", 10, 10);
        using (var guardian2 = agentTracker.BeginCall("h1", "guardian", AiUsageKind.Chat))
            guardian2.Complete("gpt-4o-mini", 10, 10);
        Assert.Throws<AiQuotaExceededException>(() =>
            agentTracker.BeginCall("h1", "guardian", AiUsageKind.Chat)
        );
    }

    [Fact]
    public void ConcurrentQuotaReservationsDoNotOversubscribe()
    {
        var tracker = new AiUsageTracker(
            new AiQuotaOptions
            {
                DailyCostLimitPerHousehold = 100m,
                DailyRequestLimitPerHousehold = 5,
                DefaultAgentDailyCostLimit = 100m,
                DefaultAgentDailyRequestLimit = 100,
                EstimatedCallCost = 0m,
            }
        );
        var successes = 0;
        Parallel.For(0, 30, _ =>
        {
            try
            {
                using var lease = tracker.BeginCall("h1", "curator", AiUsageKind.Chat, 0m);
                Interlocked.Increment(ref successes);
            }
            catch (AiQuotaExceededException) { }
        });
        Assert.Equal(5, successes);
    }

    [Fact]
    public void FailedCallReleasesReservedCostButCountsRequest()
    {
        var tracker = new AiUsageTracker(
            new AiQuotaOptions
            {
                DailyCostLimitPerHousehold = 10m,
                DailyRequestLimitPerHousehold = 1,
                DefaultAgentDailyCostLimit = 10m,
                DefaultAgentDailyRequestLimit = 10,
                EstimatedCallCost = 0.01m,
            }
        );
        using (tracker.BeginCall("h1", "curator", AiUsageKind.Chat)) { }
        Assert.Empty(tracker.GetRecords());
        var exceeded = Assert.Throws<AiQuotaExceededException>(() =>
            tracker.BeginCall("h1", "curator", AiUsageKind.Chat)
        );
        Assert.Equal("household-requests", exceeded.LimitKind);
    }

    [Fact]
    public async Task ModelClientsRecordTokenUsageAndEnforceQuota()
    {
        var tracker = new AiUsageTracker(
            new AiQuotaOptions
            {
                DailyCostLimitPerHousehold = 10m,
                DailyRequestLimitPerHousehold = 5,
                DefaultAgentDailyCostLimit = 10m,
                DefaultAgentDailyRequestLimit = 5,
            }
        );
        var handler = new JsonHttpHandler(request =>
        {
            var path = request.RequestUri?.AbsolutePath ?? "";
            if (path.EndsWith("/embeddings", StringComparison.Ordinal))
            {
                var vector = Enumerable.Repeat(0.1f, EmbeddingDimensions.Size).ToArray();
                return JsonSerializer.Serialize(
                    new
                    {
                        data = new[] { new { embedding = vector } },
                        usage = new { prompt_tokens = 40, total_tokens = 40 },
                    }
                );
            }
            return """
                {"choices":[{"message":{"content":"hello"}}],"usage":{"prompt_tokens":100,"completion_tokens":20,"total_tokens":120}}
                """;
        });
        using var http = new HttpClient(handler);
        using var chat = new AzureOpenAiChatCompletionClient(Configured(), http, tracker);
        using var embedding = new AzureOpenAiEmbeddingClient(Configured(), http, tracker);

        using (AiCallContext.Begin("family-9", "curator"))
        {
            await chat.CompleteAsync([new ChatMessage("user", "hello")], false);
        }
        using (AiCallContext.Begin("family-9", "embedding"))
        {
            await embedding.GenerateEmbeddingAsync("hello");
        }

        var records = tracker.GetRecords();
        Assert.Equal(2, records.Count);
        Assert.Contains(records, record =>
            record.Kind == AiUsageKind.Chat
            && record.PromptTokens == 100
            && record.CompletionTokens == 20
            && record.Agent == "curator"
        );
        Assert.Contains(records, record =>
            record.Kind == AiUsageKind.Embedding
            && record.PromptTokens == 40
            && record.Agent == "embedding"
        );
        Assert.All(records, record =>
            Assert.Equal(AiPseudonym.For("family-9"), record.HouseholdHash)
        );

        var limited = new AiUsageTracker(
            new AiQuotaOptions
            {
                DailyCostLimitPerHousehold = 1m,
                DailyRequestLimitPerHousehold = 1,
                DefaultAgentDailyCostLimit = 1m,
                DefaultAgentDailyRequestLimit = 1,
            }
        );
        using var limitedChat = new AzureOpenAiChatCompletionClient(Configured(), http, limited);
        using (AiCallContext.Begin("family-9", "curator"))
        {
            await limitedChat.CompleteAsync([new ChatMessage("user", "one")], false);
            await Assert.ThrowsAsync<AiQuotaExceededException>(() =>
                limitedChat.CompleteAsync([new ChatMessage("user", "two")], false)
            );
        }
        Assert.Equal(3, handler.Calls);
    }

    [Fact]
    public async Task EmbeddingCacheDeduplicatesConcurrentCallsAndIsolatesHouseholds()
    {
        var inner = new StubEmbedding(
            (_, calls) => Enumerable.Repeat((float)calls, EmbeddingDimensions.Size).ToArray()
        );
        var cache = new CachingEmbeddingClient(inner, "embedding-v1");

        IReadOnlyList<float>[] first;
        using (AiCallContext.Begin("h1", "embedding"))
        {
            first = await Task.WhenAll(
                Enumerable.Range(0, 12).Select(_ => cache.GenerateEmbeddingAsync("same content"))
            );
        }
        Assert.All(first, vector => Assert.Equal(1f, vector[0]));
        Assert.Equal(1, inner.Calls);

        using (AiCallContext.Begin("h1", "embedding"))
        {
            var cached = await cache.GenerateEmbeddingAsync("same content");
            Assert.Equal(1f, cached[0]);
            var changed = await cache.GenerateEmbeddingAsync("changed content");
            Assert.Equal(2f, changed[0]);
        }
        Assert.Equal(2, inner.Calls);

        using (AiCallContext.Begin("h2", "embedding"))
        {
            var otherHousehold = await cache.GenerateEmbeddingAsync("same content");
            Assert.Equal(3f, otherHousehold[0]);
        }
        Assert.Equal(3, inner.Calls);

        var changedModel = new CachingEmbeddingClient(inner, "embedding-v2");
        using (AiCallContext.Begin("h1", "embedding"))
        {
            await changedModel.GenerateEmbeddingAsync("same content");
        }
        Assert.Equal(4, inner.Calls);
    }

    [Fact]
    public async Task EmbeddingCacheDoesNotCacheFailures()
    {
        var attempts = 0;
        var inner = new StubEmbedding(
            (_, _) =>
            {
                if (Interlocked.Increment(ref attempts) == 1)
                    throw new InvalidOperationException("model error");
                return Enumerable.Repeat(1f, EmbeddingDimensions.Size).ToArray();
            }
        );
        var cache = new CachingEmbeddingClient(inner, "embedding-v1");
        using var scope = AiCallContext.Begin("h1", "embedding");
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            cache.GenerateEmbeddingAsync("retry me")
        );
        var vector = await cache.GenerateEmbeddingAsync("retry me");
        Assert.Equal(1f, vector[0]);
        Assert.Equal(1, cache.Count);
    }

    [Fact]
    public async Task TranscriptionCacheReusesConcurrentRunsAndInvalidates()
    {
        var cache = new TranscriptionResultCache();
        var calls = 0;
        using var scope = AiCallContext.Begin("h1", "transcription");
        var results = await Task.WhenAll(
            Enumerable
                .Range(0, 8)
                .Select(_ => cache.GetOrAddAsync("hash-1", "whisper-v1", async token =>
                    {
                        Interlocked.Increment(ref calls);
                        await Task.Delay(10, token);
                        return "hello";
                    }))
        );
        Assert.All(results, result => Assert.Equal("hello", result));
        Assert.Equal(1, calls);
        Assert.Equal(
            "hello",
            await cache.GetOrAddAsync("hash-1", "whisper-v1", _ => Task.FromResult("different"))
        );
        await cache.GetOrAddAsync("hash-1", "whisper-v2", async _ =>
        {
            Interlocked.Increment(ref calls);
            await Task.Yield();
            return "hello-v2";
        });
        await cache.GetOrAddAsync("hash-2", "whisper-v1", async _ =>
        {
            Interlocked.Increment(ref calls);
            await Task.Yield();
            return "new";
        });
        Assert.Equal(3, calls);
    }

    [Fact]
    public void QuotaOptionsReadFromConfiguration()
    {
        var options = AiQuotaOptions.FromConfiguration(
            new StubConfiguration(
                new Dictionary<string, string?>
                {
                    ["AI_DAILY_COST_LIMIT_PER_HOUSEHOLD"] = "2.50",
                    ["AI_DAILY_REQUEST_LIMIT_PER_HOUSEHOLD"] = "42",
                    ["AI_DAILY_COST_LIMIT_PER_AGENT"] = "1.25",
                    ["AI_DAILY_REQUEST_LIMIT_PER_AGENT"] = "25",
                    ["AI_ESTIMATED_CALL_COST"] = "0.02",
                    ["AI_DAILY_COST_LIMIT_GUARDIAN"] = "0.75",
                    ["AI_DAILY_REQUEST_LIMIT_GUARDIAN"] = "7",
                    ["AI_DAILY_COST_LIMIT_CURATOR"] = "0.50",
                    ["AI_DAILY_REQUEST_LIMIT_CURATOR"] = "11",
                }
            )
        );

        Assert.Equal(2.50m, options.DailyCostLimitPerHousehold);
        Assert.Equal(42, options.DailyRequestLimitPerHousehold);
        Assert.Equal(1.25m, options.DefaultAgentDailyCostLimit);
        Assert.Equal(25, options.DefaultAgentDailyRequestLimit);
        Assert.Equal(0.02m, options.EstimatedCallCost);
        Assert.Equal(new AgentQuota(0.75m, 7), options.AgentLimits["guardian"]);
        Assert.Equal(new AgentQuota(0.50m, 11), options.AgentLimits["curator"]);
    }

    [Fact]
    public async Task UsageTrackingCoversAudioLoggingCachingLimitsAndDoubleCompletion()
    {
        var tracker = new AiUsageTracker(new AiQuotaOptions(), new EnabledLogger());
        tracker.RecordUsage("h-audio", "transcription", AiUsageKind.Audio, "whisper-1", 0, 0, 60);
        var audio = Assert.Single(tracker.GetRecords());
        Assert.Equal(AiUsageKind.Audio, audio.Kind);
        Assert.Equal(60, audio.AudioSeconds);
        Assert.Equal(0.006m, audio.EstimatedCost);
        Assert.Same(tracker.Options, tracker.Options);
        Assert.Equal("unknown", AiPseudonym.For(null));
        Assert.Equal("unknown", AiPseudonym.For(" "));
        Assert.Equal(0m, AiPricing.EstimateAudio("whisper-1", 0));
        Assert.Equal(
            0.02m,
            AiPricing.Estimate(AiUsageKind.Embedding, "unknown-model", 1_000_000, 0, 0)
        );
        Assert.Equal(0.0001m, AiPricing.Estimate(AiUsageKind.Audio, "unknown-model", 0, 0, 1));

        using (var lease = tracker.BeginCall("h-audio", "curator", AiUsageKind.Chat))
        {
            lease.Complete("gpt-4o-mini", 100, 20);
            lease.Complete("gpt-4o-mini", 100, 20);
        }
        using (var released = tracker.BeginCall("h-audio", "curator", AiUsageKind.Chat))
        {
            released.Dispose();
            released.Dispose();
        }

        var embeddingInner = new StubEmbedding(
            (text, calls) => Enumerable.Repeat((float)calls, EmbeddingDimensions.Size).ToArray()
        );
        var smallEmbeddingCache = new CachingEmbeddingClient(embeddingInner, "v1", maxEntries: 1);
        using (AiCallContext.Begin("h-cache", "embedding"))
        {
            await smallEmbeddingCache.GenerateEmbeddingAsync("first");
            await smallEmbeddingCache.GenerateEmbeddingAsync("second");
            await smallEmbeddingCache.GenerateEmbeddingAsync("second");
        }
        Assert.Equal(2, embeddingInner.Calls);

        var smallTranscriptionCache = new TranscriptionResultCache(maxEntries: 1);
        var transcriptionCalls = 0;
        using (AiCallContext.Begin("h-cache", "transcription"))
        {
            await Assert.ThrowsAsync<InvalidOperationException>(() =>
                smallTranscriptionCache.GetOrAddAsync("h1", "m1", async token =>
                {
                    Interlocked.Increment(ref transcriptionCalls);
                    await Task.Yield();
                    throw new InvalidOperationException("transient");
                })
            );
            var ok = await smallTranscriptionCache.GetOrAddAsync("h1", "m1", token =>
            {
                Interlocked.Increment(ref transcriptionCalls);
                return Task.FromResult("ok");
            });
            Assert.Equal("ok", ok);
            await smallTranscriptionCache.GetOrAddAsync("h2", "m1", token =>
            {
                Interlocked.Increment(ref transcriptionCalls);
                return Task.FromResult("two");
            });
        }
        Assert.Equal(3, transcriptionCalls);
        Assert.Equal(1, smallTranscriptionCache.Count);
    }

    [Fact]
    public async Task CadencePromptQuotaDuringRetrievalStillPersistsPrompt()
    {
        var documents = new InMemoryDocumentStore();
        await documents.UpsertAsync(
            "contributors",
            new Newtonsoft.Json.Linq.JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new Newtonsoft.Json.Linq.JObject { ["c1"] = "Nana" },
                ["promptCadence"] = new Newtonsoft.Json.Linq.JObject { ["c1"] = "weekly" },
            }
        );
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        await repository.SaveAsync(
            new MemoryDocument
            {
                Id = "rag-memory",
                HouseholdId = "h1",
                ChronicleId = "c1",
                ContributorId = "contrib-1",
                AliasAtWriteTime = "Nana",
                AuthorAlias = "Nana",
                Text = "garden memory",
                Body = "garden memory",
                Embedding = Enumerable.Repeat(0.1f, EmbeddingDimensions.Size).ToList(),
                CreatedAt = DateTimeOffset.UtcNow,
            }
        );
        var service = new CadencePromptService(
            documents,
            new RagMemoryRetriever(repository, new ThrowingEmbedding()),
            new StubChat((_, _) => "How are you?")
        );
        var data = JsonElement.Parse("""{"chronicle_id":"c1","contributor_id":"contrib-1"}""");

        var prompt = await service.HandleAsync(
            data,
            new DateTimeOffset(2026, 12, 21, 8, 0, 0, TimeSpan.Zero)
        );

        Assert.NotNull(prompt);
        Assert.Equal("How are you?", prompt!["question"]?.Value<string>());
        Assert.Single(await documents.ListAsync("prompts"));
    }

    [Fact]
    public async Task ChangeFeedDefersQuotaBlockedDocumentAndContinuesBatch()
    {
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var documents = new InMemoryDocumentStore();
        var events = new RecordingPublisher();
        var guardian = new GuardianProcessingService(
            repository,
            documents,
            new StubChat(
                (_, _) => """{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}"""
            ),
            events
        );
        var processor = new MemoryChangeFeedProcessor(new QuotaForTextEmbedding(), guardian);
        var blocked = new MemoryDocument
        {
            Id = "feed-quota",
            HouseholdId = "h1",
            ChronicleId = "c1",
            ContributorId = "u1",
            AliasAtWriteTime = "Nana",
            AuthorAlias = "Nana",
            Text = "quota memory",
            Body = "quota memory",
            CreatedAt = DateTimeOffset.UtcNow,
        };
        var healthy = new MemoryDocument
        {
            Id = "feed-healthy",
            HouseholdId = "h2",
            ChronicleId = "c2",
            ContributorId = "u2",
            AliasAtWriteTime = "Papa",
            AuthorAlias = "Papa",
            Text = "garden memory",
            Body = "garden memory",
            CreatedAt = DateTimeOffset.UtcNow,
        };
        await repository.SaveAsync(blocked);
        await repository.SaveAsync(healthy);

        var processed = await processor.ProcessAsync([
            Newtonsoft.Json.Linq.JObject.FromObject(blocked),
            Newtonsoft.Json.Linq.JObject.FromObject(healthy),
        ]);

        Assert.Equal(2, processed);
        var deferred = await repository.GetAsync("feed-quota", "c1");
        Assert.NotNull(deferred);
        Assert.Equal("quota-deferred", deferred!.GuardianStatus);
        Assert.False(deferred.ChangeFeedProcessed);
        Assert.Null(deferred.Embedding);
        var storedHealthy = await repository.GetAsync("feed-healthy", "c2");
        Assert.NotNull(storedHealthy);
        Assert.Equal("clean", storedHealthy!.GuardianStatus);
        Assert.True(storedHealthy.ChangeFeedProcessed);
        Assert.NotNull(storedHealthy.Embedding);
        var flagged = Assert.Single(events.Events, item => item.EventType == "memory.flagged");
        Assert.Equal("ai-quota-deferred", flagged.Data["reason"]);
    }

    [Fact]
    public async Task GuardianMessageHandlerDefersQuotaBlockedMemory()
    {
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var documents = new InMemoryDocumentStore();
        var events = new RecordingPublisher();
        var guardian = new GuardianProcessingService(
            repository,
            documents,
            new ThrowingChat(),
            events
        );
        var memory = new MemoryDocument
        {
            Id = "msg-quota",
            HouseholdId = "h1",
            ChronicleId = "c1",
            ContributorId = "u1",
            AliasAtWriteTime = "Nana",
            AuthorAlias = "Nana",
            Text = "memory",
            Body = "memory",
            Embedding = Enumerable.Repeat(0.1f, EmbeddingDimensions.Size).ToList(),
            CreatedAt = DateTimeOffset.UtcNow,
        };
        await repository.SaveAsync(memory);
        var handler = new GuardianMessageHandler(repository, guardian);

        await handler.HandleAsync("""{"memory_id":"msg-quota","chronicle_id":"c1"}""");

        var stored = await repository.GetAsync("msg-quota", "c1");
        Assert.NotNull(stored);
        Assert.Equal("quota-deferred", stored!.GuardianStatus);
        Assert.False(stored.ChangeFeedProcessed);
        Assert.Single(events.Events, item => item.EventType == "memory.flagged");
    }

    [Fact]
    public async Task SharedCachesSurviveFirstCallerCancellation()
    {
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource<IReadOnlyList<float>>(
            TaskCreationOptions.RunContinuationsAsynchronously
        );
        var embeddingCache = new CachingEmbeddingClient(
            new DelegateEmbedding(
                (_, _) =>
                {
                    started.TrySetResult();
                    return release.Task;
                }
            ),
            "v1"
        );
        using (AiCallContext.Begin("h-cache", "embedding"))
        {
            using var canceled = new CancellationTokenSource();
            var first = embeddingCache.GenerateEmbeddingAsync("shared", canceled.Token);
            await started.Task;
            canceled.Cancel();
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => first);
            var second = embeddingCache.GenerateEmbeddingAsync("shared");
            release.SetResult(Enumerable.Repeat(0.2f, EmbeddingDimensions.Size).ToArray());
            var result = await second;
            Assert.Equal(EmbeddingDimensions.Size, result.Count);
            Assert.Equal(0.2f, result[0]);
        }

        var transcriptionStarted = new TaskCompletionSource(
            TaskCreationOptions.RunContinuationsAsynchronously
        );
        var transcriptionRelease = new TaskCompletionSource<string>(
            TaskCreationOptions.RunContinuationsAsynchronously
        );
        var transcriptionCache = new TranscriptionResultCache();
        using (AiCallContext.Begin("h-cache", "transcription"))
        {
            using var canceled = new CancellationTokenSource();
            var first = transcriptionCache.GetOrAddAsync(
                "hash",
                "v1",
                token =>
                {
                    Assert.Equal(CancellationToken.None, token);
                    transcriptionStarted.TrySetResult();
                    return transcriptionRelease.Task;
                },
                canceled.Token
            );
            await transcriptionStarted.Task;
            canceled.Cancel();
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => first);
            var second = transcriptionCache.GetOrAddAsync("hash", "v1", _ =>
                Task.FromResult("unused")
            );
            transcriptionRelease.SetResult("transcribed");
            Assert.Equal("transcribed", await second);
        }
    }

    [Fact]
    public async Task CadencePromptQuotaDefersQuestionButPersistsPrompt()
    {
        var documents = new InMemoryDocumentStore();
        await documents.UpsertAsync(
            "contributors",
            new Newtonsoft.Json.Linq.JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["displayAlias"] = new Newtonsoft.Json.Linq.JObject { ["c1"] = "Nana" },
                ["promptCadence"] = new Newtonsoft.Json.Linq.JObject { ["c1"] = "weekly" },
            }
        );
        var service = new CadencePromptService(documents, new FixedRetriever(), new ThrowingChat());
        var data = JsonElement.Parse("""{"chronicle_id":"c1","contributor_id":"contrib-1"}""");

        var prompt = await service.HandleAsync(
            data,
            new DateTimeOffset(2026, 12, 21, 8, 0, 0, TimeSpan.Zero)
        );

        Assert.NotNull(prompt);
        Assert.Contains("\"question\": null", prompt!.ToString());
        Assert.Single(await documents.ListAsync("prompts"));
    }

    [Fact]
    public void ServiceRegistrationResolvesTelemetryAndClients()
    {
        var services = new ServiceCollection();
        services.AddMemoryWellCore(Configured());
        using var provider = services.BuildServiceProvider();

        Assert.NotNull(provider.GetRequiredService<AiQuotaOptions>());
        Assert.NotNull(provider.GetRequiredService<AiUsageTracker>());
        Assert.NotNull(provider.GetRequiredService<IChatCompletionClient>());
        Assert.NotNull(provider.GetRequiredService<IEmbeddingClient>());
        Assert.NotNull(provider.GetRequiredService<TranscriptionResultCache>());
    }

    [Fact]
    public async Task MemoryProcessingPreservesCaptureAndFlagsSafetyWorkWhenQuotaExceeded()
    {
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var documents = new InMemoryDocumentStore();
        var events = new RecordingPublisher();
        var guardian = new GuardianProcessingService(
            repository,
            documents,
            new ThrowingChat(),
            events
        );
        var processor = new MemoryProcessingService(
            repository,
            new ThrowingChat(),
            new ThrowingEmbedding(),
            guardian,
            events
        );

        var saved = await processor.ProcessAsync(
            new MemoryWriteRequest(
                "c1",
                "u1",
                "Nana",
                "A memory that must not be lost",
                HouseholdId: "family-1"
            )
        );

        Assert.Equal("A memory that must not be lost", saved.Text);
        Assert.Null(saved.Embedding);
        Assert.Equal("quota-deferred", saved.GuardianStatus);
        Assert.False(saved.ChangeFeedProcessed);
        var persisted = await repository.GetAsync(saved.Id, "c1");
        Assert.NotNull(persisted);
        Assert.Contains(events.Events, item => item.EventType == "memory.recorded");
        var flagged = Assert.Single(events.Events, item => item.EventType == "memory.flagged");
        Assert.Equal("ai-quota-deferred", flagged.Data["reason"]);
        Assert.Equal("uncategorized", saved.Topic);
    }
}
