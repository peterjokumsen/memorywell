using System.Globalization;
using System.Text.Json;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public static class ReviewFlagDocuments
{
    public static async Task<JObject> UpsertAsync(
        IDocumentStore documents,
        JsonElement data,
        string? eventId,
        CancellationToken cancellationToken = default
    )
    {
        var memoryId = MessagePayload.ReadString(data, "memory_id")
            ?? MessagePayload.ReadString(data, "memoryId");
        var flagId = MessagePayload.ReadString(data, "flag_id")
            ?? MessagePayload.ReadString(data, "flagId")
            ?? (
                string.IsNullOrWhiteSpace(memoryId)
                    ? eventId ?? Guid.NewGuid().ToString()
                    : Uuid5.Create($"flag|memory|{memoryId}").ToString()
            );
        var score =
            data.ValueKind == JsonValueKind.Object
            && data.TryGetProperty("score", out var scoreElement)
            && scoreElement.TryGetDouble(out var number)
                ? number
                : 0;
        var flag = new JObject
        {
            ["id"] = flagId,
            ["householdId"] = MessagePayload.ReadString(data, "household_id")
                ?? MessagePayload.ReadString(data, "householdId"),
            ["chronicleId"] = MessagePayload.ReadString(data, "chronicle_id")
                ?? MessagePayload.ReadString(data, "chronicleId"),
            ["contributorId"] = MessagePayload.ReadString(data, "contributor_id")
                ?? MessagePayload.ReadString(data, "contributorId"),
            ["memoryId"] = memoryId,
            ["type"] = MessagePayload.ReadString(data, "type") ?? "memory",
            ["status"] = MessagePayload.ReadString(data, "status") ?? "pending",
            ["reason"] = MessagePayload.ReadString(data, "reason") ?? "Event Grid flag",
            ["score"] = score,
            ["authorAlias"] = MessagePayload.ReadString(data, "author_alias")
                ?? MessagePayload.ReadString(data, "authorAlias")
                ?? "",
            ["contentPreview"] = MessagePayload.ReadString(data, "content_preview")
                ?? MessagePayload.ReadString(data, "contentPreview")
                ?? "",
            ["timestamp"] = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture),
        };
        var existing = await documents.GetAsync(
            "flags",
            flagId,
            flag["chronicleId"]?.Value<string>(),
            cancellationToken
        );
        if (existing is not null)
            return existing;
        await documents.UpsertAsync("flags", flag, cancellationToken);
        return flag;
    }
}
