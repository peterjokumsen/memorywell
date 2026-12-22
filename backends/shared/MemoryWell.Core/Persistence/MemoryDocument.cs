using Newtonsoft.Json;

namespace MemoryWell.Core.Persistence;

/// <summary>
/// Canonical memory document persisted in Cosmos DB and mirrored to the
/// PostgreSQL documents table. Both the legacy <c>body</c> field and the web
/// <c>text</c>/<c>authorAlias</c> fields are kept in sync so API, BFF, seed,
/// and frontend consumers read the same record.
/// </summary>
public sealed class MemoryDocument
{
    [JsonProperty("id")]
    public string Id { get; set; } = "";

    [JsonProperty("householdId")]
    public string? HouseholdId { get; set; }

    [JsonProperty("chronicleId")]
    public string ChronicleId { get; set; } = "";

    [JsonProperty("contributorId")]
    public string ContributorId { get; set; } = "";

    [JsonProperty("aliasAtWriteTime")]
    public string AliasAtWriteTime { get; set; } = "";

    [JsonProperty("authorAlias")]
    public string AuthorAlias { get; set; } = "";

    [JsonProperty("authorName")]
    public string AuthorName { get; set; } = "";

    [JsonProperty("authorRelation")]
    public string AuthorRelation { get; set; } = "";

    [JsonProperty("body")]
    public string Body { get; set; } = "";

    [JsonProperty("text")]
    public string Text { get; set; } = "";

    [JsonProperty("topic")]
    public string Topic { get; set; } = "";

    [JsonProperty("milestone")]
    public string? Milestone { get; set; }

    [JsonProperty("milestoneChapter")]
    public string? MilestoneChapter { get; set; }

    [JsonProperty("date")]
    public string? Date { get; set; }

    [JsonProperty("aliasChangeRequested")]
    public bool AliasChangeRequested { get; set; }

    [JsonProperty("requestedAlias")]
    public string? RequestedAlias { get; set; }

    [JsonProperty("embedding")]
    public List<float>? Embedding { get; set; }

    [JsonProperty("promptId")]
    public string? PromptId { get; set; }

    [JsonProperty("parentMemoryId")]
    public string? ParentMemoryId { get; set; }

    [JsonProperty("turnCount")]
    public int TurnCount { get; set; }

    [JsonProperty("conversationId")]
    public string? ConversationId { get; set; }

    [JsonProperty("isDeleted")]
    public bool IsDeleted { get; set; }

    [JsonProperty("isPrivate")]
    public bool IsPrivate { get; set; }

    [JsonProperty("createdAt")]
    public DateTimeOffset CreatedAt { get; set; }

    [JsonProperty("updatedAt")]
    public DateTimeOffset? UpdatedAt { get; set; }

    [JsonProperty("changeFeedProcessed")]
    public bool ChangeFeedProcessed { get; set; }

    [JsonProperty("guardianStatus")]
    public string? GuardianStatus { get; set; }

    [JsonProperty("guardianFlagId")]
    public string? GuardianFlagId { get; set; }

    [JsonIgnore]
    public string Content => string.IsNullOrWhiteSpace(Text) ? Body : Text;
}
