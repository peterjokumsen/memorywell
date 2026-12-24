using System.Data.Common;
using System.Globalization;
using MemoryWell.Core.Persistence;

namespace MemoryWell.Core.Agents;

public sealed record RagScope(string ChronicleId, string ContributorId, string? HouseholdId = null);

public static class Rag
{
    public static IReadOnlyDictionary<string, string> BuildFilter(
        string chronicleId,
        string contributorId
    ) =>
        new Dictionary<string, string>
        {
            ["chronicle_id"] = chronicleId,
            ["contributor_id"] = contributorId,
        };

    public static string ToPgVector(IEnumerable<float> embedding) =>
        $"[{string.Join(",", embedding.Select(value => value.ToString("R", CultureInfo.InvariantCulture)))}]";

    public static async Task<IReadOnlyList<string>> RetrieveAsync(
        DbConnection connection,
        string chronicleId,
        string contributorId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default
    )
    {
        await using var command = connection.CreateCommand();
        command.CommandText =
            "SELECT COALESCE(metadata->>'content', metadata->>'text', '') AS content FROM documents "
            + "WHERE metadata->>'chronicle_id' = @chronicle_id "
            + "AND metadata->>'contributor_id' = @contributor_id "
            + "AND embedding IS NOT NULL "
            + "ORDER BY embedding <=> @embedding::vector LIMIT @top_k";
        AddParameter(command, "@chronicle_id", chronicleId);
        AddParameter(command, "@contributor_id", contributorId);
        AddParameter(command, "@embedding", ToPgVector(embedding));
        AddParameter(command, "@top_k", topK);

        var results = new List<string>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
            results.Add(reader.GetString(0));
        return results;
    }

    public static async Task<IReadOnlyList<string>> RetrieveByTextAsync(
        DbConnection connection,
        IEmbeddingClient embeddingClient,
        string chronicleId,
        string contributorId,
        string text,
        int topK = 5,
        CancellationToken cancellationToken = default
    )
    {
        var embedding = await Curator.GenerateEmbeddingAsync(
            text,
            embeddingClient,
            cancellationToken
        );
        return await RetrieveAsync(
            connection,
            chronicleId,
            contributorId,
            embedding,
            topK,
            cancellationToken
        );
    }

    public static Task<IReadOnlyList<string>> RetrieveByTextAsync(
        IMemoryRepository repository,
        IEmbeddingClient embeddingClient,
        string chronicleId,
        string contributorId,
        string text,
        int topK = 5,
        CancellationToken cancellationToken = default
    ) =>
        RetrieveScopedByTextAsync(
            repository,
            embeddingClient,
            new RagScope(chronicleId, contributorId),
            text,
            topK,
            cancellationToken
        );

    public static async Task<IReadOnlyList<string>> RetrieveScopedByTextAsync(
        IMemoryRepository repository,
        IEmbeddingClient embeddingClient,
        RagScope scope,
        string text,
        int topK = 5,
        CancellationToken cancellationToken = default
    )
    {
        ArgumentNullException.ThrowIfNull(scope);
        var memories = await repository.ListAsync(scope.ChronicleId, cancellationToken);
        var candidates = ScopeCandidates(
                memories,
                scope.ChronicleId,
                scope.ContributorId,
                scope.HouseholdId
            )
            .ToArray();
        if (candidates.Length == 0)
            return [];

        var queryEmbedding = await Curator.GenerateEmbeddingAsync(
            text,
            embeddingClient,
            cancellationToken
        );
        return candidates
            .Select(memory => new
            {
                Content = MemoryContent(memory),
                Score = CosineSimilarity(queryEmbedding, memory.Embedding!),
            })
            .OrderByDescending(item => item.Score)
            .Take(topK)
            .Select(item => item.Content)
            .ToArray();
    }

    /// <summary>
    /// Applies household, chronicle, contributor and visibility constraints
    /// before any vector ranking so candidates from another tenant can never
    /// enter the scoring set.
    /// </summary>
    public static IEnumerable<MemoryDocument> ScopeCandidates(
        IEnumerable<MemoryDocument> memories,
        string chronicleId,
        string contributorId,
        string? householdId
    )
    {
        ArgumentNullException.ThrowIfNull(memories);
        return memories
            .Where(memory =>
                string.Equals(memory.ChronicleId, chronicleId, StringComparison.Ordinal)
            )
            .Where(memory => !memory.IsDeleted)
            .Where(memory =>
                string.IsNullOrWhiteSpace(householdId)
                || string.Equals(memory.HouseholdId, householdId, StringComparison.Ordinal)
            )
            .Where(memory =>
                string.IsNullOrWhiteSpace(contributorId)
                || string.Equals(memory.ContributorId, contributorId, StringComparison.Ordinal)
            )
            .Where(memory => memory.Embedding is { Count: EmbeddingDimensions.Size });
    }

    public static Task<IReadOnlyList<string>> RetrieveMemoriesAsync(
        DbConnection connection,
        string chronicleId,
        string contributorId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default
    ) => RetrieveAsync(connection, chronicleId, contributorId, embedding, topK, cancellationToken);

    public static Task<IReadOnlyList<string>> SearchAsync(
        DbConnection connection,
        string chronicleId,
        string contributorId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default
    ) => RetrieveAsync(connection, chronicleId, contributorId, embedding, topK, cancellationToken);

    public static double CosineSimilarity(IReadOnlyList<float> left, IReadOnlyList<float> right)
    {
        if (left.Count == 0 || left.Count != right.Count)
            return 0;
        double dot = 0;
        double leftNorm = 0;
        double rightNorm = 0;
        for (var i = 0; i < left.Count; i++)
        {
            dot += left[i] * right[i];
            leftNorm += left[i] * left[i];
            rightNorm += right[i] * right[i];
        }

        return leftNorm == 0 || rightNorm == 0
            ? 0
            : dot / (Math.Sqrt(leftNorm) * Math.Sqrt(rightNorm));
    }

    private static string MemoryContent(MemoryDocument memory) =>
        string.IsNullOrWhiteSpace(memory.Text) ? memory.Body : memory.Text;

    private static void AddParameter(DbCommand command, string name, object value)
    {
        var parameter = command.CreateParameter();
        parameter.ParameterName = name;
        parameter.Value = value;
        command.Parameters.Add(parameter);
    }
}
