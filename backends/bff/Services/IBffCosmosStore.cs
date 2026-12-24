using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record BffVersionedDocument(JObject Document, string Version);

public interface IBffCosmosStore
{
    bool IsConfigured { get; }

    Task<bool> IsReadyAsync(CancellationToken cancellationToken = default) =>
        Task.FromResult(IsConfigured);

    Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken
    );

    Task<JObject?> FindAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    );

    Task UpsertAsync(string entity, JObject document, CancellationToken cancellationToken);

    async Task<BffVersionedDocument?> FindVersionedAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
    {
        var document = await FindAsync(entity, id, partitionKey, cancellationToken);
        return document is null ? null : new BffVersionedDocument(document, string.Empty);
    }

    Task<BffVersionedDocument?> ReplaceIfVersionAsync(
        string entity,
        JObject document,
        string expectedVersion,
        CancellationToken cancellationToken
    ) => Task.FromResult<BffVersionedDocument?>(null);

    async Task DeleteAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
    {
        var existing = await FindAsync(entity, id, partitionKey, cancellationToken);
        if (existing is null)
            return;
        existing["isDeleted"] = true;
        existing["deletedAt"] = DateTimeOffset.UtcNow.ToString("O");
        await UpsertAsync(entity, existing, cancellationToken);
    }

    async Task<bool> DeleteIfVersionAsync(
        string entity,
        string id,
        string? partitionKey,
        string expectedVersion,
        CancellationToken cancellationToken
    )
    {
        if (string.IsNullOrWhiteSpace(expectedVersion))
            return false;
        var current = await FindVersionedAsync(entity, id, partitionKey, cancellationToken);
        if (
            current is null
            || !string.Equals(current.Version, expectedVersion, StringComparison.Ordinal)
        )
        {
            return false;
        }
        await DeleteAsync(entity, id, partitionKey, cancellationToken);
        return true;
    }
}
