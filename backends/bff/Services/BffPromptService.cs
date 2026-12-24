using MemoryWell.Core.Agents;
using MemoryWell.Core.Security;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed class BffPromptService(
    PromptContextService promptContextService,
    IChatCompletionClient completionClient,
    BffAuthorizationService authorization
)
{
    private static readonly string[] RequiredStringFields =
    [
        "chronicle_id",
        "contributor_id",
        "alias",
    ];

    public async Task<BffResult> GenerateAsync(
        AuthenticatedPrincipal? principal,
        string rawBody,
        CancellationToken cancellationToken
    )
    {
        if (principal is null)
            return JsonError(401, "Unauthorized");

        JObject? body;
        try
        {
            body = string.IsNullOrWhiteSpace(rawBody) ? null : JObject.Parse(rawBody);
        }
        catch (JsonException)
        {
            return JsonError(400, "Invalid request body");
        }

        if (body is null)
            return JsonError(422, "chronicle_id, contributor_id, and alias are required");

        if (
            RequiredStringFields.Any(field =>
                body[field] is null
                || body[field]!.Type == JTokenType.Null
                || body[field]!.Type != JTokenType.String
            )
            || (body["persona"] is not null && body["persona"]!.Type == JTokenType.Null)
            || (body["mode"] is not null && body["mode"]!.Type == JTokenType.Null)
            || !TryReadMemories(body, out var memories)
        )
        {
            return JsonError(422, "chronicle_id, contributor_id, and alias are required");
        }

        var chronicleId = body["chronicle_id"]!.Value<string>()!;
        var contributorId = body["contributor_id"]!.Value<string>()!;
        var alias = body["alias"]!.Value<string>()!;
        var householdId = ReadOptionalString(body, "household_id");
        var scopeDocument = new JObject { ["chronicleId"] = chronicleId };
        if (!string.IsNullOrWhiteSpace(householdId))
            scopeDocument["householdId"] = householdId;
        var decision = await authorization.AuthorizeAsync(
            principal,
            "prompts",
            "POST",
            householdId,
            scopeDocument,
            cancellationToken
        );
        if (!decision.Allowed)
            return JsonError(decision.StatusCode, decision.Message);

        var context = new PromptContext(
            chronicleId,
            contributorId,
            alias,
            ReadOptionalString(body, "persona") ?? Persona.DefaultName,
            memories,
            ReadOptionalString(body, "mode") ?? "checkin",
            ReadOptionalString(body, "new_memory"),
            householdId
        );
        try
        {
            using var scope = AiCallContext.Begin(householdId ?? chronicleId, "prompter");
            context = await promptContextService.EnrichAsync(context, cancellationToken);
            var question = await Prompter.GenerateQuestionAsync(
                context,
                completionClient,
                cancellationToken
            );
            return BffResult.Json(200, new JObject { ["question"] = question }.ToString());
        }
        catch (AiQuotaExceededException)
        {
            return BffResult.Json(
                429,
                new JObject
                {
                    ["detail"] =
                        "AI usage quota exceeded for this household; please try again later.",
                    ["code"] = "ai_quota_exceeded",
                }.ToString()
            );
        }
    }

    private static bool TryReadMemories(JObject body, out IReadOnlyList<string> memories)
    {
        memories = [];
        if (!body.TryGetValue("memories", out var token))
            return true;
        if (token.Type == JTokenType.Null || token.Type != JTokenType.Array)
            return false;
        var values = new List<string>();
        foreach (var item in token)
        {
            if (item.Type != JTokenType.String)
                return false;
            values.Add(item.Value<string>() ?? "");
        }

        memories = values;
        return true;
    }

    private static string? ReadOptionalString(JObject body, string name)
    {
        var token = body[name];
        return token?.Type == JTokenType.String ? token.Value<string>() : null;
    }

    private static BffResult JsonError(int status, string detail) =>
        BffResult.Json(status, new JObject { ["detail"] = detail }.ToString());
}
