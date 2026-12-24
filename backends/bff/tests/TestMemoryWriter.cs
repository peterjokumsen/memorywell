using MemoryWell.Bff.Services;
using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

internal sealed class TestMemoryWriter(InMemoryBffCosmosStore store) : IMemoryWriter
{
    public async Task<MemoryDocument> ProcessAsync(
        MemoryWriteRequest request,
        CancellationToken cancellationToken = default
    )
    {
        var document = new MemoryDocument
        {
            Id = Guid.NewGuid().ToString(),
            HouseholdId = request.HouseholdId ?? "h1",
            ChronicleId = request.ChronicleId,
            ContributorId = request.ContributorId,
            AliasAtWriteTime = request.Alias,
            AuthorAlias = request.Alias,
            Text = request.Text,
            Body = request.Text,
            Topic = "family",
            IsPrivate = request.IsPrivate,
            CreatedAt = DateTimeOffset.UtcNow,
        };
        await store.UpsertAsync("memories", JObject.FromObject(document), cancellationToken);
        return document;
    }
}
