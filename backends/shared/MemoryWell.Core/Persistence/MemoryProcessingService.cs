using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;

namespace MemoryWell.Core.Persistence;

public sealed record MemoryWriteRequest(
    string ChronicleId,
    string ContributorId,
    string Alias,
    string Text,
    string? HouseholdId = null,
    string? Id = null,
    string? Date = null,
    string? Topic = null,
    string? Milestone = null,
    bool AliasChangeRequested = false,
    string? RequestedAlias = null,
    string? AuthorName = null,
    string? AuthorRelation = null,
    string? PromptId = null,
    string? ParentMemoryId = null,
    int TurnCount = 0,
    string? ConversationId = null);

public interface IMemoryWriter
{
    Task<MemoryDocument> ProcessAsync(
        MemoryWriteRequest request,
        CancellationToken cancellationToken = default);
}

/// <summary>
/// Single write path for memories created by the API, BFF, or event
/// consumers: metadata extraction, embedding generation, durable persistence,
/// Postgres mirroring, Guardian processing, and event emission.
/// </summary>
public sealed class MemoryProcessingService(
    IMemoryRepository repository,
    IChatCompletionClient chatClient,
    IEmbeddingClient embeddingClient,
    GuardianProcessingService? guardian = null,
    IEventPublisher? events = null) : IMemoryWriter
{
    public async Task<MemoryDocument> ProcessAsync(
        MemoryWriteRequest request,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        IReadOnlyDictionary<string, object?> extracted;
        try
        {
            using var scope = AiCallContext.Begin(request.HouseholdId, "curator");
            extracted = await Curator.ExtractMetadataAsync(request.Text, chatClient, cancellationToken);
        }
        catch (AiQuotaExceededException)
        {
            extracted = Curator.DeterministicFallbackExtraction();
        }

        var curated = CuratedMemory.FromExtraction(
            request.ChronicleId,
            request.ContributorId,
            request.Text,
            request.Alias,
            extracted);
        List<float>? embedding = null;
        try
        {
            using var scope = AiCallContext.Begin(request.HouseholdId, "embedding");
            embedding = (await Curator.GenerateEmbeddingAsync(
                request.Text,
                embeddingClient,
                cancellationToken)).ToList();
        }
        catch (AiQuotaExceededException)
        {
            // Memory capture is durable; the missing embedding can be filled by
            // the change-feed/retry path after quota resets.
            embedding = null;
        }
        var now = DateTimeOffset.UtcNow;

        var memory = new MemoryDocument
        {
            Id = request.Id ?? Uuid5.Create(
                $"memory|{request.ChronicleId}|{request.ContributorId}|{request.Alias}|{request.Text}").ToString(),
            HouseholdId = request.HouseholdId,
            ChronicleId = request.ChronicleId,
            ContributorId = request.ContributorId,
            AliasAtWriteTime = request.Alias,
            AuthorAlias = request.Alias,
            AuthorName = request.AuthorName ?? request.Alias,
            AuthorRelation = request.AuthorRelation ?? "",
            Body = request.Text,
            Text = request.Text,
            Topic = string.IsNullOrWhiteSpace(request.Topic) ? curated.Topic : request.Topic,
            Milestone = request.Milestone ?? curated.Milestone,
            MilestoneChapter = request.Milestone ?? curated.Milestone,
            Date = request.Date ?? curated.Date,
            AliasChangeRequested = request.AliasChangeRequested || curated.AliasChangeRequested,
            RequestedAlias = request.RequestedAlias ?? curated.RequestedAlias,
            Embedding = embedding,
            PromptId = request.PromptId,
            ParentMemoryId = request.ParentMemoryId,
            TurnCount = request.TurnCount,
            ConversationId = request.ConversationId,
            CreatedAt = now,
            UpdatedAt = now,
        };

        var saved = await repository.SaveAsync(memory, cancellationToken);
        if (events is not null)
        {
            await events.PublishAsync(
                new DomainEvent(
                    "memory.recorded",
                    $"memories/{saved.Id}",
                    new Dictionary<string, object?>
                    {
                        ["memory_id"] = saved.Id,
                        ["household_id"] = saved.HouseholdId,
                        ["chronicle_id"] = saved.ChronicleId,
                        ["contributor_id"] = saved.ContributorId,
                        ["alias"] = saved.AliasAtWriteTime,
                        ["topic"] = saved.Topic,
                        ["created_at"] = saved.CreatedAt,
                    },
                    Id: Uuid5.Create($"memory.recorded|{saved.Id}").ToString()),
                cancellationToken);
        }

        if (guardian is not null)
        {
            try
            {
                using var scope = AiCallContext.Begin(saved.HouseholdId, "guardian");
                saved = await guardian.ProcessAsync(saved, cancellationToken);
            }
            catch (AiQuotaExceededException)
            {
                saved = await DeferGuardianAsync(saved, cancellationToken);
            }
        }

        return saved;
    }

    private async Task<MemoryDocument> DeferGuardianAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken)
    {
        memory.GuardianStatus = "quota-deferred";
        memory.ChangeFeedProcessed = false;
        memory.UpdatedAt = DateTimeOffset.UtcNow;
        var saved = await repository.SaveAsync(memory, cancellationToken);
        if (events is not null)
        {
            await events.PublishAsync(
                Guardian.EmitMemoryFlagged(
                    saved.Id,
                    new GuardianScore(Safety: 1, Reasons: ["ai-quota-deferred"]),
                    Uuid5.Create($"flag|memory|{saved.Id}").ToString(),
                    saved.HouseholdId,
                    saved.ChronicleId,
                    saved.ContributorId),
                cancellationToken);
        }
        return saved;
    }
}
