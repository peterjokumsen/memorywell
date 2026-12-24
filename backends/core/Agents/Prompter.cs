namespace MemoryWell.Core.Agents;

public sealed record PromptContext(
    string ChronicleId,
    string ContributorId,
    string Alias,
    string Persona = Persona.DefaultName,
    IReadOnlyList<string>? Memories = null,
    string Mode = "checkin",
    string? NewMemory = null,
    string? HouseholdId = null
);

public sealed record ChatMessage(string Role, string Content);

public static class Prompter
{
    public static Task<string> GenerateQuestionAsync(
        PromptContext context,
        IChatCompletionClient completionClient,
        CancellationToken cancellationToken = default
    ) => completionClient.CompleteAsync(BuildPrompt(context), false, cancellationToken);

    public static IReadOnlyList<ChatMessage> BuildPrompt(PromptContext context)
    {
        var memoriesText = context.Memories is { Count: > 0 }
            ? string.Join("\n", context.Memories.Select(memory => $"- {memory}"))
            : "(none)";

        var user =
            context.Mode == "followup" && context.NewMemory is not null
                ? $"Contributor alias: {context.Alias}\n"
                    + $"Chronicle: {context.ChronicleId}\n"
                    + $"New memory just shared: {context.NewMemory}\n"
                    + "Ask one short question that digs into a detail or feeling from that memory."
                : $"Contributor alias: {context.Alias}\n"
                    + $"Chronicle: {context.ChronicleId}\n"
                    + "Relevant memories:\n"
                    + memoriesText
                    + "\nAsk one short question that invites a new memory.";

        return
        [
            new ChatMessage("system", Persona.Get(context.Persona)),
            new ChatMessage("user", user),
        ];
    }

    public static string SnapshotAlias(string alias) => alias;

    public static string GetAlias(object? contributor, string chronicleId)
    {
        if (
            contributor is not IReadOnlyDictionary<string, object?> dictionary
            || !dictionary.TryGetValue("displayAlias", out var aliases)
        )
        {
            return contributor is IDictionary<string, object?>
                ? "Contributor"
                : contributor?.ToString() ?? "";
        }

        if (aliases is IReadOnlyDictionary<string, string> readOnlyAliases)
        {
            if (readOnlyAliases.TryGetValue(chronicleId, out var exactAlias))
                return exactAlias;
            if (readOnlyAliases.Values.FirstOrDefault() is { } firstAlias)
                return firstAlias;
        }

        if (aliases is IDictionary<string, string> mutableAliases)
        {
            if (mutableAliases.TryGetValue(chronicleId, out var exactAlias))
                return exactAlias;
            if (mutableAliases.Values.FirstOrDefault() is { } firstAlias)
                return firstAlias;
        }

        return contributor is IDictionary<string, object?>
            ? "Contributor"
            : contributor.ToString()!;
    }

    public static bool IsDue(string cadence, DateTimeOffset? lastAt, DateTimeOffset? now = null)
    {
        var current = now ?? DateTimeOffset.UtcNow;
        if (cadence is "none" or "special-occasions")
            return false;
        if (lastAt is null)
            return true;

        var previous = lastAt.Value.ToUniversalTime();
        return cadence switch
        {
            "weekly" => current >= previous.AddDays(7),
            "monthly" => current >= previous.AddMonths(1),
            _ => false,
        };
    }
}
