using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public sealed class DigestService(IMemoryRepository repository, IDocumentStore documents)
{
    public async Task<JObject> GenerateAsync(
        string chronicleId,
        string? householdId = null,
        DateTimeOffset? now = null,
        CancellationToken cancellationToken = default
    )
    {
        var timestamp = now ?? DateTimeOffset.UtcNow;
        var memories = await repository.ListAsync(chronicleId, cancellationToken);
        var ordered = memories.OrderByDescending(memory => memory.CreatedAt).ToArray();
        var digestId = $"digest-{chronicleId}-{timestamp:yyyyMMdd}";
        var digest = new JObject
        {
            ["id"] = digestId,
            ["householdId"] = householdId ?? ordered.FirstOrDefault()?.HouseholdId,
            ["chronicleId"] = chronicleId,
            ["date"] = timestamp.ToString("yyyy-MM-dd"),
            ["createdAt"] = timestamp.ToString("O"),
            ["memoryCount"] = ordered.Length,
            ["contributorAliases"] = new JArray(
                ordered
                    .Select(memory => memory.AliasAtWriteTime)
                    .Where(alias => !string.IsNullOrWhiteSpace(alias))
                    .Distinct(StringComparer.Ordinal)
                    .ToArray()
            ),
            ["highlights"] = new JArray(
                ordered
                    .Take(3)
                    .Select(memory => new JObject
                    {
                        ["memoryId"] = memory.Id,
                        ["alias"] = memory.AliasAtWriteTime,
                        ["text"] = memory.Content,
                        ["createdAt"] = memory.CreatedAt.ToString("O"),
                    })
            ),
        };
        await documents.UpsertAsync("digests", digest, cancellationToken);
        return digest;
    }
}
