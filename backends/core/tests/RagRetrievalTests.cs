using System.Diagnostics;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Persistence;

namespace MemoryWell.Core.Tests;

public sealed class RagRetrievalTests
{
    private sealed class QueryEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default
        )
        {
            var vector = new float[EmbeddingDimensions.Size];
            if (text.Contains("planted", StringComparison.OrdinalIgnoreCase))
                vector[0] = 1;
            else if (text.Contains("second", StringComparison.OrdinalIgnoreCase))
                vector[1] = 1;
            else
                vector[2] = 1;
            return Task.FromResult<IReadOnlyList<float>>(vector);
        }
    }

    private static MemoryDocument Memory(
        string id,
        string chronicleId,
        string contributorId,
        string? householdId,
        string text,
        int axis = 0,
        bool deleted = false,
        bool withEmbedding = true
    )
    {
        List<float>? embedding = null;
        if (withEmbedding)
        {
            embedding = Enumerable.Repeat(0f, EmbeddingDimensions.Size).ToList();
            embedding[axis] = 1f;
        }
        return new MemoryDocument
        {
            Id = id,
            HouseholdId = householdId,
            ChronicleId = chronicleId,
            ContributorId = contributorId,
            Text = text,
            Body = text,
            Embedding = embedding,
            IsDeleted = deleted,
            CreatedAt = DateTimeOffset.UtcNow,
        };
    }

    private static async Task<MemoryRepository> RepositoryAsync(params MemoryDocument[] memories)
    {
        var store = new InMemoryMemoryStore();
        foreach (var memory in memories)
            await store.UpsertAsync(memory);
        return new MemoryRepository(
            store,
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
    }

    [Fact]
    public async Task ScopedRetrievalAppliesTenantContributorAndVisibilityFiltersBeforeRanking()
    {
        var repository = await RepositoryAsync(
            Memory("target", "c1", "u1", "h1", "planted memory", axis: 0),
            Memory(
                "other-household",
                "c1",
                "u1",
                "h2",
                "planted memory from another household",
                axis: 0
            ),
            Memory(
                "other-contributor",
                "c1",
                "u2",
                "h1",
                "planted memory from another contributor",
                axis: 0
            ),
            Memory(
                "other-chronicle",
                "c2",
                "u1",
                "h1",
                "planted memory from another chronicle",
                axis: 0
            ),
            Memory("deleted", "c1", "u1", "h1", "planted deleted memory", axis: 0, deleted: true),
            Memory(
                "no-embedding",
                "c1",
                "u1",
                "h1",
                "planted memory without vector",
                withEmbedding: false
            )
        );
        var embedding = new QueryEmbedding();

        var results = await Rag.RetrieveScopedByTextAsync(
            repository,
            embedding,
            new RagScope("c1", "u1", "h1"),
            "planted",
            topK: 10
        );

        Assert.Equal(["planted memory"], results);

        var scoped = Rag.ScopeCandidates(await repository.ListAsync("c1"), "c1", "u1", "h1")
            .Select(memory => memory.Id)
            .ToArray();
        Assert.Equal(["target"], scoped);
    }

    [Theory]
    [InlineData(400)]
    [InlineData(1400)]
    public async Task SyntheticDatasetsBelowAndAboveOneThousandVectorsKeepRecallAndLatencyBounded(
        int count
    )
    {
        var memories = new List<MemoryDocument>(count);
        for (var i = 0; i < count; i++)
        {
            var axis = i == count - 1 ? 0 : 1 + (i % 8);
            var text = i == count - 1 ? "planted needle" : $"synthetic memory {i}";
            memories.Add(Memory($"m{i}", "c1", "u1", "h1", text, axis: axis));
        }
        var store = new InMemoryMemoryStore();
        foreach (var memory in memories)
            await store.UpsertAsync(memory);
        var repository = new MemoryRepository(
            store,
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero
        );
        var embedding = new QueryEmbedding();

        var elapsed = new List<double>();
        IReadOnlyList<string> retrieved = [];
        for (var attempt = 0; attempt < 5; attempt++)
        {
            var watch = Stopwatch.StartNew();
            retrieved = await Rag.RetrieveScopedByTextAsync(
                repository,
                embedding,
                new RagScope("c1", "u1", "h1"),
                "planted",
                topK: 5
            );
            watch.Stop();
            elapsed.Add(watch.Elapsed.TotalMilliseconds);
        }

        Assert.Equal("planted needle", retrieved[0]);
        Assert.Equal(5, retrieved.Count);
        elapsed.Sort();
        Assert.True(
            elapsed[^1] < 2000,
            $"p95-like max latency too high: {elapsed[^1]:F1}ms for {count} vectors"
        );
    }

    [Fact]
    public void CosmosVectorQueryFiltersTenantAndVisibilityBeforeRanking()
    {
        var query = CosmosVectorQuery.BuildQueryText("c1", "u1", "h1");
        Assert.Contains("c.chronicleId = @chronicleId", query);
        Assert.Contains("c.contributorId = @contributorId", query);
        Assert.Contains("c.householdId = @householdId", query);
        Assert.Contains("c.isDeleted = false", query);
        Assert.Contains("IS_DEFINED(c.embedding)", query);
        Assert.Contains("ARRAY_LENGTH(c.embedding) = 1536", query);
        Assert.True(
            query.IndexOf("WHERE", StringComparison.Ordinal)
                < query.IndexOf("ORDER BY VectorDistance", StringComparison.Ordinal)
        );
        Assert.DoesNotContain(
            "c.contributorId = @contributorId",
            CosmosVectorQuery.BuildQueryText("c1", "", null)
        );
        Assert.DoesNotContain(
            "c.householdId = @householdId",
            CosmosVectorQuery.BuildQueryText("c1", "u1", null)
        );
    }
}
