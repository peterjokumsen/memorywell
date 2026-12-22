using System.Text.Json.Serialization;
using MemoryWell.Api.Services;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;

namespace MemoryWell.Api.Endpoints;

public sealed record PromptRequest
{
    [JsonPropertyName("chronicle_id")]
    public string? ChronicleId { get; init; }

    [JsonPropertyName("contributor_id")]
    public string? ContributorId { get; init; }

    [JsonPropertyName("alias")]
    public string? Alias { get; init; }

    [JsonPropertyName("persona")]
    public string Persona { get; init; } = MemoryWell.Core.Agents.Persona.DefaultName;

    [JsonPropertyName("mode")]
    public string Mode { get; init; } = "checkin";

    [JsonPropertyName("memories")]
    public IReadOnlyList<string> Memories { get; init; } = [];

    [JsonPropertyName("new_memory")]
    public string? NewMemory { get; init; }

    [JsonPropertyName("household_id")]
    public string? HouseholdId { get; init; }
}

public sealed record PromptResponse(string Question);

public static class AgentEndpoints
{
    public static void Map(WebApplication app)
    {
        app.MapGet("/health", () => TypedResults.Ok(new { status = "ok" }))
            .WithName("Health")
            .WithSummary("Check API health");
        app.MapGet("/ready", () => TypedResults.Ok(new { status = "ok" }))
            .WithName("Ready")
            .WithSummary("Check API readiness");
        app.MapPost("/prompts", CreatePrompt)
            .WithName("CreatePrompt")
            .WithSummary("Generate a prompt question");
        app.MapPost("/uploads", UploadFile)
            .WithName("UploadFile")
            .WithSummary("Receive an upload and return queued metadata");
    }

    private static async Task<IResult> CreatePrompt(
        PromptRequest request,
        HttpContext context,
        PromptContextService promptContextService,
        IChatCompletionClient completionClient,
        CancellationToken cancellationToken)
    {
        if (!ApiAuthorization.CanWrite(context))
            return PrincipalContextExtensions.Forbidden();

        if (request.ChronicleId is null
            || request.ContributorId is null
            || request.Alias is null
            || request.Persona is null
            || request.Mode is null
            || request.Memories is null
            || request.Memories.Any(memory => memory is null))
        {
            return TypedResults.Json(
                new { detail = "chronicle_id, contributor_id, and alias are required" },
                statusCode: StatusCodes.Status422UnprocessableEntity);
        }

        if (!ApiAuthorization.CanAccessChronicle(context, request.ChronicleId))
            return PrincipalContextExtensions.Forbidden();
        if (!ApiAuthorization.CanAccessHousehold(context, request.HouseholdId))
            return PrincipalContextExtensions.Forbidden();

        var promptContext = new PromptContext(
            request.ChronicleId,
            request.ContributorId,
            request.Alias,
            request.Persona,
            request.Memories,
            request.Mode,
            request.NewMemory,
            request.HouseholdId);
        try
        {
            using var scope = AiCallContext.Begin(request.HouseholdId ?? request.ChronicleId, "prompter");
            promptContext = await promptContextService.EnrichAsync(promptContext, cancellationToken);
            var question = await Prompter.GenerateQuestionAsync(promptContext, completionClient, cancellationToken);
            return TypedResults.Ok(new PromptResponse(question));
        }
        catch (AiQuotaExceededException)
        {
            return TypedResults.Json(
                new { detail = "AI usage quota exceeded for this household; please try again later.", code = "ai_quota_exceeded" },
                statusCode: StatusCodes.Status429TooManyRequests);
        }
    }

    private static async Task<IResult> UploadFile(
        HttpRequest request,
        IEventPublisher eventPublisher,
        CancellationToken cancellationToken)
    {
        if (!ApiAuthorization.CanWrite(request.HttpContext))
            return PrincipalContextExtensions.Forbidden();

        if (!request.HasFormContentType)
            return TypedResults.Json(new { detail = "file is required" }, statusCode: 422);

        var form = await request.ReadFormAsync(cancellationToken);
        var file = form.Files.GetFile("file");
        if (file is null)
            return TypedResults.Json(new { detail = "file is required" }, statusCode: 422);

        await using var stream = file.OpenReadStream();
        var size = await CountBytesAsync(stream, cancellationToken);
        var memoryId = form["memory_id"].FirstOrDefault() ?? Guid.NewGuid().ToString();
        var eventId = Uuid5.Create($"voice.received|{memoryId}").ToString();
        await eventPublisher.PublishAsync(
            new DomainEvent(
                "voice.received",
                $"uploads/{memoryId}",
                new Dictionary<string, object?>
                {
                    ["memory_id"] = memoryId,
                    ["chronicle_id"] = form["chronicle_id"].FirstOrDefault(),
                    ["contributor_id"] = form["contributor_id"].FirstOrDefault(),
                    ["filename"] = file.FileName,
                    ["size"] = size,
                    ["content_type"] = file.ContentType,
                },
                Id: eventId),
            cancellationToken);
        return TypedResults.Ok(new { filename = file.FileName, size, status = "queued", event_id = eventId });
    }

    private static async Task<long> CountBytesAsync(Stream stream, CancellationToken cancellationToken)
    {
        var buffer = new byte[81920];
        long length = 0;
        int read;
        while ((read = await stream.ReadAsync(buffer, cancellationToken)) > 0)
            length += read;
        return length;
    }
}
