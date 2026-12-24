using System.Text.Json;
using MemoryWell.Core.Agents;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public sealed class MemoryChangeFeedProcessor(
    IEmbeddingClient embeddingClient,
    GuardianProcessingService guardian,
    ILogger<MemoryChangeFeedProcessor>? logger = null
)
{
    public async Task<int> ProcessAsync(
        IEnumerable<JObject> documents,
        CancellationToken cancellationToken = default
    )
    {
        var processed = 0;
        foreach (var document in documents)
            processed += await ProcessDocumentAsync(document, cancellationToken);

        return processed;
    }

    private async Task<int> ProcessDocumentAsync(
        JObject document,
        CancellationToken cancellationToken
    )
    {
        MemoryDocument? memory;
        try
        {
            memory = document.ToObject<MemoryDocument>();
        }
        catch (Exception exception)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(exception, "Skipping malformed memory change feed document");
            return 0;
        }

        if (memory is null || string.IsNullOrWhiteSpace(memory.Id))
            return 0;
        if (
            memory.ChangeFeedProcessed
            && !string.IsNullOrWhiteSpace(memory.GuardianStatus)
            && memory.Embedding is { Count: EmbeddingDimensions.Size }
        )
        {
            return 0;
        }

        try
        {
            if (memory.Embedding is null || memory.Embedding.Count != EmbeddingDimensions.Size)
            {
                using var scope = AiCallContext.Begin(memory.HouseholdId, "embedding");
                var embedding = await Curator.GenerateEmbeddingAsync(
                    memory.Content,
                    embeddingClient,
                    cancellationToken
                );
                memory.Embedding = embedding.ToList();
            }

            await guardian.ProcessAsync(memory, cancellationToken);
            return 1;
        }
        catch (AiQuotaExceededException exception)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(
                    exception,
                    "AI quota exceeded while processing change feed memory {MemoryId}; deferring",
                    memory.Id
                );
            await guardian.DeferForQuotaAsync(memory, cancellationToken);
            return 1;
        }
    }
}

public sealed class GuardianMessageHandler(
    IMemoryRepository repository,
    GuardianProcessingService guardian,
    ILogger<GuardianMessageHandler>? logger = null
)
{
    public async Task HandleAsync(string body, CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(body))
            throw new InvalidOperationException("Guardian message body is empty.");

        using var payload = JsonDocument.Parse(body);
        var root = payload.RootElement;
        var memoryId = ReadString(root, "memory_id")
            ?? ReadString(root, "memoryId")
            ?? ReadString(root, "id");
        var chronicleId = ReadString(root, "chronicle_id") ?? ReadString(root, "chronicleId");
        if (string.IsNullOrWhiteSpace(memoryId))
            throw new InvalidOperationException("Guardian message is missing memory_id.");

        var memory = await repository.GetAsync(memoryId, chronicleId, cancellationToken);
        if (memory is null)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(
                    "Guardian message references unknown memory {MemoryId}",
                    memoryId
                );
            return;
        }

        if (memory.ChangeFeedProcessed && !string.IsNullOrWhiteSpace(memory.GuardianStatus))
        {
            if (logger?.IsEnabled(LogLevel.Information) == true)
                logger.LogInformation(
                    "Guardian message skipped for already processed memory {MemoryId}",
                    memoryId
                );
            return;
        }

        try
        {
            await guardian.ProcessAsync(memory, cancellationToken);
        }
        catch (AiQuotaExceededException exception)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(
                    exception,
                    "AI quota exceeded for guardian message {MemoryId}; deferring",
                    memoryId
                );
            await guardian.DeferForQuotaAsync(memory, cancellationToken);
        }
    }

    private static string? ReadString(JsonElement element, string property) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(property, out var value)
        && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}

public sealed class MemoryDigestHandler(
    IMemoryRepository repository,
    DigestService digestService,
    ILogger<MemoryDigestHandler>? logger = null
)
{
    public async Task HandleAsync(string body, CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(body))
            throw new InvalidOperationException("Digest message body is empty.");

        using var payload = JsonDocument.Parse(body);
        var root = payload.RootElement;
        var chronicleId = ReadString(root, "chronicle_id") ?? ReadString(root, "chronicleId");
        var householdId = ReadString(root, "household_id") ?? ReadString(root, "householdId");
        var memoryId = ReadString(root, "memory_id") ?? ReadString(root, "memoryId");
        if (string.IsNullOrWhiteSpace(chronicleId) && !string.IsNullOrWhiteSpace(memoryId))
        {
            var memory = await repository.GetAsync(memoryId, null, cancellationToken);
            chronicleId = memory?.ChronicleId;
            householdId ??= memory?.HouseholdId;
        }

        if (string.IsNullOrWhiteSpace(chronicleId))
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning("Digest message did not contain a chronicle id");
            return;
        }

        await digestService.GenerateAsync(chronicleId, householdId, null, cancellationToken);
    }

    private static string? ReadString(JsonElement element, string property) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(property, out var value)
        && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
