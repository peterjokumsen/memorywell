using System.Globalization;
using System.Text.Json;

namespace MemoryWell.Core.Agents;

public sealed record CuratedMemory(
    string ChronicleId,
    string ContributorId,
    string Text,
    string Topic = "",
    string? Milestone = null,
    string? Date = null,
    string AliasAtWriteTime = "",
    bool AliasChangeRequested = false,
    string? RequestedAlias = null,
    IReadOnlyList<float>? Embedding = null
)
{
    public static CuratedMemory FromExtraction(
        string chronicleId,
        string contributorId,
        string text,
        string alias,
        IReadOnlyDictionary<string, object?> extracted
    ) =>
        new(
            chronicleId,
            contributorId,
            text,
            GetString(extracted, "topic") ?? "",
            GetString(extracted, "milestone"),
            GetString(extracted, "date"),
            alias,
            GetBoolean(extracted, "aliasChangeRequested"),
            GetString(extracted, "requestedAlias")
        );

    private static string? GetString(IReadOnlyDictionary<string, object?> source, string key)
    {
        if (!source.TryGetValue(key, out var value) || value is null)
            return null;

        if (value is JsonElement element)
            return element.ValueKind == JsonValueKind.Null ? null : element.ToString();

        return Convert.ToString(value, CultureInfo.InvariantCulture);
    }

    private static bool GetBoolean(IReadOnlyDictionary<string, object?> source, string key)
    {
        if (!source.TryGetValue(key, out var value) || value is null)
            return false;

        if (value is JsonElement element)
            return element.ValueKind == JsonValueKind.True;

        return value is bool boolean
            ? boolean
            : Convert.ToBoolean(value, CultureInfo.InvariantCulture);
    }
}

public static class Curator
{
    public const string ExtractionSystem =
        "You extract structured metadata from a family memory submission. "
        + "Return JSON with keys: topic (short), milestone (string or null), "
        + "date (ISO date or null), aliasChangeRequested (bool), requestedAlias "
        + "(string or null). Only set aliasChangeRequested when the contributor "
        + "explicitly asks to be called by a new name.";

    public static IReadOnlyList<ChatMessage> BuildExtractionPrompt(string text) =>
        [new ChatMessage("system", ExtractionSystem), new ChatMessage("user", text)];

    public static IReadOnlyDictionary<string, object?> ParseExtraction(string json) =>
        JsonSerializer.Deserialize<Dictionary<string, object?>>(json)
        ?? new Dictionary<string, object?>();

    public static IReadOnlyDictionary<string, object?> DeterministicFallbackExtraction() =>
        new Dictionary<string, object?>
        {
            ["topic"] = "uncategorized",
            ["aliasChangeRequested"] = false,
        };

    public static async Task<IReadOnlyDictionary<string, object?>> ExtractMetadataAsync(
        string text,
        IChatCompletionClient completionClient,
        CancellationToken cancellationToken = default
    )
    {
        var json = await completionClient.CompleteAsync(
            BuildExtractionPrompt(text),
            true,
            cancellationToken
        );
        return ParseExtraction(json);
    }

    public static async Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
        string text,
        IEmbeddingClient embeddingClient,
        CancellationToken cancellationToken = default
    )
    {
        ArgumentNullException.ThrowIfNull(embeddingClient);
        var embedding = await embeddingClient.GenerateEmbeddingAsync(text, cancellationToken);
        if (embedding.Count != EmbeddingDimensions.Size)
        {
            throw new InvalidOperationException(
                $"Embedding must contain {EmbeddingDimensions.Size} dimensions, got {embedding.Count}."
            );
        }

        return embedding;
    }
}
