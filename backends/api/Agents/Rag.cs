using System.Data.Common;

namespace MemoryWell.Api.Agents;

public static class Rag
{
    public static IReadOnlyDictionary<string, string> BuildFilter(
        string chronicleId,
        string contributorId) =>
        new Dictionary<string, string>
        {
            ["chronicle_id"] = chronicleId,
            ["contributor_id"] = contributorId,
        };

    public static string ToPgVector(IEnumerable<float> embedding) =>
        $"[{string.Join(",", embedding.Select(value => value.ToString("R", System.Globalization.CultureInfo.InvariantCulture)))}]";

    public static async Task<IReadOnlyList<string>> RetrieveAsync(
        DbConnection connection,
        string chronicleId,
        string contributorId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default)
    {
        await using var command = connection.CreateCommand();
        command.CommandText =
            "SELECT content FROM documents "
            + "WHERE metadata->>'chronicle_id' = @chronicle_id "
            + "AND metadata->>'contributor_id' = @contributor_id "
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

    public static Task<IReadOnlyList<string>> RetrieveMemoriesAsync(
        DbConnection connection,
        string chronicleId,
        string contributorId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default) =>
        RetrieveAsync(connection, chronicleId, contributorId, embedding, topK, cancellationToken);

    public static Task<IReadOnlyList<string>> SearchAsync(
        DbConnection connection,
        string chronicleId,
        string contributorId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default) =>
        RetrieveAsync(connection, chronicleId, contributorId, embedding, topK, cancellationToken);

    public static IReadOnlyList<string> RetrieveByText() =>
        throw new NotImplementedException(
            "retrieve_by_text requires an embedding model; not implemented yet");

    private static void AddParameter(DbCommand command, string name, object value)
    {
        var parameter = command.CreateParameter();
        parameter.ParameterName = name;
        parameter.Value = value;
        command.Parameters.Add(parameter);
    }
}
