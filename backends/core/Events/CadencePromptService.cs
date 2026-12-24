using System.Globalization;
using System.Text.Json;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Events;

/// <summary>
/// Produces due prompt records for a check-in cadence event. The prompt is
/// persisted idempotently per chronicle/contributor/day after cadence filtering.
/// </summary>
public sealed class CadencePromptService(
    IDocumentStore documents,
    IMemoryRetriever retriever,
    IChatCompletionClient chatClient,
    ILogger<CadencePromptService>? logger = null
)
{
    public async Task<JObject?> HandleAsync(
        JsonElement data,
        DateTimeOffset? now = null,
        CancellationToken cancellationToken = default
    )
    {
        var timestamp = now ?? DateTimeOffset.UtcNow;
        var chronicleId = ReadString(data, "chronicle_id") ?? ReadString(data, "chronicleId");
        var contributorId = ReadString(data, "contributor_id") ?? ReadString(data, "contributorId");
        if (string.IsNullOrWhiteSpace(chronicleId) || string.IsNullOrWhiteSpace(contributorId))
            return null;

        var contributor = await documents.GetAsync(
            "contributors",
            contributorId,
            null,
            cancellationToken
        );
        if (contributor is null)
        {
            var matches = await documents.ListAsync("contributors", null, cancellationToken);
            contributor = matches.FirstOrDefault(candidate =>
                candidate["id"]?.Value<string>() == contributorId
                || candidate["userId"]?.Value<string>() == contributorId
            );
        }

        var cadence = ReadCadence(contributor, chronicleId)
            ?? ReadString(data, "cadence")
            ?? "none";
        var lastPromptAt = await LastPromptAtAsync(chronicleId, contributorId, cancellationToken);
        if (!Prompter.IsDue(cadence, lastPromptAt, timestamp))
            return null;

        var alias = ReadAlias(contributor, chronicleId)
            ?? ReadString(data, "alias")
            ?? "Contributor";
        var householdId = contributor?["householdId"]?.Value<string>()
            ?? ReadString(data, "household_id")
            ?? ReadString(data, "householdId");
        IReadOnlyList<string> memories;
        try
        {
            using (AiCallContext.Begin(householdId ?? chronicleId, "rag"))
            {
                memories = await retriever.RetrieveAsync(
                    chronicleId,
                    contributorId,
                    "Ask a warm check-in question about a family memory",
                    5,
                    householdId,
                    cancellationToken
                );
            }
        }
        catch (AiQuotaExceededException exception)
        {
            memories = [];
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(
                    exception,
                    "RAG retrieval quota deferred for {ChronicleId}/{ContributorId}; continuing without memories",
                    chronicleId,
                    contributorId
                );
        }
        string? question = null;
        try
        {
            using var promptScope = AiCallContext.Begin(householdId ?? chronicleId, "prompter");
            question = await Prompter.GenerateQuestionAsync(
                new PromptContext(
                    chronicleId,
                    contributorId,
                    alias,
                    Memories: memories,
                    HouseholdId: householdId
                ),
                chatClient,
                cancellationToken
            );
        }
        catch (InvalidOperationException exception)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(
                    exception,
                    "Prompt model is not configured; persisting prompt without question"
                );
        }
        catch (AiQuotaExceededException exception)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(
                    exception,
                    "Prompt quota deferred for {ChronicleId}/{ContributorId}; persisting prompt without question",
                    chronicleId,
                    contributorId
                );
        }

        var promptId = $"prompt-{chronicleId}-{contributorId}-{timestamp:yyyyMMdd}";
        var prompt = new JObject
        {
            ["id"] = promptId,
            ["householdId"] = householdId,
            ["chronicleId"] = chronicleId,
            ["contributorId"] = contributorId,
            ["alias"] = alias,
            ["cadence"] = cadence,
            ["question"] = question,
            ["status"] = "pending",
            ["createdAt"] = timestamp.ToString("O", CultureInfo.InvariantCulture),
        };
        await documents.UpsertAsync("prompts", prompt, cancellationToken);
        return prompt;
    }

    private async Task<DateTimeOffset?> LastPromptAtAsync(
        string chronicleId,
        string contributorId,
        CancellationToken cancellationToken
    )
    {
        var prompts = await documents.ListAsync(
            "prompts",
            new Dictionary<string, string>
            {
                ["chronicleId"] = chronicleId,
                ["contributorId"] = contributorId,
            },
            cancellationToken
        );
        var latest = prompts
            .Select(prompt => prompt["createdAt"]?.Value<string>())
            .Where(value => !string.IsNullOrWhiteSpace(value))
            .Select(value =>
                DateTimeOffset.TryParse(
                    value,
                    CultureInfo.InvariantCulture,
                    DateTimeStyles.RoundtripKind,
                    out var parsed
                )
                    ? parsed
                    : (DateTimeOffset?)null
            )
            .Where(value => value is not null)
            .Max();
        return latest;
    }

    private static string? ReadCadence(JObject? contributor, string chronicleId)
    {
        var cadence = contributor?["promptCadence"];
        if (cadence is JObject map)
            return map[chronicleId]?.Value<string>();
        return cadence?.Type == JTokenType.String ? cadence.Value<string>() : null;
    }

    private static string? ReadAlias(JObject? contributor, string chronicleId)
    {
        var alias = contributor?["displayAlias"];
        if (alias is JObject map)
        {
            return map[chronicleId]?.Value<string>()
                ?? map["*"]?.Value<string>()
                ?? map.Properties()
                    .Select(property => property.Value?.Value<string>())
                    .FirstOrDefault();
        }

        return alias?.Type == JTokenType.String ? alias.Value<string>() : null;
    }

    private static string? ReadString(JsonElement data, string property) =>
        data.ValueKind == JsonValueKind.Object
        && data.TryGetProperty(property, out var value)
        && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
