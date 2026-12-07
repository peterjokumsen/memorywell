namespace MemoryWell.WebBff.Services;

public sealed record EntityDefinition(
    string Name,
    string PartitionKeyField,
    IReadOnlyList<string> RequiredFields,
    IReadOnlyDictionary<string, object?> Defaults);

public static class BffEntities
{
    public static readonly IReadOnlyList<EntityDefinition> All =
    [
        new("households", "id", ["name"], new Dictionary<string, object?>()),
        new("chronicles", "householdId", ["name", "householdId"], new Dictionary<string, object?>()),
        new("contributors", "householdId", ["name", "householdId"], new Dictionary<string, object?>()),
        new("invites", "householdId", ["householdId"], new Dictionary<string, object?>()),
        new("prompts", "chronicleId", ["chronicleId"], new Dictionary<string, object?>()),
        new("memories", "chronicleId", ["chronicleId"], new Dictionary<string, object?>()),
        new("transcripts", "chronicleId", ["chronicleId"], new Dictionary<string, object?>()),
        new("flags", "chronicleId", ["chronicleId"], new Dictionary<string, object?>()),
        new("aliasHistory", "chronicleId", ["chronicleId"], new Dictionary<string, object?>()),
    ];

    public static EntityDefinition Get(string name) =>
        All.FirstOrDefault(entity => entity.Name == name)
        ?? throw new ArgumentOutOfRangeException(nameof(name), name, "Unknown entity");
}

public sealed record BffResult(int StatusCode, string Body = "", string ContentType = "text/plain", bool AddCors = false)
{
    public static BffResult Json(int status, string body, bool cors = true) =>
        new(status, body, "application/json", cors);

    public static BffResult Text(int status, string body = "", bool cors = false) =>
        new(status, body, "text/plain", cors);
}
