using System.Text.Json;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Events;

/// <summary>
/// Dispatches Event Grid deliveries to the real handler for each subscription:
/// cadence prompt creation, Service Bus bridges, and owner-review flag writes.
/// </summary>
public sealed class EventGridHandlerService(
    IServiceBusPublisher bus,
    IDocumentStore documents,
    CadencePromptService cadence,
    ILogger<EventGridHandlerService>? logger = null)
{
    public static readonly IReadOnlySet<string> Handlers = new HashSet<string>(StringComparer.Ordinal)
    {
        "checkin-due",
        "voice-received",
        "memory-recorded",
        "memory-flagged",
        "alias-requested",
        "alias-updated",
    };

    public static bool IsKnownHandler(string handler) => Handlers.Contains(handler);

    public async Task HandleAsync(
        string handler,
        JsonElement eventElement,
        CancellationToken cancellationToken = default)
    {
        var eventType = ReadString(eventElement, "eventType") ?? "";
        var eventId = ReadString(eventElement, "id");
        var subject = ReadString(eventElement, "subject") ?? "";
        var data = eventElement.ValueKind == JsonValueKind.Object
            && eventElement.TryGetProperty("data", out var dataElement)
                ? dataElement
                : default;

        switch (handler)
        {
            case "checkin-due":
                await cadence.HandleAsync(data, null, cancellationToken);
                break;
            case "voice-received":
                await bus.PublishAsync(
                    "transcription",
                    BuildPayload(data, eventId, eventType, subject),
                    eventId,
                    cancellationToken);
                break;
            case "memory-recorded":
                await bus.PublishAsync(
                    "memory.recorded",
                    BuildPayload(data, eventId, eventType, subject),
                    eventId,
                    cancellationToken);
                break;
            case "memory-flagged":
                await PersistReviewFlagAsync(data, eventId, cancellationToken);
                break;
            case "alias-requested":
                await bus.PublishAsync(
                    "alias.requested",
                    BuildPayload(data, eventId, eventType, subject),
                    eventId,
                    cancellationToken);
                break;
            case "alias-updated":
                await bus.PublishAsync(
                    "alias.updated",
                    BuildPayload(data, eventId, eventType, subject),
                    eventId,
                    cancellationToken);
                break;
            default:
                throw new ArgumentOutOfRangeException(nameof(handler), handler, "Unknown Event Grid handler");
        }

        if (logger?.IsEnabled(LogLevel.Information) == true)
            logger.LogInformation("Event Grid handler {Handler} processed event {EventId}", handler, eventId);
    }

    private async Task PersistReviewFlagAsync(
        JsonElement data,
        string? eventId,
        CancellationToken cancellationToken)
    {
        var memoryId = ReadString(data, "memory_id") ?? ReadString(data, "memoryId");
        var flagId = ReadString(data, "flag_id")
            ?? ReadString(data, "flagId")
            ?? (string.IsNullOrWhiteSpace(memoryId)
                ? eventId ?? Guid.NewGuid().ToString()
                : Uuid5.Create($"flag|memory|{memoryId}").ToString());
        var score = data.ValueKind == JsonValueKind.Object
            && data.TryGetProperty("score", out var scoreElement)
            && scoreElement.TryGetDouble(out var number)
                ? number
                : 0;
        var flag = new JObject
        {
            ["id"] = flagId,
            ["householdId"] = ReadString(data, "household_id") ?? ReadString(data, "householdId"),
            ["chronicleId"] = ReadString(data, "chronicle_id") ?? ReadString(data, "chronicleId"),
            ["contributorId"] = ReadString(data, "contributor_id") ?? ReadString(data, "contributorId"),
            ["memoryId"] = memoryId,
            ["type"] = "memory",
            ["status"] = ReadString(data, "status") ?? "pending",
            ["reason"] = ReadString(data, "reason") ?? "Event Grid flag",
            ["score"] = score,
            ["authorAlias"] = ReadString(data, "author_alias") ?? ReadString(data, "authorAlias") ?? "",
            ["contentPreview"] = ReadString(data, "content_preview") ?? ReadString(data, "contentPreview") ?? "",
            ["timestamp"] = DateTimeOffset.UtcNow.ToString("O"),
        };
        var existing = await documents.GetAsync("flags", flagId, flag["chronicleId"]?.Value<string>(), cancellationToken);
        if (existing is not null)
            return;
        await documents.UpsertAsync("flags", flag, cancellationToken);
    }

    private static Dictionary<string, object?> BuildPayload(
        JsonElement data,
        string? eventId,
        string eventType,
        string subject)
    {
        var payload = new Dictionary<string, object?>(StringComparer.Ordinal);
        if (data.ValueKind == JsonValueKind.Object)
        {
            foreach (var property in data.EnumerateObject())
                payload[property.Name] = ConvertElement(property.Value);
        }

        payload["event_id"] = eventId;
        payload["event_type"] = eventType;
        payload["subject"] = subject;
        return payload;
    }

    private static object? ConvertElement(JsonElement element) =>
        element.ValueKind switch
        {
            JsonValueKind.String => element.GetString(),
            JsonValueKind.Number when element.TryGetInt64(out var integer) => integer,
            JsonValueKind.Number => element.GetDouble(),
            JsonValueKind.True => true,
            JsonValueKind.False => false,
            JsonValueKind.Null => null,
            JsonValueKind.Array => element.EnumerateArray().Select(ConvertElement).ToArray(),
            JsonValueKind.Object => ReadObject(element),
            _ => element.GetRawText(),
        };

    private static Dictionary<string, object?> ReadObject(JsonElement element)
    {
        var result = new Dictionary<string, object?>(StringComparer.Ordinal);
        foreach (var property in element.EnumerateObject())
            result[property.Name] = ConvertElement(property.Value);
        return result;
    }

    private static string? ReadString(JsonElement element, string property) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(property, out var value)
        && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
