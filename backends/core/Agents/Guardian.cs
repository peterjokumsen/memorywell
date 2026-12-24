using System.Text.Json;
using MemoryWell.Core.Events;

namespace MemoryWell.Core.Agents;

public sealed record GuardianScore(
    double Safety = 0,
    double Sensitivity = 0,
    double Quality = 1,
    double Duplicate = 0,
    IReadOnlyList<string>? Reasons = null
)
{
    public bool Flagged => Safety >= 0.7 || Sensitivity >= 0.7 || Duplicate >= 0.8 || Quality < 0.3;
}

public sealed record GuardianFlag(
    string MemoryId,
    string Reason,
    double Score,
    string Status = "pending"
);

public static class Guardian
{
    public const string ScoringSystem =
        "You score a family memory submission for safety, sensitivity, quality, "
        + "and duplicate-likelihood. Return JSON with keys: safety (0-1), "
        + "sensitivity (0-1), quality (0-1), duplicate (0-1), reasons (list of "
        + "short strings).";

    public static IReadOnlyList<ChatMessage> BuildScoringPrompt(string text) =>
        [new ChatMessage("system", ScoringSystem), new ChatMessage("user", text)];

    public static async Task<GuardianScore> ScoreAsync(
        string text,
        IChatCompletionClient completionClient,
        CancellationToken cancellationToken = default
    )
    {
        var response = await completionClient.CompleteAsync(
            BuildScoringPrompt(text),
            true,
            cancellationToken
        );
        using var document = JsonDocument.Parse(response);
        var root = document.RootElement;
        return new GuardianScore(
            ReadNumber(root, "safety", 0),
            ReadNumber(root, "sensitivity", 0),
            ReadNumber(root, "quality", 1),
            ReadNumber(root, "duplicate", 0),
            ReadReasons(root)
        );
    }

    public static GuardianFlag BuildFlag(string memoryId, GuardianScore score)
    {
        var reason = score.Reasons is { Count: > 0 } reasons
            ? string.Join(",", reasons)
            : "threshold";
        var top = Math.Max(
            Math.Max(score.Safety, score.Sensitivity),
            Math.Max(score.Duplicate, 1 - score.Quality)
        );
        return new GuardianFlag(memoryId, reason, top);
    }

    public static DomainEvent EmitMemoryFlagged(
        string memoryId,
        GuardianScore score,
        string? flagId = null,
        string? householdId = null,
        string? chronicleId = null,
        string? contributorId = null
    )
    {
        var flag = BuildFlag(memoryId, score);
        var data = new Dictionary<string, object?>
        {
            ["memory_id"] = flag.MemoryId,
            ["reason"] = flag.Reason,
            ["score"] = flag.Score,
            ["status"] = flag.Status,
        };
        if (flagId is not null)
            data["flag_id"] = flagId;
        if (householdId is not null)
            data["household_id"] = householdId;
        if (chronicleId is not null)
            data["chronicle_id"] = chronicleId;
        if (contributorId is not null)
            data["contributor_id"] = contributorId;
        return new DomainEvent("memory.flagged", $"memories/{memoryId}", data, Id: flagId);
    }

    public static (bool Ok, string Reason) ValidateAlias(
        string requested,
        ISet<string> existing,
        string? ownCurrent = null
    )
    {
        if (string.IsNullOrWhiteSpace(requested))
            return (false, "empty");
        if (existing.Contains(requested) && requested != ownCurrent)
            return (false, "not-unique");
        if (requested.Length > 40)
            return (false, "too-long");
        if (requested != ownCurrent && existing.Contains(requested))
            return (false, "conflict");
        return (true, "ok");
    }

    public static DomainEvent ApplyAlias(
        string contributorId,
        string newAlias,
        string? chronicleId = null,
        string? previousAlias = null,
        string? householdId = null,
        string? memoryId = null
    )
    {
        var data = new Dictionary<string, object?>
        {
            ["contributor_id"] = contributorId,
            ["display_alias"] = newAlias,
        };
        if (chronicleId is not null)
            data["chronicle_id"] = chronicleId;
        if (previousAlias is not null)
            data["previous_alias"] = previousAlias;
        if (householdId is not null)
            data["household_id"] = householdId;
        if (memoryId is not null)
            data["memory_id"] = memoryId;
        var subject = chronicleId is null
            ? $"contributors/{contributorId}/aliases"
            : $"contributors/{contributorId}/aliases/{chronicleId}";
        return new DomainEvent("alias.updated", subject, data);
    }

    private static double ReadNumber(JsonElement source, string property, double fallback) =>
        source.TryGetProperty(property, out var value) && value.TryGetDouble(out var number)
            ? number
            : fallback;

    private static string[] ReadReasons(JsonElement source)
    {
        if (
            !source.TryGetProperty("reasons", out var reasons)
            || reasons.ValueKind != JsonValueKind.Array
        )
            return [];

        return reasons
            .EnumerateArray()
            .Where(item => item.ValueKind == JsonValueKind.String)
            .Select(item => item.GetString() ?? "")
            .ToArray();
    }
}
