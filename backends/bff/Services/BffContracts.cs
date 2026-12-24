namespace MemoryWell.Bff.Services;

public sealed record EntityDefinition(
    string Name,
    string PartitionKeyField,
    IReadOnlyList<string> RequiredFields,
    IReadOnlyDictionary<string, object?> Defaults
);

public static class BffEntities
{
    private const string HouseholdIdField = "householdId";
    private const string ChronicleIdField = "chronicleId";
    public static readonly IReadOnlyList<EntityDefinition> All =
    [
        new("households", "id", ["name"], new Dictionary<string, object?>()),
        new(
            "chronicles",
            HouseholdIdField,
            ["name", HouseholdIdField],
            new Dictionary<string, object?>()
        ),
        new(
            "contributors",
            HouseholdIdField,
            ["name", HouseholdIdField],
            new Dictionary<string, object?>()
        ),
        new("invites", HouseholdIdField, [HouseholdIdField], new Dictionary<string, object?>()),
        new("prompts", ChronicleIdField, [ChronicleIdField], new Dictionary<string, object?>()),
        new("memories", ChronicleIdField, [ChronicleIdField], new Dictionary<string, object?>()),
        new("transcripts", ChronicleIdField, [ChronicleIdField], new Dictionary<string, object?>()),
        new("flags", ChronicleIdField, [ChronicleIdField], new Dictionary<string, object?>()),
        new(
            "aliasHistory",
            ChronicleIdField,
            [ChronicleIdField],
            new Dictionary<string, object?>()
        ),
        new("digests", ChronicleIdField, [ChronicleIdField], new Dictionary<string, object?>()),
    ];

    public static EntityDefinition Get(string name) =>
        All.FirstOrDefault(entity => entity.Name == name)
        ?? throw new ArgumentOutOfRangeException(nameof(name), name, "Unknown entity");
}

public sealed record BffResult(
    int StatusCode,
    string Body = "",
    string ContentType = "text/plain",
    int? RetryAfterSeconds = null
)
{
    public static BffResult Json(int status, string body) => new(status, body, "application/json");

    public static BffResult Text(int status, string body = "") => new(status, body, "text/plain");
}
