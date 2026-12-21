using System.Text.Json.Serialization;
using Microsoft.AspNetCore.Http.HttpResults;
using MemoryWell.Api.Agents;
using MemoryWell.Api.Services;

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
    [property: JsonPropertyName("requested_alias")] string? RequestedAlias)
{
    public static MemoryResponse From(CuratedMemory memory) =>
        new(
            memory.ChronicleId,
            memory.ContributorId,
            memory.Text,
            memory.Topic,
            memory.Milestone,
            memory.Date,
            memory.AliasAtWriteTime,
            memory.AliasChangeRequested,
            memory.RequestedAlias);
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
        CuratorStore store,
        IChatCompletionClient completionClient,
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

        var memory = CuratedMemory.FromExtraction(
            request.ChronicleId,
            request.ContributorId,
            request.Text,
            request.Alias,
            await Curator.ExtractMetadataAsync(request.Text, completionClient, cancellationToken));
        memory = memory with { Embedding = CuratorStore.GenerateEmbedding(memory.Text) };
        var written = store.Write(memory);
        return TypedResults.Ok(MemoryResponse.From(written));
    }

    private static IResult ListMemories(string chronicleId, HttpContext context, CuratorStore store)
    {
        if (!ApiAuthorization.CanAccessChronicle(context, chronicleId))
            return PrincipalContextExtensions.Forbidden();
        return TypedResults.Ok(store.List(chronicleId).Select(MemoryResponse.From).ToArray());
    }
}
