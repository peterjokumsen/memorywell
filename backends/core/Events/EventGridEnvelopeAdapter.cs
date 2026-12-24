using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace MemoryWell.Core.Events;

/// <summary>
/// Normalized Event Grid delivery read from a Storage Queue message. The
/// flattened payload matches the previous webhook-to-Service-Bus bridge
/// contract: every domain data field is preserved and event_id, event_type
/// and subject are flattened onto the root object.
/// </summary>
public sealed record EventGridEnvelope(
    string Id,
    string EventType,
    string Subject,
    JsonElement Data,
    string FlattenedPayloadJson
);

/// <summary>
/// Adapts actual Event Grid Storage Queue deliveries (plain or base64 JSON,
/// single event or array) into the stable consumer contract. Invalid, unknown
/// or oversized messages are rejected explicitly and never truncated.
/// </summary>
public static class EventGridEnvelopeAdapter
{
    public const int MaxMessageBytes = 64 * 1024;

    public static IReadOnlyList<EventGridEnvelope> AdaptMessage(
        string? messageBody,
        string expectedEventType
    )
    {
        if (string.IsNullOrWhiteSpace(messageBody))
            throw new InvalidOperationException("Event Grid queue message is empty.");
        if (string.IsNullOrWhiteSpace(expectedEventType))
            throw new InvalidOperationException("Expected event type is required.");
        if (Encoding.UTF8.GetByteCount(messageBody) > MaxMessageBytes)
            throw new InvalidOperationException(
                $"Event Grid queue message exceeds the {MaxMessageBytes}-byte Storage Queue limit."
            );

        var root = ParseRoot(messageBody);
        var elements =
            root.ValueKind == JsonValueKind.Array ? root.EnumerateArray().ToArray() : [root];
        if (elements.Length == 0)
            throw new InvalidOperationException("Event Grid queue message contained no events.");

        var envelopes = new List<EventGridEnvelope>(elements.Length);
        foreach (var element in elements)
            envelopes.Add(AdaptEvent(element, expectedEventType));
        return envelopes;
    }

    public static string BusinessKey(string consumer, EventGridEnvelope envelope)
    {
        ArgumentNullException.ThrowIfNull(envelope);
        var data = envelope.Data;
        var memoryId = ReadOptionalString(data, "memory_id")
            ?? ReadOptionalString(data, "memoryId");
        var chronicleId = ReadOptionalString(data, "chronicle_id")
            ?? ReadOptionalString(data, "chronicleId");
        var contributorId = ReadOptionalString(data, "contributor_id")
            ?? ReadOptionalString(data, "contributorId");
        var key = consumer switch
        {
            "cadence" => $"prompt:{chronicleId}:{contributorId}",
            "transcription" => $"transcription:{memoryId}",
            "memory-writer" => $"memory:{memoryId}",
            "memory-digest" => $"digest:{chronicleId}",
            "guardian-review" => $"guardian:{memoryId}",
            "owner-review" =>
                $"flag:{ReadOptionalString(data, "flag_id") ?? ReadOptionalString(data, "flagId") ?? memoryId}",
            "alias-requested" =>
                $"alias-request:{memoryId}:{ReadOptionalString(data, "requested_alias") ?? ReadOptionalString(data, "requestedAlias")}",
            "alias-updated" =>
                $"alias-update:{contributorId}:{chronicleId}:{ReadOptionalString(data, "display_alias") ?? ReadOptionalString(data, "displayAlias")}",
            _ => envelope.Id,
        };
        return string.IsNullOrWhiteSpace(key.Replace(":", "", StringComparison.Ordinal))
            ? $"{consumer}:{envelope.Id}"
            : key;
    }

    private static JsonElement ParseRoot(string messageBody)
    {
        var text = messageBody.Trim();
        try
        {
            using var document = JsonDocument.Parse(text);
            return document.RootElement.Clone();
        }
        catch (JsonException directException)
        {
            byte[] decoded;
            try
            {
                decoded = Convert.FromBase64String(text);
            }
            catch (FormatException)
            {
                throw new InvalidOperationException(
                    "Malformed Event Grid queue message: expected JSON or base64-encoded JSON.",
                    directException
                );
            }

            try
            {
                using var document = JsonDocument.Parse(decoded);
                return document.RootElement.Clone();
            }
            catch (JsonException decodedException)
            {
                throw new InvalidOperationException(
                    "Malformed Event Grid queue message payload.",
                    decodedException
                );
            }
        }
    }

    private static EventGridEnvelope AdaptEvent(JsonElement element, string expectedEventType)
    {
        if (element.ValueKind != JsonValueKind.Object)
            throw new InvalidOperationException(
                "Event Grid queue message event must be a JSON object."
            );

        var id = ReadRequiredString(element, "id");
        var eventType = ReadRequiredString(element, "eventType");
        var subject = ReadOptionalString(element, "subject") ?? "";
        if (!string.Equals(eventType, expectedEventType, StringComparison.Ordinal))
            throw new InvalidOperationException(
                $"Unexpected Event Grid event type '{eventType}' (expected '{expectedEventType}')."
            );
        if (
            !element.TryGetProperty("data", out var dataElement)
            || dataElement.ValueKind != JsonValueKind.Object
        )
            throw new InvalidOperationException(
                "Event Grid queue message event is missing an object data payload."
            );

        var data = dataElement.Clone();
        var flattened = new JsonObject();
        foreach (var property in data.EnumerateObject())
            flattened[property.Name] = JsonNode.Parse(property.Value.GetRawText());
        flattened["event_id"] = id;
        flattened["event_type"] = eventType;
        flattened["subject"] = subject;

        return new EventGridEnvelope(id, eventType, subject, data, flattened.ToJsonString());
    }

    private static string ReadRequiredString(JsonElement element, string property)
    {
        var value = ReadOptionalString(element, property);
        if (string.IsNullOrWhiteSpace(value))
            throw new InvalidOperationException(
                $"Event Grid queue message is missing '{property}'."
            );
        return value;
    }

    private static string? ReadOptionalString(JsonElement element, string property) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(property, out var value)
        && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
