using System.Text.Json;
using MemoryWell.Core.Agents;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public sealed class MemoryWriterHandler(
    IMemoryRepository repository,
    IEmbeddingClient embeddingClient,
    ILogger<MemoryWriterHandler>? logger = null
)
{
    public async Task HandleAsync(string body, CancellationToken cancellationToken = default)
    {
        using var payload = MessagePayload.ParseObject(body, "Memory writer");
        var memory = await MemoryMessageLoader.LoadAsync(
            repository,
            payload.RootElement,
            "Memory writer",
            logger,
            cancellationToken
        );
        if (memory is null)
            return;

        if (memory.Embedding is { Count: EmbeddingDimensions.Size })
            return;

        using var scope = AiCallContext.Begin(memory.HouseholdId, "embedding");
        var embedding = await Curator.GenerateEmbeddingAsync(
            memory.Content,
            embeddingClient,
            cancellationToken
        );
        memory.Embedding = embedding.ToList();
        memory.UpdatedAt = DateTimeOffset.UtcNow;
        await repository.SaveAsync(memory, cancellationToken);
    }
}

public sealed class OwnerReviewMessageHandler(
    IDocumentStore documents,
    ILogger<OwnerReviewMessageHandler>? logger = null
)
{
    public async Task HandleAsync(string body, CancellationToken cancellationToken = default)
    {
        using var payload = MessagePayload.ParseObject(body, "Owner review");
        var root = payload.RootElement;
        var eventId = MessagePayload.ReadString(root, "event_id")
            ?? MessagePayload.ReadString(root, "id")
            ?? MessagePayload.ReadString(root, "flag_id");
        await ReviewFlagDocuments.UpsertAsync(documents, root, eventId, cancellationToken);
        if (logger?.IsEnabled(LogLevel.Information) == true)
            logger.LogInformation("Owner review flag processed");
    }
}

public sealed class AliasRequestedMessageHandler(
    IMemoryRepository repository,
    GuardianProcessingService guardian,
    ILogger<AliasRequestedMessageHandler>? logger = null
)
{
    public async Task HandleAsync(string body, CancellationToken cancellationToken = default)
    {
        using var payload = MessagePayload.ParseObject(body, "Alias requested");
        var root = payload.RootElement;
        var memory = await MemoryMessageLoader.LoadAsync(
            repository,
            root,
            "Alias requested",
            logger,
            cancellationToken
        );
        if (memory is null)
            return;

        var requestedAlias = MessagePayload.ReadString(root, "requested_alias")
            ?? MessagePayload.ReadString(root, "requestedAlias");
        if (
            memory.ChangeFeedProcessed
            && !string.IsNullOrWhiteSpace(memory.GuardianStatus)
            && (
                string.IsNullOrWhiteSpace(requestedAlias)
                || string.Equals(memory.RequestedAlias, requestedAlias, StringComparison.Ordinal)
            )
        )
        {
            if (logger?.IsEnabled(LogLevel.Information) == true)
                logger.LogInformation(
                    "Alias requested message skipped for already processed memory {MemoryId}",
                    memory.Id
                );
            return;
        }

        if (!string.IsNullOrWhiteSpace(requestedAlias))
        {
            memory.AliasChangeRequested = true;
            memory.RequestedAlias = requestedAlias;
        }

        await guardian.ProcessAsync(memory, cancellationToken);
    }
}

public sealed class AliasUpdatedMessageHandler(
    IDocumentStore documents,
    ILogger<AliasUpdatedMessageHandler>? logger = null
)
{
    public async Task HandleAsync(string body, CancellationToken cancellationToken = default)
    {
        using var payload = MessagePayload.ParseObject(body, "Alias updated");
        var root = payload.RootElement;
        var contributorId = MessagePayload.ReadString(root, "contributor_id")
            ?? MessagePayload.ReadString(root, "contributorId");
        var chronicleId = MessagePayload.ReadString(root, "chronicle_id")
            ?? MessagePayload.ReadString(root, "chronicleId");
        var displayAlias = MessagePayload.ReadString(root, "display_alias")
            ?? MessagePayload.ReadString(root, "displayAlias");
        if (
            string.IsNullOrWhiteSpace(contributorId)
            || string.IsNullOrWhiteSpace(chronicleId)
            || string.IsNullOrWhiteSpace(displayAlias)
        )
        {
            throw new InvalidOperationException(
                "Alias updated message is missing contributor_id, chronicle_id, or display_alias."
            );
        }

        var householdId = MessagePayload.ReadString(root, "household_id")
            ?? MessagePayload.ReadString(root, "householdId");
        var previousAlias = MessagePayload.ReadString(root, "previous_alias")
            ?? MessagePayload.ReadString(root, "previousAlias");
        var contributor = await documents.GetAsync(
            "contributors",
            contributorId,
            householdId,
            cancellationToken
        );
        if (contributor is not null)
        {
            var aliases = contributor["displayAlias"] as JObject ?? new JObject();
            aliases[chronicleId] = displayAlias;
            contributor["displayAlias"] = aliases;
            await documents.UpsertAsync("contributors", contributor, cancellationToken);
        }

        var historyId = Uuid5
            .Create($"alias-history|{contributorId}|{chronicleId}|{displayAlias}")
            .ToString();
        var existing = await documents.GetAsync(
            "aliasHistory",
            historyId,
            chronicleId,
            cancellationToken
        );
        if (existing is null)
        {
            await documents.UpsertAsync(
                "aliasHistory",
                new JObject
                {
                    ["id"] = historyId,
                    ["householdId"] = householdId,
                    ["chronicleId"] = chronicleId,
                    ["contributorId"] = contributorId,
                    ["previousAlias"] = previousAlias,
                    ["newAlias"] = displayAlias,
                    ["sourceFlagId"] = null,
                    ["changedAt"] = DateTimeOffset.UtcNow.ToString("O"),
                },
                cancellationToken
            );
        }

        if (logger?.IsEnabled(LogLevel.Information) == true)
            logger.LogInformation(
                "Alias update processed for contributor {ContributorId}",
                contributorId
            );
    }
}

internal static class MemoryMessageLoader
{
    public static async Task<MemoryDocument?> LoadAsync(
        IMemoryRepository repository,
        JsonElement root,
        string messageName,
        ILogger? logger,
        CancellationToken cancellationToken
    )
    {
        var memoryId = MessagePayload.ReadString(root, "memory_id")
            ?? MessagePayload.ReadString(root, "memoryId");
        var chronicleId = MessagePayload.ReadString(root, "chronicle_id")
            ?? MessagePayload.ReadString(root, "chronicleId");
        if (string.IsNullOrWhiteSpace(memoryId))
            throw new InvalidOperationException($"{messageName} message is missing memory_id.");

        var memory = await repository.GetAsync(memoryId, chronicleId, cancellationToken);
        if (memory is null && logger?.IsEnabled(LogLevel.Warning) == true)
            logger.LogWarning(
                "{MessageName} message references unknown memory {MemoryId}",
                messageName,
                memoryId
            );
        return memory;
    }
}
