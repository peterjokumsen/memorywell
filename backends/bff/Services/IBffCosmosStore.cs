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
