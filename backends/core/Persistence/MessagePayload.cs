using System.Text.Json;

namespace MemoryWell.Core.Persistence;

public static class MessagePayload
{
    public static JsonDocument ParseObject(string body, string messageName)
    {
        if (string.IsNullOrWhiteSpace(body))
            throw new InvalidOperationException($"{messageName} message body is empty.");
        return JsonDocument.Parse(body);
    }

    public static string? ReadString(JsonElement element, string property) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(property, out var value)
        && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
