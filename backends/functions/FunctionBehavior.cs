using System.Text.Json;

namespace MemoryWell.Functions;

public static class FunctionBehavior
{
    public static string? InviteToken(string? queryToken) =>
        string.IsNullOrWhiteSpace(queryToken) ? null : queryToken.Trim();

    public static string? EventGridValidationCode(JsonElement eventElement)
    {
        if (eventElement.ValueKind != JsonValueKind.Object
            || !eventElement.TryGetProperty("eventType", out var eventType)
            || eventType.GetString() != "Microsoft.EventGrid.SubscriptionValidationEvent"
            || !eventElement.TryGetProperty("data", out var data)
            || !data.TryGetProperty("validationCode", out var validationCode))
        {
            return null;
        }

        return validationCode.GetString();
    }

}
