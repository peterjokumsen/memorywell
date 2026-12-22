using System.Text.Json.Serialization;
using Microsoft.AspNetCore.Http.HttpResults;
using MemoryWell.Api.Services;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;

namespace MemoryWell.Api.Endpoints;

public sealed record MemoryRequest
{
    [JsonPropertyName("chronicle_id")]
    public string? ChronicleId { get; init; }

    [JsonPropertyName("contributor_id")]
    public string? ContributorId { get; init; }

    [JsonPropertyName("alias")]
    public string? Alias { get; init; }

    [JsonPropertyName("text")]
    public string? Text { get; init; }

    [JsonPropertyName("is_private")]
    public bool IsPrivate { get; init; }
}

public sealed record MemoryResponse(
    [property: JsonPropertyName("chronicle_id")] string ChronicleId,
    [property: JsonPropertyName("contributor_id")] string ContributorId,
    [property: JsonPropertyName("text")] string Text,
    [property: JsonPropertyName("topic")] string Topic,
    [property: JsonPropertyName("milestone")] string? Milestone,
    [property: JsonPropertyName("date")] string? Date,
    [property: JsonPropertyName("alias_at_write_time")] string AliasAtWriteTime,
    [property: JsonPropertyName("alias_change_requested")] bool AliasChangeRequested,
    [property: JsonPropertyName("requested_alias")] string? RequestedAlias,
    [property: JsonPropertyName("is_private")] bool IsPrivate)
{
    public static MemoryResponse From(MemoryDocument memory) =>
        new(
            memory.ChronicleId,
            memory.ContributorId,
            memory.Content,
            memory.Topic,
            memory.Milestone,
            memory.Date,
            memory.AliasAtWriteTime,
            memory.AliasChangeRequested,
            memory.RequestedAlias,
            memory.IsPrivate);
}

public static class MemoryEndpoints
{
    public static void Map(WebApplication app)
    {
        app.MapPost("/memories", RecordMemory)
            .WithName("RecordMemory")
            .WithSummary("Record a family memory");
        app.MapGet("/memories/{chronicleId}", ListMemories)
            .WithName("ListMemories")
            .WithSummary("List memories for a chronicle");
    }

    private static async Task<IResult> RecordMemory(
        MemoryRequest request,
        HttpContext context,
        IMemoryWriter memoryWriter,
        CancellationToken cancellationToken)
    {
        if (!ApiAuthorization.CanWrite(context))
            return PrincipalContextExtensions.Forbidden();
        if (!ApiAuthorization.CanAccessChronicle(context, request.ChronicleId))
            return PrincipalContextExtensions.Forbidden();

        if (request.ChronicleId is null
            || request.ContributorId is null
            || request.Alias is null
            || request.Text is null)
        {
            return TypedResults.Json(
                new { detail = "chronicle_id, contributor_id, alias, and text are required" },
                statusCode: StatusCodes.Status422UnprocessableEntity);
        }

        var written = await memoryWriter.ProcessAsync(
            new MemoryWriteRequest(
                request.ChronicleId,
                request.ContributorId,
                request.Alias,
                request.Text,
                IsPrivate: request.IsPrivate),
            cancellationToken);
        return TypedResults.Ok(MemoryResponse.From(written));
    }

    private static async Task<IResult> ListMemories(
        string chronicleId,
        HttpContext context,
        IMemoryRepository repository,
        CancellationToken cancellationToken)
    {
        if (!ApiAuthorization.CanAccessChronicle(context, chronicleId))
            return PrincipalContextExtensions.Forbidden();
        var principal = context.GetPrincipal();
        if (principal is null)
            return PrincipalContextExtensions.Forbidden();
        var memories = await repository.ListAsync(chronicleId, cancellationToken);
        var visible = memories
            .Where(memory => MemoryVisibility.CanView(
                memory.IsPrivate,
                principal.PrimaryRole,
                MemoryVisibility.IsAuthor(principal, memory.ContributorId)))
            .Select(MemoryResponse.From)
            .ToArray();
        return TypedResults.Ok(visible);
    }
}
