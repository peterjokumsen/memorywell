using System.Text.Json;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Logging;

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
        var eventType = MessagePayload.ReadString(eventElement, "eventType") ?? "";
        var eventId = MessagePayload.ReadString(eventElement, "id");
        var subject = MessagePayload.ReadString(eventElement, "subject") ?? "";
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
                await ReviewFlagDocuments.UpsertAsync(documents, data, eventId, cancellationToken);
                await bus.PublishAsync(
                    "memory.flagged",
                    BuildPayload(data, eventId, eventType, subject),
                    eventId,
                    cancellationToken);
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
}
