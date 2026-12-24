using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed class BffMemoryStore(IBffCosmosStore store) : IMemoryStore
{
    public async Task<MemoryDocument> UpsertAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    )
    {
        var document = JObject.FromObject(memory);
        await store.UpsertAsync("memories", document, cancellationToken);
        return document.ToObject<MemoryDocument>() ?? memory;
    }

    public async Task<MemoryDocument?> GetAsync(
        string id,
        string? chronicleId,
        CancellationToken cancellationToken = default
    )
    {
        var document = await store.FindAsync("memories", id, chronicleId, cancellationToken);
        return document?.ToObject<MemoryDocument>();
    }

    public async Task<IReadOnlyList<MemoryDocument>> ListAsync(
        string chronicleId,
        CancellationToken cancellationToken = default
    )
    {
        var documents = await store.ListAsync(
            "memories",
            new Dictionary<string, string> { ["chronicleId"] = chronicleId },
            cancellationToken
        );
        return documents
            .Select(document => document.ToObject<MemoryDocument>())
            .Where(memory => memory is not null && !memory.IsDeleted)
            .Select(memory => memory!)
            .ToArray();
    }
}

public sealed class BffDocumentStore(IBffCosmosStore store) : IDocumentStore
{
    public bool IsConfigured => store.IsConfigured;

    public Task<JObject?> GetAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default
    ) => store.FindAsync(containerName, id, partitionKey, cancellationToken);

    public Task<IReadOnlyList<JObject>> ListAsync(
        string containerName,
        IReadOnlyDictionary<string, string>? filters = null,
        CancellationToken cancellationToken = default
    ) =>
        store.ListAsync(
            containerName,
            filters ?? new Dictionary<string, string>(),
            cancellationToken
        );

    public Task UpsertAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default
    ) => store.UpsertAsync(containerName, document, cancellationToken);

    public Task DeleteAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default
    ) => store.DeleteAsync(containerName, id, partitionKey, cancellationToken);
}
