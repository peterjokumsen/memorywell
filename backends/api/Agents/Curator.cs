using System.Collections.Concurrent;
using System.Globalization;
using System.Text.Json;
using MemoryWell.Api.Services;

namespace MemoryWell.Api.Agents;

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
    IReadOnlyList<float>? Embedding = null)
{
    public static CuratedMemory FromExtraction(
        string chronicleId,
        string contributorId,
        string text,
        string alias,
        IReadOnlyDictionary<string, object?> extracted) =>
        new(
            chronicleId,
            contributorId,
            text,
            GetString(extracted, "topic") ?? "",
            GetString(extracted, "milestone"),
            GetString(extracted, "date"),
            alias,
            GetBoolean(extracted, "aliasChangeRequested"),
            GetString(extracted, "requestedAlias"));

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

        return value is bool boolean ? boolean : Convert.ToBoolean(value, CultureInfo.InvariantCulture);
    }
}

public sealed class CuratorStore
{
    private readonly ConcurrentDictionary<string, CuratedMemory> _memories = new(StringComparer.Ordinal);

    public CuratedMemory Write(CuratedMemory memory) =>
        _memories.GetOrAdd(MemoryKey(memory), memory);

    public IReadOnlyList<CuratedMemory> List(string chronicleId) =>
        _memories.Values.Where(memory => memory.ChronicleId == chronicleId).ToArray();

    public static string MemoryKey(CuratedMemory memory) =>
        $"{memory.ChronicleId}|{memory.ContributorId}|{memory.Text}";

    public static IReadOnlyList<float> GenerateEmbedding(string text) => [];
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

    public static async Task<IReadOnlyDictionary<string, object?>> ExtractMetadataAsync(
        string text,
        IChatCompletionClient completionClient,
        CancellationToken cancellationToken = default)
    {
        var json = await completionClient.CompleteAsync(
            BuildExtractionPrompt(text),
            true,
            cancellationToken);
        return ParseExtraction(json);
    }
}
