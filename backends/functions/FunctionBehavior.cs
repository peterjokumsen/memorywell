using System.Text.Json;
using MemoryWell.Core.Invites;

namespace MemoryWell.Functions;

public static class FunctionBehavior
{
    public static string? InviteToken(string? queryToken) =>
        MemoryWell.Core.Invites.InviteToken.Normalize(queryToken);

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
