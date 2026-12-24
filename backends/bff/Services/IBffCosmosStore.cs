using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public interface IBffCosmosStore
{
    bool IsConfigured { get; }

    Task<bool> IsReadyAsync(CancellationToken cancellationToken = default) =>
        Task.FromResult(IsConfigured);

    Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken);

    Task<JObject?> FindAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken);

    Task UpsertAsync(
        string entity,
        JObject document,
        CancellationToken cancellationToken);

    async Task<bool> TryReplaceIfFieldEqualsAsync(
        string entity,
        JObject document,
        string field,
        string expectedValue,
        string? partitionKey,
        CancellationToken cancellationToken)
    {
        var id = document["id"]?.Value<string>();
        if (string.IsNullOrWhiteSpace(id))
            return false;
        var existing = await FindAsync(entity, id, partitionKey, cancellationToken);
        if (existing is null
            || !string.Equals(existing[field]?.Value<string>(), expectedValue, StringComparison.Ordinal))
        {
            return false;
        }
        await UpsertAsync(entity, document, cancellationToken);
        return true;
    }

    async Task DeleteAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken)
    {
        var existing = await FindAsync(entity, id, partitionKey, cancellationToken);
        if (existing is null)
            return;
        existing["isDeleted"] = true;
        existing["deletedAt"] = DateTimeOffset.UtcNow.ToString("O");
        await UpsertAsync(entity, existing, cancellationToken);
    }
}
