using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public sealed record AliasProcessingResult(
    bool Applied,
    string? Reason,
    string? FlagId,
    JObject? History
);

/// <summary>
/// Scores memories, persists idempotent review flags, validates alias change
/// requests, records alias history, and emits the documented lifecycle events.
/// </summary>
public sealed class GuardianProcessingService(
    IMemoryRepository repository,
    IDocumentStore documents,
    IChatCompletionClient chatClient,
    IEventPublisher events
)
{
    private const string HouseholdIdField = "householdId";

    public async Task<MemoryDocument> ProcessAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    )
    {
        ArgumentNullException.ThrowIfNull(memory);
        var content = memory.Content;
        GuardianScore score;
        using (AiCallContext.Begin(memory.HouseholdId, "guardian"))
        {
            score = await Guardian.ScoreAsync(content, chatClient, cancellationToken);
        }
        var status = "clean";
        string? flagId = null;

        if (score.Flagged)
        {
            flagId = FlagId(memory);
            var flag = Guardian.BuildFlag(memory.Id, score);
            var preview = Truncate(content, 160);
            var flagDocument = new JObject
            {
                ["id"] = flagId,
                [HouseholdIdField] = memory.HouseholdId,
                ["chronicleId"] = memory.ChronicleId,
                ["contributorId"] = memory.ContributorId,
                ["memoryId"] = memory.Id,
                ["type"] = "memory",
                ["status"] = flag.Status,
                ["reason"] = flag.Reason,
                ["score"] = flag.Score,
                ["authorAlias"] = memory.AliasAtWriteTime,
                ["contentPreview"] = preview,
                ["timestamp"] = DateTimeOffset.UtcNow.ToString("O"),
            };
            await documents.UpsertAsync("flags", flagDocument, cancellationToken);
            status = "flagged";
            await events.PublishAsync(
                Guardian.EmitMemoryFlagged(
                    memory.Id,
                    score,
                    flagId,
                    memory.HouseholdId,
                    memory.ChronicleId,
                    memory.ContributorId
                ),
                cancellationToken
            );
        }

        if (memory.AliasChangeRequested && !string.IsNullOrWhiteSpace(memory.RequestedAlias))
        {
            var aliasResult = await ProcessAliasAsync(memory, score, cancellationToken);
            if (!aliasResult.Applied)
            {
                flagId ??= aliasResult.FlagId;
                if (status == "clean")
                    status = "alias-pending";
            }
        }

        var updated = new MemoryDocument
        {
            Id = memory.Id,
            HouseholdId = memory.HouseholdId,
            ChronicleId = memory.ChronicleId,
            ContributorId = memory.ContributorId,
            AliasAtWriteTime = memory.AliasAtWriteTime,
            AuthorAlias = memory.AuthorAlias,
            AuthorName = memory.AuthorName,
            AuthorRelation = memory.AuthorRelation,
            Body = memory.Body,
            Text = memory.Text,
            Topic = memory.Topic,
            Milestone = memory.Milestone,
            MilestoneChapter = memory.MilestoneChapter,
            Date = memory.Date,
            AliasChangeRequested = memory.AliasChangeRequested,
            RequestedAlias = memory.RequestedAlias,
            Embedding = memory.Embedding,
            PromptId = memory.PromptId,
            ParentMemoryId = memory.ParentMemoryId,
            TurnCount = memory.TurnCount,
            ConversationId = memory.ConversationId,
            IsDeleted = memory.IsDeleted,
            IsPrivate = memory.IsPrivate,
            CreatedAt = memory.CreatedAt,
            UpdatedAt = DateTimeOffset.UtcNow,
            ChangeFeedProcessed = true,
            GuardianStatus = status,
            GuardianFlagId = flagId,
        };
        return await repository.SaveAsync(updated, cancellationToken);
    }

    public async Task<MemoryDocument> DeferForQuotaAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    )
    {
        ArgumentNullException.ThrowIfNull(memory);
        memory.GuardianStatus = "quota-deferred";
        memory.ChangeFeedProcessed = false;
        memory.UpdatedAt = DateTimeOffset.UtcNow;
        var saved = await repository.SaveAsync(memory, cancellationToken);
        await events.PublishAsync(
            Guardian.EmitMemoryFlagged(
                saved.Id,
                new GuardianScore(Safety: 1, Reasons: ["ai-quota-deferred"]),
                Uuid5.Create($"flag|memory|{saved.Id}").ToString(),
                saved.HouseholdId,
                saved.ChronicleId,
                saved.ContributorId
            ),
            cancellationToken
        );
        return saved;
    }

    private async Task<AliasProcessingResult> ProcessAliasAsync(
        MemoryDocument memory,
        GuardianScore score,
        CancellationToken cancellationToken
    )
    {
        var requestedAlias = memory.RequestedAlias!.Trim();
        await events.PublishAsync(
            new DomainEvent(
                "alias.requested",
                $"contributors/{memory.ContributorId}/aliases/{memory.ChronicleId}",
                new Dictionary<string, object?>
                {
                    ["memory_id"] = memory.Id,
                    ["contributor_id"] = memory.ContributorId,
                    ["chronicle_id"] = memory.ChronicleId,
                    ["household_id"] = memory.HouseholdId,
                    ["requested_alias"] = requestedAlias,
                    ["alias_at_write_time"] = memory.AliasAtWriteTime,
                },
                Id: Uuid5.Create($"alias.requested|{memory.Id}|{requestedAlias}").ToString()
            ),
            cancellationToken
        );

        IReadOnlyList<JObject> contributors;
        if (string.IsNullOrWhiteSpace(memory.HouseholdId))
        {
            contributors = await documents.ListAsync("contributors", null, cancellationToken);
        }
        else
        {
            contributors = await documents.ListAsync(
                "contributors",
                new Dictionary<string, string> { [HouseholdIdField] = memory.HouseholdId },
                cancellationToken
            );
        }

        var existingAliases = new HashSet<string>(StringComparer.Ordinal);
        JObject? contributor = null;
        foreach (var candidate in contributors)
        {
            if (
                candidate["id"]?.Value<string>() == memory.ContributorId
                || candidate["userId"]?.Value<string>() == memory.ContributorId
            )
            {
                contributor = candidate;
            }

            foreach (var alias in ReadAliases(candidate, memory.ChronicleId))
                existingAliases.Add(alias);
        }

        var ownCurrent = contributor is null
            ? memory.AliasAtWriteTime
            : ReadAlias(contributor, memory.ChronicleId) ?? memory.AliasAtWriteTime;
        var validation = Guardian.ValidateAlias(requestedAlias, existingAliases, ownCurrent);
        if (!validation.Ok)
        {
            var flagId = AliasFlagId(memory);
            var flagDocument = new JObject
            {
                ["id"] = flagId,
                [HouseholdIdField] = memory.HouseholdId,
                ["chronicleId"] = memory.ChronicleId,
                ["contributorId"] = memory.ContributorId,
                ["memoryId"] = memory.Id,
                ["type"] = "alias",
                ["status"] = "pending",
                ["reason"] = validation.Reason,
                ["score"] = Math.Max(score.Safety, score.Sensitivity),
                ["authorAlias"] = memory.AliasAtWriteTime,
                ["requestedAlias"] = requestedAlias,
                ["contentPreview"] = $"{ownCurrent} → {requestedAlias}",
                ["timestamp"] = DateTimeOffset.UtcNow.ToString("O"),
            };
            await documents.UpsertAsync("flags", flagDocument, cancellationToken);
            return new AliasProcessingResult(false, validation.Reason, flagId, null);
        }

        var historyId = Uuid5
            .Create($"alias-history|{memory.ContributorId}|{memory.ChronicleId}|{requestedAlias}")
            .ToString();
        var existingHistory = await documents.GetAsync(
            "aliasHistory",
            historyId,
            memory.ChronicleId,
            cancellationToken
        );
        var aliasUpdatedId = Uuid5
            .Create($"alias.updated|{memory.ContributorId}|{memory.ChronicleId}|{requestedAlias}")
            .ToString();
        if (existingHistory is not null)
        {
            await events.PublishAsync(
                Guardian.ApplyAlias(
                    memory.ContributorId,
                    requestedAlias,
                    memory.ChronicleId,
                    existingHistory["previousAlias"]?.Value<string>() ?? ownCurrent,
                    memory.HouseholdId,
                    memory.Id
                ) with
                {
                    Id = aliasUpdatedId,
                },
                cancellationToken
            );
            return new AliasProcessingResult(true, "ok", null, existingHistory);
        }

        if (contributor is not null)
        {
            var aliases = contributor["displayAlias"] as JObject ?? new JObject();
            aliases[memory.ChronicleId] = requestedAlias;
            contributor["displayAlias"] = aliases;
            await documents.UpsertAsync("contributors", contributor, cancellationToken);
        }

        var history = new JObject
        {
            ["id"] = historyId,
            [HouseholdIdField] = memory.HouseholdId,
            ["chronicleId"] = memory.ChronicleId,
            ["contributorId"] = memory.ContributorId,
            ["previousAlias"] = ownCurrent,
            ["newAlias"] = requestedAlias,
            ["sourceFlagId"] = (string?)null,
            ["changedAt"] = DateTimeOffset.UtcNow.ToString("O"),
        };
        await documents.UpsertAsync("aliasHistory", history, cancellationToken);
        await events.PublishAsync(
            Guardian.ApplyAlias(
                memory.ContributorId,
                requestedAlias,
                memory.ChronicleId,
                ownCurrent,
                memory.HouseholdId,
                memory.Id
            ) with
            {
                Id = aliasUpdatedId,
            },
            cancellationToken
        );
        return new AliasProcessingResult(true, "ok", null, history);
    }

    private static string FlagId(MemoryDocument memory) =>
        Uuid5.Create($"flag|memory|{memory.Id}").ToString();

    private static string AliasFlagId(MemoryDocument memory) =>
        Uuid5.Create($"flag|alias|{memory.Id}").ToString();

    private static string Truncate(string value, int length) =>
        value.Length <= length ? value : value[..length];

    private static IEnumerable<string> ReadAliases(JObject contributor, string chronicleId)
    {
        var alias = ReadAlias(contributor, chronicleId);
        return alias is null ? [] : [alias];
    }

    private static string? ReadAlias(JObject contributor, string chronicleId)
    {
        var displayAlias = contributor["displayAlias"];
        if (displayAlias is JObject map)
        {
            var exact = map[chronicleId]?.Value<string>();
            if (!string.IsNullOrWhiteSpace(exact))
                return exact;
            var fallback = map["*"]?.Value<string>();
            if (!string.IsNullOrWhiteSpace(fallback))
                return fallback;
            return map.Properties()
                .Select(property => property.Value?.Value<string>())
                .FirstOrDefault(value => !string.IsNullOrWhiteSpace(value));
        }

        return displayAlias?.Type == JTokenType.String ? displayAlias.Value<string>() : null;
    }
}
