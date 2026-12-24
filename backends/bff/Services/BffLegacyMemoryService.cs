using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed class BffLegacyMemoryService(BffCrudService crudService)
{
    private static readonly string[] RequiredFields =
    [
        "chronicle_id",
        "contributor_id",
        "alias",
        "text",
    ];

    public async Task<BffResult> RecordAsync(
        AuthenticatedPrincipal? principal,
        string rawBody,
        CancellationToken cancellationToken
    )
    {
        JObject? body;
        try
        {
            body = string.IsNullOrWhiteSpace(rawBody) ? null : JObject.Parse(rawBody);
        }
        catch (Newtonsoft.Json.JsonException)
        {
            return BffResult.Json(400, Error("Invalid request body"));
        }

        if (body is null || !RequiredFields.All(field => body[field]?.Type == JTokenType.String))
        {
            return BffResult.Json(
                422,
                Error("chronicle_id, contributor_id, alias, and text are required")
            );
        }

        var normalized = (JObject)body.DeepClone();
        CopyField(normalized, "chronicle_id", "chronicleId");
        CopyField(normalized, "contributor_id", "contributorId");
        CopyField(normalized, "household_id", "householdId");
        CopyField(normalized, "is_private", "isPrivate");
        var result = await crudService.CollectionAsync(
            principal,
            "memories",
            "POST",
            new Dictionary<string, string>(),
            normalized,
            cancellationToken
        );
        if (result.StatusCode != 201 || principal is null)
            return result;
        var saved = JObject.Parse(result.Body);
        return BffResult.Json(200, LegacyResponse(saved).ToString());
    }

    public async Task<BffResult> ListByChronicleAsync(
        AuthenticatedPrincipal? principal,
        string chronicleId,
        CancellationToken cancellationToken
    )
    {
        var result = await crudService.CollectionAsync(
            principal,
            "memories",
            "GET",
            new Dictionary<string, string> { ["chronicleId"] = chronicleId },
            null,
            cancellationToken
        );
        if (result.StatusCode != 200)
            return result;
        var documents = JArray.Parse(result.Body);
        var legacy = new JArray(documents.Select(document => LegacyResponse((JObject)document)));
        return BffResult.Json(200, legacy.ToString());
    }

    private static JObject LegacyResponse(JObject document) =>
        new()
        {
            ["chronicle_id"] = StringField(document, "chronicleId"),
            ["contributor_id"] = StringField(document, "contributorId"),
            ["text"] = StringField(document, "text") ?? StringField(document, "body") ?? "",
            ["topic"] = StringField(document, "topic") ?? "",
            ["milestone"] = NullableStringField(document, "milestone"),
            ["date"] = NullableStringField(document, "date"),
            ["alias_at_write_time"] = StringField(document, "aliasAtWriteTime")
                ?? StringField(document, "authorAlias")
                ?? "",
            ["alias_change_requested"] = document["aliasChangeRequested"]?.Value<bool>() ?? false,
            ["requested_alias"] = NullableStringField(document, "requestedAlias"),
            ["is_private"] = document["isPrivate"]?.Value<bool>() ?? false,
        };

    private static void CopyField(JObject body, string source, string target)
    {
        if (body[source] is not null && body[target] is null)
            body[target] = body[source]!.DeepClone();
    }

    private static string? StringField(JObject document, string name) =>
        document[name]?.Type == JTokenType.String ? document[name]!.Value<string>() : null;

    private static string? NullableStringField(JObject document, string name) =>
        document[name]?.Type == JTokenType.String ? document[name]!.Value<string>() : null;

    private static string Error(string detail) => new JObject { ["detail"] = detail }.ToString();
}
